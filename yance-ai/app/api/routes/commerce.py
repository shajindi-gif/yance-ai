import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.config import settings
from app.core.db import get_db
from app.models.models import (
    Application,
    Company,
    Deliverable,
    Entitlement,
    Invoice,
    Opportunity,
    Order,
    Payment,
    Product,
    Task,
    User,
    UserRole,
)
from app.schemas.schemas import (
    CommerceOut,
    InvoiceCreate,
    InvoiceOut,
    OrderCreate,
    OrderOut,
    PaymentCreate,
)
from app.services.analytics.events import record_event
from app.services.applications import material_pack
from app.services.commerce.availability import purchase_status
from app.services.commerce.delivery import require_order_report
from app.services.invoice.generator import generate_invoice_pdf
from app.services.report.snapshot import report_bytes

router = APIRouter(tags=["orders", "payments", "invoices"])


def _generate_invoice_no() -> str:
    """Generate invoice number: YYMMDD + 6 random digits"""
    date_part = time.strftime("%y%m%d")
    rand_part = secrets.token_hex(3).upper()  # 6 hex chars
    return f"{date_part}{rand_part}"


@router.get("/orders", response_model=list[OrderOut])
def list_orders(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> list[Order]:
    return list(db.scalars(select(Order).where(Order.tenant_id == principal.tenant_id)).all())


@router.get("/orders/by-no/{order_no}", response_model=OrderOut)
def get_order_by_number(
    order_no: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> Order:
    payment_orders = select(Payment.order_id).where(
        Payment.tenant_id == principal.tenant_id,
        Payment.provider_trade_no == order_no,
    )
    order = db.scalar(select(Order).where(
        Order.tenant_id == principal.tenant_id,
        or_(Order.order_no == order_no, Order.id.in_(payment_orders)),
    ))
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.post("/orders", response_model=CommerceOut, status_code=201)
def create_order(
    payload: OrderCreate,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
) -> Order:
    request_order_id = None
    if payload.client_request_id:
        # Stable, principal-scoped ID plus a row lock make retries atomic without
        # changing the schema or historical orders. UUID is never authorization.
        request_order_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"https://yance.ai/orders/v1/{principal.tenant_id}/{principal.user.id}/{payload.client_request_id}",
        )
        db.execute(select(User.id).where(User.id == principal.user.id).with_for_update())
        existing = db.scalar(
            select(Order).where(
                Order.id == request_order_id, Order.tenant_id == principal.tenant_id
            )
        )
        if existing:
            if (
                existing.product_code != payload.product_code
                or existing.resource_id != payload.resource_id
            ):
                raise HTTPException(
                    status_code=409, detail="该请求已关联其他订单内容，请返回订单核对"
                )
            return existing
    product = db.scalar(
        select(Product).where(Product.code == payload.product_code, Product.active.is_(True))
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    availability = purchase_status(product)
    is_material_pack = product.code == material_pack.SKU and material_pack.sales_enabled(db, principal.tenant_id)
    if not availability["purchase_available"] and not is_material_pack:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "product_not_available_for_new_orders",
                "message": availability["purchase_unavailable_reason"],
            },
        )
    if not payload.resource_id:
        raise HTTPException(status_code=400, detail="A product resource is required")
    resource_model = Application if is_material_pack else (
        Company if product.entitlement_type == "report" else Opportunity
    )
    resource = db.scalar(
        select(resource_model).where(
            resource_model.id == payload.resource_id,
            resource_model.tenant_id == principal.tenant_id,
        ).with_for_update()
    )
    if not resource:
        raise HTTPException(status_code=404, detail="Product resource not found")
    now = datetime.now(UTC)
    manifest_sha256 = None
    if is_material_pack:
        if principal.auth_kind == "api_key" or principal.role not in {UserRole.owner, UserRole.admin}:
            raise HTTPException(403, "仅企业管理员可购买申报材料包")
        manifest_sha256 = material_pack.approved_checkout_hash(db, resource, now=now)
        if manifest_sha256 is None:
            raise HTTPException(409, "请先核验当前批次和全部必需材料")
        if material_pack.has_entitlement(db, resource, now=now):
            raise HTTPException(409, "该项目的材料包权益已生效")
        open_pack_order = db.scalar(select(Order.id).where(
            Order.tenant_id == principal.tenant_id,
            Order.resource_type == material_pack.RESOURCE_TYPE,
            Order.resource_id == resource.id,
            Order.status.in_(("created", "pending")),
        ).limit(1))
        if open_pack_order:
            raise HTTPException(409, detail={"code": "open_order_exists",
                "message": "该项目已有待付款订单，请从订单页继续。", "order_id": str(open_pack_order)})
        amount = product.promotional_price if product.promotional_price is not None else product.price
        if amount <= 0:
            raise HTTPException(409, "材料包待设置正式价格")
    report = None
    if product.entitlement_type == "report" and not is_material_pack:
        report = db.scalar(
            select(Deliverable).join(Task, Task.id == Deliverable.task_id).where(
                Task.tenant_id == principal.tenant_id,
                Task.company_id == payload.resource_id,
                Task.status.in_(["delivered", "accepted"]),
                Deliverable.tenant_id == principal.tenant_id,
                Deliverable.company_id == payload.resource_id,
                Deliverable.deliverable_type == "policy_scan",
                Deliverable.status.in_(["generated", "delivered", "accepted"]),
                Deliverable.frozen_pdf.is_not(None),
            ).order_by(Deliverable.created_at.desc(), Deliverable.version.desc())
        )
        if report is None or not (report.content_json or {}).get("total_matches", 0):
            raise HTTPException(409, detail={
                "code": "report_not_ready",
                "message": "请先完成政策扫描并生成有匹配记录的报告，再购买该固定版本。尚未创建订单。",
            })
        try:
            from app.services.report.quality import ReportQualityError, assert_sellable_report_in_db

            assert_sellable_report_in_db(db, report.content_json)
        except ReportQualityError as exc:
            raise HTTPException(409, detail={
                "code": "report_quality_gate_failed",
                "message": "当前报告未通过结构化机会卡片与引用门禁，暂不可购买。请重新扫描或联系支持核对后再下单。",
                "reason": str(exc),
            }) from exc
        report_bytes(report)
        owned = db.scalar(select(Entitlement.id).join(Order, Order.id == Entitlement.order_id).where(
            Entitlement.tenant_id == principal.tenant_id, Entitlement.status == "active",
            Order.tenant_id == principal.tenant_id, Order.status == "paid",
            Order.report_deliverable_id == report.id, Order.resource_id == payload.resource_id,
        ))
        if owned:
            raise HTTPException(409, detail={"code": "report_already_owned",
                "message": "当前报告版本已有有效权益，请前往报告页下载，无需重复购买。"})
        open_order = db.scalar(select(Order).where(
            Order.tenant_id == principal.tenant_id, Order.resource_id == payload.resource_id,
            Order.report_deliverable_id == report.id, Order.product_code == product.code,
            Order.status.in_(["created", "pending"]),
        ))
        if open_order:
            raise HTTPException(409, detail={"code": "open_order_exists",
                "message": "该报告已有待付款订单，请到订单列表继续付款，避免重复下单。",
                "order_id": str(open_order.id)})
    order = Order(
        **({"id": request_order_id} if request_order_id else {}),
        tenant_id=principal.tenant_id,
        order_no=f"Y{secrets.token_hex(8).upper()}",
        product_code=product.code,
        amount=product.promotional_price
        if product.promotional_price is not None
        else product.price,
        currency="CNY",
        resource_type=material_pack.RESOURCE_TYPE if is_material_pack else product.entitlement_type,
        resource_id=payload.resource_id,
        material_pack_manifest_sha256=manifest_sha256,
        report_deliverable_id=report.id if report else None,
        status="created",
        expires_at=datetime.now(UTC) + timedelta(minutes=settings.order_payment_ttl_minutes),
    )
    db.add(order)
    db.flush()
    record_event(
        db,
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        name="checkout_started",
        event_key=f"checkout_started:{order.id}",
        properties={"order_id": str(order.id), "product_code": order.product_code},
    )
    db.commit()
    db.refresh(order)
    return order


@router.post("/payments", response_model=CommerceOut, status_code=202)
def create_payment_skeleton(
    payload: PaymentCreate,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
    db: Session = Depends(get_db),
) -> Payment:
    raise HTTPException(
        status_code=501,
        detail="Payments can only be created by a configured checkout provider",
    )


@router.post("/invoices", response_model=InvoiceOut, status_code=202)
def create_invoice(
    payload: InvoiceCreate,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
    db: Session = Depends(get_db),
) -> Invoice:
    """Create invoice (payment voucher) record for an order.

    Note: the generated PDF is a payment voucher for reconciliation,
    NOT a tax invoice. Formal tax invoices are issued via manual review.
    """
    order = db.scalar(
        select(Order).where(Order.id == payload.order_id, Order.tenant_id == principal.tenant_id).with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != "paid":
        raise HTTPException(status_code=400, detail="Order must be paid before invoicing")

    existing = db.scalar(select(Invoice).where(Invoice.order_id == order.id, Invoice.tenant_id == principal.tenant_id, Invoice.status != "rejected").order_by(Invoice.created_at.desc()))
    if existing:
        if (existing.title, existing.tax_number, existing.invoice_type) != (payload.title, payload.tax_number, payload.invoice_type or "vat_normal"):
            raise HTTPException(status_code=409, detail="该订单已有开票申请，请联系管理员核实后更正")
        return existing

    invoice_no = _generate_invoice_no()

    invoice = Invoice(
        tenant_id=principal.tenant_id,
        order_id=order.id,
        invoice_no=invoice_no,
        title=payload.title,
        tax_number=payload.tax_number,
        address_phone=payload.address_phone,
        bank_account=payload.bank_account,
        seller_name=settings.company_name,
        seller_tax_number=settings.company_tax_id,
        items_json=[
            {
                "name": order.product_code,
                "spec": "",
                "unit": "次",
                "qty": 1,
                "price": float(order.amount),
                "amount": float(order.amount),
                "tax_rate": 0,
                "tax": 0,
            }
        ],
        amount=order.amount,
        tax_amount=0,
        total_amount=order.amount,
        invoice_type=payload.invoice_type or "vat_normal",
        # 数电票人工闭环：申请即进入后台待办，运营在电子税务局开票后上传凭证
        status="requested",
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


@router.post("/invoices/{invoice_id}/generate-pdf")
async def generate_invoice(
    invoice_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
    db: Session = Depends(get_db),
) -> dict:
    """Generate PDF for an existing invoice."""
    invoice = db.scalar(
        select(Invoice).where(
            Invoice.id == invoice_id,
            Invoice.tenant_id == principal.tenant_id,
        )
    )
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    pdf_path = await generate_invoice_pdf(invoice)
    invoice.pdf_path = pdf_path
    # 付款凭证 PDF 与数电票状态解耦：生成凭证不再改变开票流程状态
    # （requested/issued/rejected 由后台开具/驳回驱动）。
    if invoice.status not in ("requested", "issued", "rejected"):
        invoice.status = "generated"
    db.commit()

    return {"pdf_path": pdf_path, "invoice_no": invoice.invoice_no}


@router.get("/invoices/{invoice_id}/download")
async def download_invoice(
    invoice_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """Download payment voucher PDF (not a tax invoice)."""
    invoice = db.scalar(
        select(Invoice).where(
            Invoice.id == invoice_id,
            Invoice.tenant_id == principal.tenant_id,
        )
    )
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if not invoice.pdf_path:
        raise HTTPException(status_code=404, detail="Invoice PDF not generated yet")

    return FileResponse(
        invoice.pdf_path,
        media_type="application/pdf",
        filename=f"付款凭证_{invoice.invoice_no}.pdf",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/invoices/{invoice_id}/voucher")
async def download_invoice_voucher(
    invoice_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """Download the issued e-invoice file (数电票) uploaded by the operator."""
    invoice = db.scalar(
        select(Invoice).where(
            Invoice.id == invoice_id,
            Invoice.tenant_id == principal.tenant_id,
        )
    )
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.status != "issued" or not invoice.voucher_data:
        raise HTTPException(status_code=404, detail="发票尚未开具")

    from urllib.parse import quote

    from fastapi.responses import Response

    filename = quote(invoice.voucher_filename or f"einvoice_{invoice.invoice_no}")
    return Response(
        content=invoice.voucher_data,
        media_type=invoice.voucher_content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store"
        },
    )


@router.get("/invoices", response_model=list[InvoiceOut])
def list_invoices(
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> list[Invoice]:
    return list(
        db.scalars(
            select(Invoice)
            .where(Invoice.tenant_id == principal.tenant_id)
            .order_by(Invoice.created_at.desc())
        ).all()
    )


@router.get("/orders/{order_id}/checkout")
def checkout_state(
    order_id: uuid.UUID,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin, UserRole.member)),
    db: Session = Depends(get_db),
):
    order = db.scalar(select(Order).where(Order.id == order_id, Order.tenant_id == principal.tenant_id))
    if not order:
        raise HTTPException(404, "订单不存在")
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id,
        Payment.tenant_id == principal.tenant_id).order_by(Payment.created_at.desc()))
    can_continue = order.status in {"created", "pending"} and (order.expires_at is None or order.expires_at > datetime.now(UTC))
    reason = None
    if can_continue:
        try:
            require_order_report(db, order)
            if order.resource_type == material_pack.RESOURCE_TYPE and (
                principal.role not in {UserRole.owner, UserRole.admin}
                or not material_pack.can_pay_order(db, order, now=datetime.now(UTC))
            ):
                raise HTTPException(409, "材料包批次、价格或开售状态需核对")
        except HTTPException as exc:
            can_continue = False
            reason = exc.detail.get("message") if isinstance(exc.detail, dict) else exc.detail
    if payment and (payment.provider not in {"alipay", "wechat"} or payment.status not in {"created", "pending", "expired"}):
        can_continue = False
        reason = "请先核对原支付渠道的交易状态；系统不会创建第二笔付款。"
    return {"order": OrderOut.model_validate(order), "provider": payment.provider if payment else None,
            "can_continue": can_continue, "reason": reason}
