import json
import time
import uuid
from binascii import Error as BinasciiError
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlencode

from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Signature import PKCS1_v1_5
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.config import settings
from app.core.db import get_db
from app.models.models import Order, Payment, Product, Refund, UserRole
from app.services.applications import material_pack
from app.services.billing.annual_checkout import annual_order_quote
from app.services.billing.plan_features import RESOURCE_TYPE, pilot_enabled
from app.services.commerce.availability import purchase_status
from app.services.commerce.delivery import require_order_report
from app.services.payments import alipay as ali
from app.services.payments import wechat as wx
from app.services.payments.settlement import provider_paid_time, settle_payment

router = APIRouter(prefix="/payments", tags=["payments"])


def _checkout_payment(db: Session, order: Order, provider: str) -> Payment | None:
    """Call while holding the order lock; one provider intent per order.

    Switching channels requires provider-confirmed closure/reconciliation.
    Issuing another payable link can charge twice even if entitlements dedupe.
    """
    if order.expires_at and order.expires_at <= datetime.now(UTC):
        raise HTTPException(409, "订单付款时间已过，请返回订单核对")
    if order.status not in {"created", "pending"}:
        raise HTTPException(status_code=409, detail="Order is not open for payment")
    require_order_report(db, order)
    if order.resource_type == RESOURCE_TYPE and (
        provider not in {"alipay", "wechat"} or not pilot_enabled(db, order.tenant_id)
    ):
        raise HTTPException(409, "该年付订单暂不能发起付款，请在账务页核对")
    existing = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.tenant_id == order.tenant_id).order_by(Payment.created_at.desc()))
    if existing and (existing.provider != provider or existing.status not in {"created", "pending", "expired"}):
        raise HTTPException(status_code=409, detail="该订单已有支付记录，请先核实原渠道交易状态，不会自动创建第二笔支付")
    if order.resource_type == material_pack.RESOURCE_TYPE:
        if provider not in {"alipay", "wechat"} or not material_pack.can_pay_order(db, order, now=datetime.now(UTC)):
            raise HTTPException(409, "材料包订单待核验，请在订单页查询原付款")
        return existing
    if not existing:
        product = db.scalar(select(Product).where(Product.code == order.product_code))
        availability = purchase_status(product) if product else {"purchase_available": False, "purchase_unavailable_reason": "商品当前不可新购，请联系支持核对。"}
        if order.resource_type == RESOURCE_TYPE and product and product.active and annual_order_quote(db, order, product):
            return existing
        if not availability["purchase_available"]:
            raise HTTPException(status_code=409, detail={
                "code": "product_not_available_for_new_orders",
                "message": availability["purchase_unavailable_reason"],
            })
    return existing


# ── Stripe (legacy, kept for reference) ──────────────────────────────
def _stripe_checkout_available() -> bool:
    return bool(settings.stripe_secret_key and settings.stripe_webhook_secret)


# ── Alipay helpers ────────────────────────────────────────────────────
_PLACEHOLDER_MARKERS = ("REPLACE_WITH", "CHANGEME", "YOUR_", "TODO")


def _is_unconfigured(value: str | None) -> bool:
    """True when a credential is missing or still a deployment placeholder."""
    if not value:
        return True
    upper = value.upper()
    return any(marker in upper for marker in _PLACEHOLDER_MARKERS)


def _alipay_available() -> bool:
    return (not _is_unconfigured(settings.alipay_app_id)
        and not _is_unconfigured(settings.alipay_private_key)
        and _alipay_notify_available())


def _alipay_notify_available() -> bool:
    return not _is_unconfigured(settings.alipay_app_id) and not _is_unconfigured(
        settings.alipay_public_key
    )


def _alipay_gateway_url() -> str:
    if settings.alipay_sandbox:
        return "https://openapi-sandbox.dl.alipaydev.com/gateway.do"
    return settings.alipay_gateway


def _load_rsa_private_key(raw: str):
    """Import an RSA private key in PEM, single-line base64, PKCS#8 or PKCS#1.

    Raises HTTPException 503 (not 500) when the key is malformed, so a bad
    deployment surfaces as "provider not configured".
    """
    key_text = raw.replace("\\n", "\n").strip()
    if not key_text.startswith("-----BEGIN"):
        # PKCS#8 DER starts with the AlgorithmIdentifier for rsaEncryption:
        # base64 "MIIEvQIBADANBgkqhkiG9w0BAQEF..." ; PKCS#1 RSAPrivateKey has
        # no such header and starts with the version integer instead.
        if "MIIEvQIBADANBgkqhkiG9w0BAQEF" in key_text[:64]:
            key_text = f"-----BEGIN PRIVATE KEY-----\n{key_text}\n-----END PRIVATE KEY-----"
        else:
            key_text = f"-----BEGIN RSA PRIVATE KEY-----\n{key_text}\n-----END RSA PRIVATE KEY-----"
    try:
        return RSA.import_key(key_text)
    except (ValueError, IndexError, TypeError) as exc:
        raise HTTPException(
            status_code=503, detail="Alipay private key is not configured correctly"
        ) from exc


def _build_alipay_sign(params: dict) -> str:
    """Build RSA-SHA256 sign for Alipay request."""
    # Sort keys alphabetically, exclude only "sign"; sign_type MUST take part
    # in the signing payload (verified against the live gateway: requests
    # whose signature excludes sign_type fail with invalid-signature).
    sorted_items = sorted(
        (k, v) for k, v in params.items() if v != "" and v is not None and k != "sign"
    )
    raw_string = "&".join(f"{k}={v}" for k, v in sorted_items)
    rsa_key = _load_rsa_private_key(settings.alipay_private_key)
    signer = PKCS1_v1_5.new(rsa_key)
    h = SHA256.new(raw_string.encode("utf-8"))
    signature = signer.sign(h)
    from base64 import b64encode

    return b64encode(signature).decode("utf-8")


def _verify_alipay_sign(params: dict, signature: str) -> bool:
    """Verify Alipay async notify signature."""
    sorted_items = sorted(
        (k, v)
        for k, v in params.items()
        if v != "" and v is not None and k not in ("sign", "sign_type")
    )
    raw_string = "&".join(f"{k}={v}" for k, v in sorted_items)
    public_key = settings.alipay_public_key
    if "\\n" in public_key:
        public_key = public_key.replace("\\n", "\n")
    if not public_key.startswith("-----BEGIN"):
        public_key = f"-----BEGIN PUBLIC KEY-----\n{public_key}\n-----END PUBLIC KEY-----"
    rsa_key = RSA.import_key(public_key)
    verifier = PKCS1_v1_5.new(rsa_key)
    h = SHA256.new(raw_string.encode("utf-8"))
    from base64 import b64decode

    return verifier.verify(h, b64decode(signature, validate=True))


@router.post("/alipay/page-pay")
def alipay_page_pay(
    order_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> dict:
    """Create Alipay PC website payment URL (电脑网站支付)."""
    if not _alipay_available():
        raise HTTPException(status_code=503, detail="Alipay not configured")

    order = db.scalar(
        select(Order).where(Order.id == order_id, Order.tenant_id == principal.tenant_id).with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.resource_type == RESOURCE_TYPE and principal.role not in {UserRole.owner, UserRole.admin}:
        raise HTTPException(403, "仅企业管理员可发起年付付款")
    if order.resource_type == material_pack.RESOURCE_TYPE and principal.role not in {UserRole.owner, UserRole.admin}:
        raise HTTPException(403, "仅企业管理员可发起材料包付款")
    if order.status == "paid":
        raise HTTPException(status_code=400, detail="Order already paid")
    if order.currency.upper() != "CNY":
        raise HTTPException(status_code=400, detail="Alipay checkout requires CNY")

    existing = _checkout_payment(db, order, "alipay")
    if existing and (
        existing.status == "expired"
        or existing.created_at + timedelta(minutes=settings.order_payment_ttl_minutes) <= datetime.now(UTC)
    ):
        from app.services.payments.lifecycle import close_payment
        if not close_payment(db, existing):
            raise HTTPException(409, "原支付状态正在核对，请稍后重试")
        attempt = len(list(db.scalars(select(Payment.id).where(Payment.order_id == order.id))))
        out_trade_no = f"{order.order_no}-{attempt + 1}"
        existing = None
    else:
        out_trade_no = existing.provider_trade_no if existing else order.order_no
    subject = f"yance.ai - {order.product_code}"
    total_amount = f"{order.amount:.2f}"

    biz_content = {
        "out_trade_no": out_trade_no,
        "product_code": "FAST_INSTANT_TRADE_PAY",
        "total_amount": total_amount,
        "subject": subject,
        "body": subject,
        "timeout_express": f"{max(1, int(((order.expires_at or datetime.now(UTC) + timedelta(minutes=settings.order_payment_ttl_minutes)) - datetime.now(UTC)).total_seconds() / 60))}m",
    }

    params = {
        "app_id": settings.alipay_app_id,
        "method": "alipay.trade.page.pay",
        "charset": "utf-8",
        "sign_type": "RSA2",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "version": "1.0",
        "notify_url": settings.alipay_notify_url,
        "return_url": settings.alipay_return_url,
        # separators must be compact: Alipay re-serializes biz_content without
        # spaces when verifying, so a default json.dumps (", ", ": ") breaks
        # the signature (gateway error: invalid-signature).
        # NOTE: "format" is intentionally omitted — the verified reference
        # implementation (fengyuxueye, alipay-sdk) does not send it.
        "biz_content": json.dumps(biz_content, ensure_ascii=False, separators=(",", ":")),
    }

    params["sign"] = _build_alipay_sign(params)

    # Store payment record
    payment = Payment(
        tenant_id=principal.tenant_id,
        order_id=order.id,
        provider="alipay",
        provider_trade_no=out_trade_no,
        amount=order.amount,
        currency=order.currency,
        status="created",
    )
    if not existing:
        db.add(payment)
    db.commit()

    gateway = _alipay_gateway_url()
    # Strict percent-encoding (safe=''): unencoded '/' in notify_url/return_url
    # passes Python's urlencode default but breaks Alipay's gateway signature
    # verification (verified by bisect against the working reference request).
    payment_url = f"{gateway}?{urlencode(params, quote_via=quote, safe='')}"
    return {"url": payment_url, "out_trade_no": out_trade_no}


@router.post("/alipay/notify", response_class=PlainTextResponse)
async def alipay_notify(request: Request, db: Session = Depends(get_db)) -> str:
    """Alipay async payment notification (POST). Must return 'success' or 'fail'."""
    body = await request.body()
    form_data = dict(await request.form()) if body else {}

    if not _alipay_notify_available():
        return "fail"

    sign = form_data.pop("sign", "")
    form_data.pop("sign_type", None)

    try:
        signature_valid = bool(sign) and _verify_alipay_sign(form_data, sign)
    except (BinasciiError, IndexError, TypeError, ValueError):
        signature_valid = False
    if not signature_valid:
        return "fail"
    if form_data.get("app_id") != settings.alipay_app_id:
        return "fail"
    if settings.alipay_seller_id and form_data.get("seller_id") != settings.alipay_seller_id:
        return "fail"

    trade_status = form_data.get("trade_status", "")
    out_trade_no = form_data.get("out_trade_no", "")
    trade_no = form_data.get("trade_no", "")

    if not out_trade_no:
        return "fail"

    payment = db.scalar(
        select(Payment).where(
            Payment.provider == "alipay",
            Payment.provider_trade_no == out_trade_no,
        )
    )
    if not payment:
        return "fail"

    payment.alipay_trade_no = trade_no
    payment.raw_response = {
        "out_trade_no": out_trade_no,
        "trade_no": trade_no,
        "trade_status": trade_status,
        "total_amount": form_data.get("total_amount"),
    }

    if trade_status in {"TRADE_SUCCESS", "TRADE_FINISHED"}:
        if not trade_no:
            return "fail"
        result = settle_payment(
            db,
            payment=payment,
            provider_event_id=f"{trade_no}:{trade_status}",
            event_type=trade_status,
            paid_amount=form_data.get("total_amount"),
            currency="CNY",
            payload=body,
            paid_at=provider_paid_time(form_data.get("gmt_payment")),
        )
        return "success" if result.accepted else "fail"
    elif trade_status == "TRADE_CLOSED":
        if payment.status != "completed":
            payment.status = "expired"

    db.commit()
    return "success"


def query_alipay_payment(db: Session, payment: Payment) -> dict:
    state, raw = ali.call("alipay.trade.query", {"out_trade_no": payment.provider_trade_no}, _build_alipay_sign)
    if state.get("code") != "10000":
        return {"status": payment.status, "queried": False}
    if state.get("out_trade_no") != payment.provider_trade_no:
        raise HTTPException(502, "Alipay query order mismatch")
    seller = state.get("seller_id") or state.get("seller_user_id")
    if settings.alipay_seller_id and seller and seller != settings.alipay_seller_id:
        raise HTTPException(502, "Alipay query merchant mismatch")
    status = state.get("trade_status")
    if status in {"TRADE_SUCCESS", "TRADE_FINISHED"}:
        trade_no = state.get("trade_no")
        if not trade_no:
            raise HTTPException(502, "Alipay query missing transaction")
        payment.alipay_trade_no = trade_no
        result = settle_payment(db, payment=payment,
            provider_event_id=f"{trade_no}:{status}", event_type=status,
            paid_amount=state.get("total_amount"), currency="CNY", payload=raw,
            paid_at=provider_paid_time(state.get("send_pay_date")))
        if not result.accepted:
            raise HTTPException(409, detail={"code": result.error_code, "message": "付款结果需要核对，请联系支持"})
        return {"status": "paid", "queried": True, "trade_state": status}
    return {"status": payment.status, "queried": True, "trade_state": status}


@router.post("/alipay/query")
def alipay_query(
    order_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> dict:
    if not _alipay_available() or not _alipay_notify_available():
        raise HTTPException(503, "Alipay not configured")
    order = db.scalar(select(Order).where(Order.id == order_id, Order.tenant_id == principal.tenant_id).with_for_update())
    if not order:
        raise HTTPException(404, "Order not found")
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.tenant_id == order.tenant_id, Payment.provider == "alipay").order_by(Payment.created_at.desc()))
    if not payment:
        return {"status": order.status, "queried": False}
    return query_alipay_payment(db, payment)


@router.post("/alipay/return")
async def alipay_return(request: Request, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    """Alipay sync return (GET redirect). Verify and return order status."""
    params = dict(request.query_params)
    if not _alipay_notify_available():
        raise HTTPException(status_code=503, detail="Alipay verification is not configured")
    sign = params.pop("sign", "")
    params.pop("sign_type", None)

    try:
        signature_valid = bool(sign) and _verify_alipay_sign(params, sign)
    except (BinasciiError, IndexError, TypeError, ValueError):
        signature_valid = False
    if not signature_valid:
        raise HTTPException(status_code=400, detail="Invalid signature")

    if params.get("app_id") != settings.alipay_app_id:
        raise HTTPException(400, "Alipay application mismatch")
    out_trade_no = params.get("out_trade_no", "")
    trade_no = params.get("trade_no", "")

    payment = db.scalar(
        select(Payment).where(
            Payment.provider == "alipay",
            Payment.tenant_id == principal.tenant_id,
            Payment.provider_trade_no == out_trade_no,
        )
    )
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")

    return {
        "out_trade_no": out_trade_no,
        "trade_no": trade_no,
        "status": payment.status,
        "order_id": str(payment.order_id),
    }


# ── WeChat Pay APIv3 (Native QR) ───────────────────────────────────────
def _wechat_out_trade_no(order: Order) -> str:
    """Stable merchant order number: same order reuses one out_trade_no so the
    QR can be re-scanned and the active-query compensation can find it."""
    return order.order_no


@router.post("/wechat/native")
def wechat_native(
    order_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> dict:
    """Create a WeChat Native order; returns code_url for QR rendering."""
    if not wx.is_wechat_configured():
        raise HTTPException(status_code=503, detail="WeChat Pay not configured")

    order = db.scalar(
        select(Order).where(Order.id == order_id, Order.tenant_id == principal.tenant_id).with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.resource_type == RESOURCE_TYPE and principal.role not in {UserRole.owner, UserRole.admin}:
        raise HTTPException(403, "仅企业管理员可发起年付付款")
    if order.resource_type == material_pack.RESOURCE_TYPE and principal.role not in {UserRole.owner, UserRole.admin}:
        raise HTTPException(403, "仅企业管理员可发起材料包付款")
    if order.status == "paid":
        raise HTTPException(status_code=400, detail="Order already paid")
    if order.currency.upper() != "CNY":
        raise HTTPException(status_code=400, detail="WeChat checkout requires CNY")

    existing = _checkout_payment(db, order, "wechat")
    out_trade_no = existing.provider_trade_no if existing else _wechat_out_trade_no(order)
    if existing and existing.status == "completed":
        raise HTTPException(status_code=400, detail="Order already paid")

    total_fen = int(Decimal(str(order.amount)) * 100)
    now = datetime.now(UTC)
    expires = min(order.expires_at or now + timedelta(hours=1), (existing.created_at if existing else now) + timedelta(hours=1))
    if existing and existing.status in {"created", "pending"} and existing.raw_response and existing.raw_response.get("code_url"):
        if expires > now:
            return {"code_url": existing.raw_response["code_url"], "out_trade_no": existing.provider_trade_no, "amount_fen": total_fen, "expires_at": expires.isoformat()}
    if existing and (existing.status == "expired" or existing.raw_response.get("code_url")):
        from app.services.payments.lifecycle import close_payment
        if not close_payment(db, existing):
            raise HTTPException(409, "原支付状态正在核对，请稍后重试")
        attempt = len(list(db.scalars(select(Payment.id).where(Payment.order_id == order.id))))
        out_trade_no = f"{order.order_no}-{attempt + 1}"
        existing = None
        expires = min(order.expires_at or now + timedelta(hours=1), now + timedelta(hours=1))
    description = f"yance.ai - {order.product_code}"
    payment = existing or Payment(tenant_id=principal.tenant_id, order_id=order.id,
        provider="wechat", provider_trade_no=out_trade_no, amount=order.amount,
        currency=order.currency, status="created")
    if not existing:
        db.add(payment)
    db.commit()
    db.scalar(select(Order).where(Order.id == order.id).with_for_update())
    code_url, error = wx.create_native_order(out_trade_no, total_fen, description, settings.wxpay_notify_url, expires_at=expires.isoformat())
    if not code_url:
        raise HTTPException(502, f"WeChat native order failed: {error}")
    payment.raw_response = {"code_url": code_url}
    db.commit()

    return {"code_url": code_url, "out_trade_no": out_trade_no, "amount_fen": total_fen, "expires_at": expires.isoformat()}


@router.post("/wechat/notify")
async def wechat_notify(request: Request, db: Session = Depends(get_db)) -> dict:
    """WeChat Pay APIv3 async callback: verify signature, decrypt, settle once."""
    body = await request.body()
    text = body.decode("utf-8", errors="replace")
    timestamp = request.headers.get("wechatpay-timestamp", "")
    nonce = request.headers.get("wechatpay-nonce", "")
    signature = request.headers.get("wechatpay-signature", "")
    serial = request.headers.get("wechatpay-serial", "")

    if not wx.is_wechat_configured() or not wx.verify_notify_signature(
        timestamp, nonce, text, signature, serial
    ):
        return {"code": "FAIL", "message": "签名验证失败"}

    try:
        payload = json.loads(text)
        resource = payload.get("resource") or {}
        result = wx.decrypt_resource(resource)
    except (ValueError, KeyError, TypeError):
        return {"code": "FAIL", "message": "回调解密失败"}

    out_trade_no = result.get("out_trade_no", "")
    trade_state = result.get("trade_state", "")
    transaction_id = result.get("transaction_id", "")
    if not wx.trade_identity_matches(result):
        return {"code": "FAIL", "message": "商户或应用不匹配"}
    total_fen = (result.get("amount") or {}).get("total")

    payment = db.scalar(
        select(Payment).where(
            Payment.provider == "wechat",
            Payment.provider_trade_no == out_trade_no,
        )
    )
    if not payment:
        return {"code": "FAIL", "message": "订单不存在"}

    payment.raw_response = {
        "transaction_id": transaction_id,
        "trade_state": trade_state,
        "total_fen": total_fen,
    }
    if trade_state == "SUCCESS":
        if not transaction_id:
            return {"code": "FAIL", "message": "缺少交易号"}
        settle = settle_payment(
            db,
            payment=payment,
            provider_event_id=transaction_id,
            event_type=str(payload.get("event_type") or "TRANSACTION.SUCCESS"),
            paid_amount=Decimal(str(total_fen)) / 100 if isinstance(total_fen, int) and not isinstance(total_fen, bool) else None,
            currency=(result.get("amount") or {}).get("currency", ""),
            payload=body,
            paid_at=provider_paid_time(result.get("success_time")),
        )
        if not settle.accepted:
            return {"code": "FAIL", "message": settle.error_code or "结算被拒绝"}
        return {"code": "SUCCESS", "message": "成功"}
    if trade_state in {"CLOSED", "REVOKED", "PAYERROR"} and payment.status == "created":
        payment.status = "expired"
    db.commit()
    return {"code": "SUCCESS", "message": "成功"}


@router.post("/wechat/query")
def wechat_query(
    order_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> dict:
    """Active query compensation: if WeChat says SUCCESS but the callback has
    not arrived yet, settle through the same idempotent path."""
    if not wx.is_wechat_configured():
        raise HTTPException(status_code=503, detail="WeChat Pay not configured")
    order = db.scalar(
        select(Order).where(Order.id == order_id, Order.tenant_id == principal.tenant_id).with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id,
        Payment.tenant_id == order.tenant_id, Payment.provider == "wechat").order_by(Payment.created_at.desc()))
    if not payment:
        return {"status": order.status, "queried": False}
    from app.services.payments.lifecycle import query_payment
    result = query_payment(db, payment)
    return {"status": "paid" if result.get("status") == "paid" else order.status, **result}


@router.post("/checkout")
def create_checkout_session(
    order_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> dict:
    """Unified checkout: auto-selects Alipay if configured, falls back to Stripe."""
    if _alipay_available():
        return alipay_page_pay(order_id, principal, db)

    # Fallback to Stripe
    if not _stripe_checkout_available():
        raise HTTPException(status_code=503, detail="No payment provider configured")

    import stripe

    stripe.api_key = settings.stripe_secret_key

    order = db.scalar(
        select(Order).where(Order.id == order_id, Order.tenant_id == principal.tenant_id).with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    existing = _checkout_payment(db, order, "stripe")
    if existing:
        session = stripe.checkout.Session.retrieve(existing.stripe_session_id)
        return {"url": session.url, "session_id": session.id}
    unit_amount = int(order.amount * 100)
    session = stripe.checkout.Session.create(
        idempotency_key=f"yance-checkout:{order.id}",
        mode="payment",
        currency=order.currency.lower(),
        line_items=[
            {
                "price_data": {
                    "currency": order.currency.lower(),
                    "product_data": {"name": order.product_code},
                    "unit_amount": unit_amount,
                },
                "quantity": 1,
            }
        ],
        success_url="https://yance.ai/success?session_id={CHECKOUT_SESSION_ID}",
        cancel_url="https://yance.ai/cancel",
        metadata={"order_id": str(order.id), "tenant_id": str(principal.tenant_id)},
    )

    payment = Payment(
        tenant_id=principal.tenant_id,
        order_id=order.id,
        provider="stripe",
        provider_trade_no=session.id,
        amount=order.amount,
        currency=order.currency,
        stripe_session_id=session.id,
        status="created",
    )
    db.add(payment)
    db.commit()

    return {"url": session.url, "session_id": session.id}


@router.post("/webhook")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)) -> dict:
    """Stripe webhook handler (legacy)."""
    import stripe

    stripe.api_key = settings.stripe_secret_key

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")

    if not settings.stripe_webhook_secret:
        raise HTTPException(status_code=503, detail="Stripe webhook not configured")

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, settings.stripe_webhook_secret)
    except (TypeError, ValueError, stripe.error.SignatureVerificationError) as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook signature") from exc

    replayed = False
    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        payment = db.scalar(
            select(Payment).where(
                Payment.provider == "stripe",
                Payment.stripe_session_id == session["id"],
            )
        )
        if not payment:
            raise HTTPException(status_code=400, detail="Payment not found")
        metadata = session.get("metadata") or {}
        if metadata.get("order_id") != str(payment.order_id) or metadata.get("tenant_id") != str(
            payment.tenant_id
        ):
            raise HTTPException(status_code=400, detail="Payment metadata mismatch")
        if session.get("payment_status") != "paid":
            raise HTTPException(status_code=400, detail="Checkout session is not paid")
        try:
            paid_amount = Decimal(str(session["amount_total"])) / Decimal("100")
        except (InvalidOperation, KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid payment amount") from exc

        payment.raw_response = {
            "id": session["id"],
            "payment_status": session.get("payment_status"),
            "amount_total": session.get("amount_total"),
            "currency": session.get("currency"),
        }
        result = settle_payment(
            db,
            payment=payment,
            provider_event_id=event["id"],
            event_type=event["type"],
            paid_amount=paid_amount,
            currency=session.get("currency", ""),
            payload=payload,
        )
        if not result.accepted:
            raise HTTPException(status_code=400, detail=result.error_code or "Settlement rejected")
        replayed = result.replayed

    return {"received": True, "replayed": replayed}


# ─── 银行对公转账 ─────────────────────────────────────────────

bank_router = APIRouter(prefix="/bank", tags=["bank-transfer"])


@bank_router.get("/info")
def get_bank_info(
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
):
    """返回公司对公账户信息，供客户端展示银行转账方式。"""
    if not all(
        (
            settings.company_name,
            settings.company_tax_id,
            settings.company_bank_name,
            settings.company_bank_account,
        )
    ):
        raise HTTPException(status_code=503, detail="Bank transfer is not configured")
    return {
        "company_name": settings.company_name,
        "tax_id": settings.company_tax_id,
        "bank_name": settings.company_bank_name,
        "bank_account": settings.company_bank_account,
    }


class BankReceiptUpload(BaseModel):
    receipt_url: str


@bank_router.post("/orders/{order_id}/receipt")
def upload_bank_receipt(
    order_id: str,
    body: BankReceiptUpload,
    db: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """客户提交银行转账凭证，创建待核实的 Payment 记录。"""
    raise HTTPException(status_code=501, detail="Bank transfer verification is not available")


@bank_router.post("/payments/{payment_id}/verify")
def verify_bank_transfer(
    payment_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """管理端核实银行转账到账，将订单标记为已支付。"""
    raise HTTPException(status_code=501, detail="Bank transfer verification is not available")


@router.post("/wechat/refund-notify")
async def wechat_refund_notify(request: Request, db: Session = Depends(get_db)) -> dict:
    from app.services.payments.refunds import complete_refund
    body = await request.body()
    if not wx.is_wechat_configured() or not wx.verify_notify_signature(
        request.headers.get("wechatpay-timestamp", ""), request.headers.get("wechatpay-nonce", ""),
        body.decode("utf-8", errors="replace"), request.headers.get("wechatpay-signature", ""),
        request.headers.get("wechatpay-serial", ""),
    ):
        raise HTTPException(400, "Invalid refund signature")
    try:
        result = wx.decrypt_resource(json.loads(body).get("resource") or {})
        refund = db.scalar(select(Refund).where(Refund.provider == "wechat", Refund.provider_refund_no == result.get("out_refund_no")))
        if not refund:
            raise HTTPException(404, "Refund not found")
        payment = db.get(Payment, refund.payment_id)
        merchant = settings.wxpay_sp_mch_id if settings.wxpay_mode == "partner" else settings.wxpay_mch_id
        if result.get("mchid") != merchant or result.get("out_trade_no") != payment.provider_trade_no:
            raise HTTPException(400, "Refund merchant or order mismatch")
        if result.get("refund_status") != "SUCCESS":
            return {"code": "SUCCESS", "message": "退款尚未完成，保留待核对状态"}
        amounts = result.get("amount") or {}
        if amounts.get("total") != int(Decimal(str(payment.amount)) * 100):
            raise HTTPException(400, "Refund total mismatch")
        amount = amounts.get("refund")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise HTTPException(400, "Invalid refund amount")
        complete_refund(db, refund, provider_id=result.get("refund_id", ""), amount=Decimal(amount)/100,
            currency=amounts.get("currency", ""), payload=body)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, "Invalid refund notification") from exc
    return {"code": "SUCCESS", "message": "成功"}
