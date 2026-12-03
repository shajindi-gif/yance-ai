"""Server-owned annual quote and settlement for one company."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import (
    Company,
    Entitlement,
    Order,
    Plan,
    PriceVersion,
    Product,
    Subscription,
    User,
)
from app.services.analytics.events import record_event
from app.services.billing.catalog import active_price
from app.services.billing.plan_features import (
    PLAN_SKUS,
    RESOURCE_TYPE,
    annual_period_end,
    paid_terms,
    pilot_enabled,
)


def annual_offer(db: Session, plan_code: str) -> tuple[Product, PriceVersion] | None:
    sku = PLAN_SKUS.get(plan_code)
    if not sku or plan_code != "qualification_tracking":
        return None
    plan = db.scalar(select(Plan).where(Plan.code == plan_code, Plan.status == "active"))
    product = db.scalar(select(Product).where(
        Product.code == sku, Product.active.is_(True), Product.entitlement_type == RESOURCE_TYPE,
    ))
    price = active_price(db, plan.id) if plan else None
    if not product or not price or price.billing_interval != "year" or price.currency != "CNY" or price.unit_amount <= 0:
        return None
    return product, price


def set_qualification_sale(db: Session, *, price_id: uuid.UUID, enabled: bool) -> tuple[Product, PriceVersion]:
    plan = db.scalar(select(Plan).where(Plan.code == "qualification_tracking").with_for_update())
    if not plan:
        raise HTTPException(404, "资质陪跑套餐不存在")
    quote = db.scalar(select(PriceVersion).where(
        PriceVersion.id == price_id, PriceVersion.plan_id == plan.id,
        PriceVersion.currency == "CNY", PriceVersion.billing_interval == "year",
        PriceVersion.unit_amount > 0,
    ).with_for_update())
    product = db.scalar(select(Product).where(
        Product.code == PLAN_SKUS[plan.code], Product.entitlement_type == RESOURCE_TYPE,
    ).with_for_update())
    if not quote or not product or quote.status not in {"draft", "active"} or quote.retired_at:
        raise HTTPException(409, "只能使用未退役的年付价格版本")
    if enabled:
        current = active_price(db, plan.id)
        if current and current.id != quote.id:
            raise HTTPException(409, "已有另一版本在售，请先下架")
        if quote.effective_at > datetime.now(UTC):
            raise HTTPException(409, "价格尚未生效")
        quote.status = "active"
    else:
        current = active_price(db, plan.id)
        if current and current.id != quote.id:
            raise HTTPException(409, "请使用当前在售版本下架")
        quote.status = "draft"
    # Keep the historical PriceVersion; quotes already used by orders remain immutable.
    plan.status = "active" if enabled else "draft"
    product.active = enabled
    return product, quote


def create_annual_order(db: Session, *, tenant_id, user_id, company_id, plan_code, request_id) -> Order:
    if not pilot_enabled(db, tenant_id):
        raise HTTPException(404, "企业年付试点尚未开放")
    db.execute(select(User.id).where(User.id == user_id, User.tenant_id == tenant_id).with_for_update())
    company = db.scalar(select(Company).where(
        Company.id == company_id, Company.tenant_id == tenant_id,
    ).with_for_update())
    if not company:
        raise HTTPException(404, "企业不存在")
    order_id = uuid.uuid5(uuid.NAMESPACE_URL, f"https://yance.ai/annual/{tenant_id}/{user_id}/{request_id}")
    old = db.scalar(select(Order).where(Order.id == order_id, Order.tenant_id == tenant_id))
    if old:
        if old.resource_id != company_id or old.product_code != PLAN_SKUS.get(plan_code):
            raise HTTPException(409, "请求已关联其他企业或套餐")
        return old
    offer = annual_offer(db, plan_code)
    if not offer:
        raise HTTPException(409, "该套餐未开放购买")
    open_order = db.scalar(select(Order).where(
        Order.tenant_id == tenant_id, Order.resource_id == company_id,
        Order.resource_type == RESOURCE_TYPE, Order.status.in_(("created", "pending")),
    ).order_by(Order.created_at.desc()).limit(1))
    if open_order:
        raise HTTPException(409, detail={
            "code": "open_order_exists", "message": "请先在订单列表处理本企业的待付款订单",
            "order_id": str(open_order.id),
        })
    product, price = offer
    order = Order(
        id=order_id, tenant_id=tenant_id, order_no=f"Y{secrets.token_hex(8).upper()}",
        product_code=product.code, amount=price.unit_amount, currency=price.currency,
        resource_type=RESOURCE_TYPE, resource_id=company.id, subscription_price_version_id=price.id,
        status="created", expires_at=datetime.now(UTC) + timedelta(minutes=settings.order_payment_ttl_minutes),
    )
    db.add(order)
    record_event(db, tenant_id=tenant_id, user_id=user_id, name="checkout_started",
                 event_key=f"checkout_started:{order.id}", properties={"order_id": str(order.id), "product_code": product.code})
    db.commit()
    return order


def annual_order_quote(db: Session, order: Order, product: Product | None) -> PriceVersion | None:
    """Validate the immutable price binding even after the plan has been delisted."""
    quote = db.get(PriceVersion, order.subscription_price_version_id) if order.subscription_price_version_id else None
    plan = db.get(Plan, quote.plan_id) if quote else None
    if (
        not order.resource_id or order.resource_type != RESOURCE_TYPE or not product
        or product.entitlement_type != RESOURCE_TYPE or not plan or PLAN_SKUS.get(plan.code) != product.code
        or quote.billing_interval != "year" or quote.currency != order.currency or quote.unit_amount != order.amount
        or quote.unit_amount <= 0
    ):
        return None
    return quote


def grant_annual_term(db: Session, order: Order, product: Product, quote: PriceVersion, *, paid_at: datetime) -> bool:
    # Serialize all periods for a company, including distinct paid orders.
    company = db.scalar(select(Company).where(
        Company.id == order.resource_id, Company.tenant_id == order.tenant_id,
    ).with_for_update())
    if company is None:
        return False
    existing = db.scalar(select(Subscription.id).where(Subscription.order_id == order.id))
    if existing:
        return True
    latest_end = db.scalar(paid_terms().with_only_columns(
        func.max(Subscription.current_period_end), maintain_column_froms=True,
    ).where(Subscription.company_id == company.id, Subscription.tenant_id == order.tenant_id))
    start = max(paid_at, latest_end) if latest_end else paid_at
    end = annual_period_end(start)
    db.add(Subscription(
        tenant_id=order.tenant_id, company_id=company.id, order_id=order.id,
        plan_id=quote.plan_id, price_version_id=quote.id, provider="annual_order",
        status="active", current_period_start=start, current_period_end=end,
    ))
    db.add(Entitlement(
        tenant_id=order.tenant_id, order_id=order.id, product_id=product.id, resource_type=RESOURCE_TYPE,
        resource_id=company.id, status="active", starts_at=start, expires_at=end,
    ))
    return True
