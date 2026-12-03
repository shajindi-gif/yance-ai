"""Authorization predicates and a deliberately small delegated data projection."""

from sqlalchemy import and_, func, select
from sqlalchemy.orm import aliased

from app.models.agency import AgencyDelegation
from app.models.models import (
    Application,
    ApplicationRequirement,
    Company,
    FeatureFlag,
    Tenant,
    TenantFeatureFlag,
)
from app.services.enterprise.audit import record_audit
from app.services.funding.pipeline import published_profile

CLIENT_FLAG = "agency_delegation"
RECEIVER_FLAG = "agency_receiver"
SCOPE = "readiness_project_summary"
PAGE_SIZE = 50
GRANT_MANAGERS = {"owner", "admin"}
AGENCY_READERS = {"owner", "admin", "member"}


def flag_enabled(tenant_id, key):
    """Scope filter equivalent to effective_flags, including explicit disabling overrides."""
    flag, override = aliased(FeatureFlag), aliased(TenantFeatureFlag)
    return select(flag.id).outerjoin(
        override, and_(override.feature_flag_id == flag.id, override.tenant_id == tenant_id),
    ).where(flag.key == key, flag.status == "active", func.coalesce(override.enabled, flag.enabled_by_default)).exists()



def has_flag(db, tenant_id, key):
    return bool(db.scalar(select(Tenant.id).where(
        Tenant.id == tenant_id, Tenant.is_active.is_(True), Tenant.is_demo.is_(False), flag_enabled(Tenant.id, key),
    )))


def access_options(db, principal):
    manager = principal.auth_kind == "jwt" and principal.role in GRANT_MANAGERS
    reader = principal.auth_kind == "jwt" and principal.role in AGENCY_READERS
    can_grant = manager and has_flag(db, principal.tenant_id, CLIENT_FLAG)
    can_receive = reader and has_flag(db, principal.tenant_id, RECEIVER_FLAG)
    can_manage = can_grant or manager and bool(db.scalar(select(
        select(AgencyDelegation.id).where(AgencyDelegation.tenant_id == principal.tenant_id).exists()
    )))
    return {"can_grant": can_grant, "can_receive": can_receive, "can_manage": can_manage,
            "recipient_id": principal.tenant_id if can_receive and manager else None}

def incoming_rows(agency_id, now):
    return select(AgencyDelegation, Company, Tenant).join(
        Company, and_(Company.id == AgencyDelegation.company_id, Company.tenant_id == AgencyDelegation.tenant_id),
    ).join(Tenant, Tenant.id == AgencyDelegation.tenant_id).where(
        AgencyDelegation.agency_tenant_id == agency_id, AgencyDelegation.revoked_at.is_(None),
        AgencyDelegation.expires_at > now, Tenant.is_active.is_(True), Tenant.is_demo.is_(False),
        flag_enabled(Tenant.id, CLIENT_FLAG),
    )


def audit_both(db, row, principal, action):
    for tenant in sorted((row.tenant_id, row.agency_tenant_id)):
        record_audit(
            db, tenant_id=tenant, actor_user_id=principal.user.id if tenant == principal.tenant_id else None,
            action=f"agency_delegation.{action}", resource_type="agency_delegation", resource_id=str(row.id),
            details={"company_id": str(row.company_id), "client_tenant_id": str(row.tenant_id),
                     "agency_tenant_id": str(row.agency_tenant_id), "scope": SCOPE},
        )


def readiness_summary(db, company):
    profile = published_profile(db, company)
    scope = (Application.company_id == company.id, Application.tenant_id == company.tenant_id)
    statuses = {status: count for status, count in db.execute(
        select(Application.status, func.count()).where(*scope).group_by(Application.status)
    )}
    pending = db.scalar(select(func.count(ApplicationRequirement.id)).join(
        Application, Application.id == ApplicationRequirement.application_id,
    ).where(*scope, ApplicationRequirement.tenant_id == company.tenant_id,
            ApplicationRequirement.status.in_(("missing", "collecting"))))
    return {
        "profile_published": profile is not None,
        "profile_completeness": profile.completeness_score if profile else None,
        "project_total": sum(statuses.values()),
        "project_in_review": statuses.get("review", 0),
        "project_submitted": statuses.get("submitted", 0),
        "pending_requirements": pending or 0,
    }
