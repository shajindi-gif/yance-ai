"""Measured E0 KPIs, with unknown cohorts reported explicitly."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.models import (
    AnalyticsEvent,
    Company,
    CompanyProfile,
    DocumentFactCandidate,
    Order,
    Subscription,
    Tenant,
)
from app.services.admin.metrics import _confirmed_order_payment
from app.services.billing.plan_features import active_paid_terms, pilot_enabled


def subscription_metrics(db: Session, *, now: datetime | None = None) -> dict:
    moment = now or datetime.now(UTC)
    since = moment - timedelta(days=30)
    terms = db.execute(
        active_paid_terms(moment).add_columns(Order.amount, Order.currency)
        .join(Tenant, Tenant.id == Subscription.tenant_id)
        .join(Company, (Company.id == Subscription.company_id) & (Company.tenant_id == Subscription.tenant_id))
        .where(Tenant.is_demo.is_(False), _confirmed_order_payment())
    ).unique().all()
    enabled = {tenant_id for tenant_id in {term.tenant_id for term, _, _ in terms} if pilot_enabled(db, tenant_id)}
    scoped_terms = {(term.tenant_id, term.company_id): (amount, currency) for term, amount, currency in terms}
    managed_scopes = {scope for scope in scoped_terms if scope[0] in enabled}
    published = set(db.execute(
        select(CompanyProfile.tenant_id, CompanyProfile.company_id)
        .join(Tenant, Tenant.id == CompanyProfile.tenant_id)
        .where(Tenant.is_demo.is_(False), CompanyProfile.published_version.is_not(None), CompanyProfile.published_at <= moment)
    ).all())
    confirmations = db.execute(
        select(DocumentFactCandidate.tenant_id, DocumentFactCandidate.company_id, func.count())
        .join(Tenant, Tenant.id == DocumentFactCandidate.tenant_id)
        .join(Company, (Company.id == DocumentFactCandidate.company_id) & (Company.tenant_id == DocumentFactCandidate.tenant_id))
        .where(Tenant.is_demo.is_(False), DocumentFactCandidate.status == "accepted",
               DocumentFactCandidate.reviewed_by.is_not(None), DocumentFactCandidate.reviewed_at.between(since, moment))
        .group_by(DocumentFactCandidate.tenant_id, DocumentFactCandidate.company_id)
    ).all()
    confirmed_companies = {(tenant_id, company_id) for tenant_id, company_id, _ in confirmations}
    revenue: dict[str, Decimal] = defaultdict(Decimal)
    companies: dict[str, int] = defaultdict(int)
    for amount, currency in scoped_terms.values():
        revenue[currency] += amount
        companies[currency] += 1
    checkups = db.scalar(
        select(func.count(AnalyticsEvent.id)).join(Tenant, Tenant.id == AnalyticsEvent.tenant_id)
        .where(AnalyticsEvent.name == "qualification_checkup_viewed", AnalyticsEvent.source == "server",
               Tenant.is_demo.is_(False), AnalyticsEvent.occurred_at.between(since, moment))
    ) or 0
    return {
        "as_of": moment, "action_window_days": 30,
        "active_paid_companies": len(scoped_terms),
        "managed_companies_confirmed_facts_only": len(managed_scopes & published & confirmed_companies),
        "published_profiles": len(published),
        "confirmed_facts_30d": sum(count for _, _, count in confirmations),
        "qualification_checkup_views_30d": checkups,
        "arr_by_currency": {currency: str(value.quantize(Decimal("0.01"))) for currency, value in revenue.items()},
        "arpa_by_currency": {
            currency: str((value / companies[currency]).quantize(Decimal("0.01")))
            for currency, value in revenue.items()
        },
        "unavailable": {
            "trial_companies": "E0 暂未开放试用订单",
            "managed_companies_full": "现有动作口径只纳入客户确认文档事实",
            "renewal_rate": "续费队列需积累首个到期周期",
            "net_revenue_retention": "无可对照的年度续费队列",
            "activation_conversion": "缺少匿名体检与注册的统一归因",
            "award_outcomes": "获批和到账事实等待后续模块",
            "channels": "机构和园区订阅未上线",
            "review_coverage": "尚无统一业务复核来源",
            "unsupported_conclusion_rate": "需接入发布评测与复核数据",
            "model_cost_per_company": "E0 不新增模型调用，现有模型费用无完整企业级归属",
        },
    }
