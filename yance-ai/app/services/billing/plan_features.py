"""Time and scope rules for company subscriptions."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import (
    Company,
    Entitlement,
    FeatureFlag,
    Order,
    Subscription,
    TenantFeatureFlag,
)
from app.services.notifications.deadlines import add_notification

E0_FLAG = "annual_company_subscriptions"
RESOURCE_TYPE = "company_subscription"
PLAN_SKUS = {"qualification_tracking": "QUALIFICATION_TRACKING_ANNUAL", "growth": "GROWTH_ANNUAL"}
SHANGHAI = ZoneInfo("Asia/Shanghai")


def annual_period_end(start: datetime) -> datetime:
    local = start.astimezone(SHANGHAI)
    day = 28 if (local.month, local.day) == (2, 29) else local.day
    return local.replace(year=local.year + 1, day=day).astimezone(start.tzinfo)


def pilot_enabled(db: Session, tenant_id) -> bool:
    row = db.execute(
        select(FeatureFlag.enabled_by_default, TenantFeatureFlag.enabled)
        .outerjoin(
            TenantFeatureFlag,
            (TenantFeatureFlag.feature_flag_id == FeatureFlag.id)
            & (TenantFeatureFlag.tenant_id == tenant_id),
        )
        .where(FeatureFlag.key == E0_FLAG, FeatureFlag.status == "active")
    ).one_or_none()
    return row is not None and bool(row[0] if row[1] is None else row[1])


def paid_terms():
    """Existing paid period with the same scoped order and entitlement."""
    return (
        select(Subscription)
        .join(Order, (Order.id == Subscription.order_id) & (Order.tenant_id == Subscription.tenant_id))
        .join(
            Entitlement,
            (Entitlement.order_id == Order.id) & (Entitlement.tenant_id == Order.tenant_id)
            & (Entitlement.resource_id == Subscription.company_id),
        )
        .where(
            Subscription.company_id.is_not(None), Subscription.status == "active",
            Order.status == "paid", Order.resource_type == RESOURCE_TYPE, Order.resource_id == Subscription.company_id,
            Entitlement.resource_type == RESOURCE_TYPE, Entitlement.status == "active",
            Entitlement.starts_at == Subscription.current_period_start,
            Entitlement.expires_at == Subscription.current_period_end,
        )
    )


def active_paid_terms(now: datetime):
    return paid_terms().where(Subscription.current_period_start <= now, Subscription.current_period_end > now)


def tracking_company_scopes(db: Session, now: datetime) -> set[tuple]:
    """Batch authorization per scan; preserve explicit legacy pilot disables."""
    scopes = {(term.tenant_id, term.company_id) for term in db.scalars(active_paid_terms(now))}
    enabled = {tenant for tenant, _ in scopes if pilot_enabled(db, tenant)}
    return {(tenant, company) for tenant, company in scopes if tenant in enabled}


def scan_subscription_renewals(db: Session, *, now: datetime | None = None) -> int:
    moment = now or datetime.now(UTC)
    today = moment.astimezone(SHANGHAI).date()
    created = 0
    query = active_paid_terms(moment).where(Subscription.current_period_end <= moment + timedelta(days=31))
    for term in db.scalars(query).unique().all():
        if not pilot_enabled(db, term.tenant_id):
            continue
        days = (term.current_period_end.astimezone(SHANGHAI).date() - today).days
        if days not in {30, 7, 1}:
            continue
        future = db.scalar(paid_terms().with_only_columns(Subscription.id).where(
            Subscription.tenant_id == term.tenant_id, Subscription.company_id == term.company_id,
            Subscription.current_period_start == term.current_period_end,
        ).limit(1))
        if future is not None:
            continue
        company = db.scalar(select(Company).where(Company.id == term.company_id, Company.tenant_id == term.tenant_id))
        if company is None:
            continue
        created += add_notification(
            db, tenant_id=term.tenant_id, kind="subscription_renewal",
            title=f"「{company.name}」年付服务还有 {days} 天到期",
            body="如需继续使用，请在账务页核对对应企业后手动续费。",
            dedup_key=f"annual-renewal:{term.id}:{days}", entity_type="company", entity_id=str(company.id),
        )
    if created:
        db.commit()
    return created
