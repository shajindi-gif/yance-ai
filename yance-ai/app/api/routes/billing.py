from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.models.models import Company, Invoice, Order, Plan, Subscription, UsageBudget, UserRole
from app.schemas.schemas import OrderOut
from app.services.billing.annual_checkout import annual_offer, create_annual_order
from app.services.billing.catalog import list_plan_catalog
from app.services.billing.plan_features import RESOURCE_TYPE, pilot_enabled
from app.services.billing.usage import usage_snapshot
from app.services.enterprise.audit import record_audit

router = APIRouter(prefix="/billing", tags=["billing"])


class BudgetUpsert(BaseModel):
    scope_type: str = Field(pattern="^(organization|user|workflow)$")
    scope_id: UUID | None = None
    meter_key: str = Field(min_length=2, max_length=80)
    hard_limit: int = Field(ge=0)
    warning_threshold: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_threshold(self):
        if self.warning_threshold is not None and self.warning_threshold > self.hard_limit:
            raise ValueError("warning_threshold cannot exceed hard_limit")
        if self.scope_type != "organization" and self.scope_id is None:
            raise ValueError("user and workflow budgets require scope_id")
        return self


@router.get("/plans")
def get_plans(db: Session = Depends(get_db)) -> dict:
    return {"items": list_plan_catalog(db), "pricing_source": "database_price_versions"}


class AnnualOrderCreate(BaseModel):
    company_id: UUID
    request_id: UUID
    plan_code: str = "qualification_tracking"


@router.post("/annual/orders", response_model=OrderOut, status_code=201)
def post_annual_order(
    payload: AnnualOrderCreate,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
    db: Session = Depends(get_db),
) -> Order:
    return create_annual_order(
        db, tenant_id=principal.tenant_id, user_id=principal.user.id,
        company_id=payload.company_id, plan_code=payload.plan_code, request_id=payload.request_id,
    )


@router.get("/annual")
def get_annual_billing(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db),
) -> dict:
    tenant_id = principal.tenant_id
    if not pilot_enabled(db, tenant_id):
        raise HTTPException(404, "企业年付试点尚未开放")
    companies = db.scalars(select(Company).where(Company.tenant_id == tenant_id).order_by(Company.name)).all()
    terms = db.execute(
        select(Subscription, Plan.name)
        .join(Plan, Plan.id == Subscription.plan_id)
        .join(Company, (Company.id == Subscription.company_id) & (Company.tenant_id == Subscription.tenant_id))
        .where(Subscription.tenant_id == tenant_id)
        .order_by(Subscription.current_period_end.desc())
    ).all()
    now = datetime.now(UTC)
    offer = annual_offer(db, "qualification_tracking") if principal.role in {UserRole.owner, UserRole.admin} else None
    open_orders = db.scalars(select(Order).where(
        Order.tenant_id == tenant_id, Order.resource_type == RESOURCE_TYPE,
        Order.status.in_(("created", "pending")),
    ).order_by(Order.created_at.desc()).limit(50)).all()
    return {
        "companies": [{"id": row.id, "name": row.name} for row in companies],
        "open_orders": [OrderOut.model_validate(row) for row in open_orders],
        "offer": {
            "plan_code": "qualification_tracking", "amount": offer[1].unit_amount, "currency": offer[1].currency,
        } if offer else None,
        "terms": [{
            "company_id": term.company_id, "order_id": term.order_id, "plan_name": name,
            "starts_at": term.current_period_start, "expires_at": term.current_period_end,
            "status": (
                "refunded" if term.status == "canceled" else
                "expired" if term.current_period_end <= now else
                "scheduled" if term.current_period_start > now else "active"
            ),
        } for term, name in terms],
    }


@router.get("/overview")
def get_billing_overview(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> dict:
    snapshot = usage_snapshot(db, principal.tenant_id)
    subscription = snapshot["subscription"]
    plan = snapshot["plan"]
    budgets = db.scalars(
        select(UsageBudget)
        .where(UsageBudget.tenant_id == principal.tenant_id, UsageBudget.active.is_(True))
        .order_by(UsageBudget.created_at.desc())
    ).all()
    orders = db.scalars(
        select(Order)
        .where(Order.tenant_id == principal.tenant_id)
        .order_by(Order.created_at.desc())
        .limit(20)
    ).all()
    invoices = db.scalars(
        select(Invoice)
        .where(Invoice.tenant_id == principal.tenant_id)
        .order_by(Invoice.created_at.desc())
        .limit(20)
    ).all()
    db.commit()
    return {
        "subscription": {
            "id": str(subscription.id),
            "status": subscription.status,
            "provider": subscription.provider,
            "current_period_start": subscription.current_period_start,
            "current_period_end": subscription.current_period_end,
            "cancel_at_period_end": subscription.cancel_at_period_end,
            "grace_ends_at": subscription.grace_ends_at,
        },
        "plan": {
            "code": plan.code,
            "name": plan.name,
            "sales_motion": plan.sales_motion,
            "limits": plan.limits_json,
            "features": plan.features_json,
        },
        "usage": snapshot["usage"],
        "metering_policy": {"revision": 1, "manual_artifact_revisions_consume_generation": False},
        "budgets": [
            {
                "id": str(item.id),
                "scope_type": item.scope_type,
                "scope_id": str(item.scope_id) if item.scope_id else None,
                "meter_key": item.meter_key,
                "hard_limit": item.hard_limit,
                "warning_threshold": item.warning_threshold,
            }
            for item in budgets
        ],
        "orders": [
            {
                "id": str(item.id),
                "order_no": item.order_no,
                "product_code": item.product_code,
                "amount": float(item.amount),
                "currency": item.currency,
                "status": item.status,
                "created_at": item.created_at,
            }
            for item in orders
        ],
        "tax_invoices": [
            {
                "id": str(item.id),
                "order_id": str(item.order_id),
                "invoice_no": item.invoice_no,
                "total_amount": float(item.total_amount),
                "status": item.status,
                "created_at": item.created_at,
            }
            for item in invoices
        ],
        "annual_pilot_enabled": pilot_enabled(db, principal.tenant_id),
        "paid_plan_checkout_available": False,
        "paid_plan_checkout_message": "No paid subscription PriceVersion is configured.",
    }


@router.post("/budgets", status_code=201)
def upsert_budget(
    payload: BudgetUpsert,
    principal: Principal = Depends(require_roles(UserRole.owner, UserRole.admin)),
    db: Session = Depends(get_db),
) -> dict:
    scope_id = principal.tenant_id if payload.scope_type == "organization" else payload.scope_id
    budget = db.scalar(
        select(UsageBudget).where(
            UsageBudget.tenant_id == principal.tenant_id,
            UsageBudget.scope_type == payload.scope_type,
            UsageBudget.scope_id == scope_id,
            UsageBudget.meter_key == payload.meter_key,
        )
    )
    if not budget:
        budget = UsageBudget(
            tenant_id=principal.tenant_id,
            scope_type=payload.scope_type,
            scope_id=scope_id,
            meter_key=payload.meter_key,
            hard_limit=payload.hard_limit,
            warning_threshold=payload.warning_threshold,
        )
        db.add(budget)
        db.flush()
    else:
        budget.hard_limit = payload.hard_limit
        budget.warning_threshold = payload.warning_threshold
        budget.active = True
    record_audit(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        action="billing.budget.upserted",
        resource_type="usage_budget",
        resource_id=str(budget.id),
        details={"scope_type": payload.scope_type, "meter_key": payload.meter_key},
    )
    db.commit()
    return {"id": str(budget.id), "scope_type": budget.scope_type, "scope_id": str(budget.scope_id), "meter_key": budget.meter_key, "hard_limit": budget.hard_limit, "warning_threshold": budget.warning_threshold}
