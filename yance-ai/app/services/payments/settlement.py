"""Replay-safe, server-validated payment settlement."""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.models import (
    Entitlement,
    Order,
    Payment,
    PaymentEvent,
    Product,
)
from app.services.analytics.events import record_event
from app.services.applications import material_pack
from app.services.billing.annual_checkout import annual_order_quote, grant_annual_term
from app.services.billing.plan_features import RESOURCE_TYPE


@dataclass(frozen=True)
class SettlementResult:
    accepted: bool
    replayed: bool = False
    error_code: str | None = None


def _replay_result(event: PaymentEvent, payment_id: uuid.UUID) -> SettlementResult:
    if event.payment_id != payment_id:
        return SettlementResult(False, replayed=True, error_code="payment_event_mismatch")
    return SettlementResult(event.status == "processed", replayed=True, error_code=event.error_code)


def _commit_or_resolve_replay(db: Session, *, event: PaymentEvent) -> SettlementResult | None:
    """Commit once; resolve a concurrent duplicate provider event as a replay."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(PaymentEvent).where(
                PaymentEvent.provider == event.provider,
                PaymentEvent.provider_event_id == event.provider_event_id,
            )
        )
        if existing:
            return _replay_result(existing, event.payment_id)
        raise
    return None


def _money(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal("0.01")):
            raise ValueError("invalid_amount")
        return amount
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid_amount") from exc


def provider_paid_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    except ValueError:
        return None


def validate_settlement(
    *, order: Order, payment: Payment, paid_amount: object, currency: str
) -> str | None:
    if payment.order_id != order.id or payment.tenant_id != order.tenant_id:
        return "payment_order_mismatch"
    try:
        expected = _money(order.amount)
        recorded = _money(payment.amount)
        received = _money(paid_amount)
    except ValueError:
        return "invalid_amount"
    if expected != recorded or expected != received:
        return "amount_mismatch"
    expected_currency = (order.currency or "").upper()
    if not expected_currency or any(
        (item or "").upper() != expected_currency for item in (currency, payment.currency)
    ):
        return "currency_mismatch"
    return None


def settle_payment(
    db: Session,
    *,
    payment: Payment,
    provider_event_id: str,
    event_type: str,
    paid_amount: object,
    currency: str,
    payload: bytes,
    paid_at: datetime | None = None,
) -> SettlementResult:
    existing = db.scalar(
        select(PaymentEvent).where(
            PaymentEvent.provider == payment.provider,
            PaymentEvent.provider_event_id == provider_event_id,
        )
    )
    if existing:
        return _replay_result(existing, payment.id)

    order = db.scalar(
        select(Order)
        .where(Order.id == payment.order_id, Order.tenant_id == payment.tenant_id)
        .with_for_update()
    )
    if order and order.resource_type == RESOURCE_TYPE:
        # The initial check can miss a receipt from a concurrent callback that
        # finishes while this transaction waits for the annual order lock.
        replay = db.scalar(select(PaymentEvent).where(
            PaymentEvent.provider == payment.provider,
            PaymentEvent.provider_event_id == provider_event_id,
        ))
        if replay:
            return _replay_result(replay, payment.id)

    event = PaymentEvent(
        tenant_id=payment.tenant_id,
        payment_id=payment.id,
        provider=payment.provider,
        provider_event_id=provider_event_id,
        event_type=event_type,
        payload_sha256=hashlib.sha256(payload).hexdigest(),
        status="received",
    )
    db.add(event)
    if not order:
        event.status = "rejected"
        event.error_code = "order_not_found"
        replay = _commit_or_resolve_replay(db, event=event)
        return replay or SettlementResult(False, error_code=event.error_code)

    error = validate_settlement(
        order=order,
        payment=payment,
        paid_amount=paid_amount,
        currency=currency,
    )
    if error:
        event.status = "rejected"
        event.error_code = error
        replay = _commit_or_resolve_replay(db, event=event)
        return replay or SettlementResult(False, error_code=error)

    # A late success is a reconciliation event, never permission to undo a
    # cancellation/refund. An expired payment can still receive a valid late
    # notification while its order remains open.
    if order.status not in {"pending", "created", "expired", "paid"} or payment.status not in {
        "created", "pending", "expired", "completed",
    }:
        event.status = "rejected"
        event.error_code = "invalid_state_transition"
        replay = _commit_or_resolve_replay(db, event=event)
        return replay or SettlementResult(False, error_code=event.error_code)

    product = db.scalar(select(Product).where(Product.code == order.product_code))
    if not product:
        event.status = "rejected"
        event.error_code = "product_not_found"
        replay = _commit_or_resolve_replay(db, event=event)
        return replay or SettlementResult(False, error_code=event.error_code)

    if payment.status == "completed" and order.status == "paid":
        event.status = "processed"
        replay = _commit_or_resolve_replay(db, event=event)
        return replay or SettlementResult(True)

    if order.resource_type == RESOURCE_TYPE:
        quote = annual_order_quote(db, order, product)
        if not quote or not grant_annual_term(db, order, product, quote, paid_at=paid_at or datetime.now(UTC)):
            event.status = "rejected"
            event.error_code = "invalid_annual_order_binding"
            replay = _commit_or_resolve_replay(db, event=event)
            return replay or SettlementResult(False, error_code=event.error_code)

    if order.resource_type == material_pack.RESOURCE_TYPE and (
        product.code != material_pack.SKU or not order.resource_id or not order.material_pack_manifest_sha256
    ):
        event.status = "rejected"
        event.error_code = "invalid_material_pack_order_binding"
        replay = _commit_or_resolve_replay(db, event=event)
        return replay or SettlementResult(False, error_code=event.error_code)

    if order.status == "expired":
        record_event(db, tenant_id=order.tenant_id, user_id=None,
            name="payment_late_success", event_key=f"payment_late_success:{payment.id}",
            properties={"order_id": str(order.id), "payment_id": str(payment.id), "provider": payment.provider})
    if paid_at is not None:
        payment.paid_at = paid_at
    payment.status = "completed"
    order.status = "paid"
    if order.resource_type != RESOURCE_TYPE:
        entitlement = db.scalar(
            select(Entitlement).where(
                Entitlement.order_id == order.id,
                Entitlement.tenant_id == order.tenant_id,
            )
        )
        if not entitlement:
            db.add(
                Entitlement(
                    tenant_id=order.tenant_id,
                    user_id=None,
                    product_id=product.id,
                    order_id=order.id,
                    resource_type=(material_pack.RESOURCE_TYPE if order.resource_type == material_pack.RESOURCE_TYPE
                                   else product.entitlement_type),
                    resource_id=order.resource_id,
                    status="active",
                )
            )
    record_event(
        db,
        tenant_id=order.tenant_id,
        user_id=None,
        name="payment_completed",
        event_key=f"payment_completed:{order.id}",
        properties={"order_id": str(order.id), "provider": payment.provider},
    )
    event.status = "processed"
    replay = _commit_or_resolve_replay(db, event=event)
    return replay or SettlementResult(True)
