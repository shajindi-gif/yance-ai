"""Qualification expiry reminders for tenants with the `qualification_tracking` flag.

Expiry is estimated as certification date + validity years; the message says the
certificate's own dates prevail. Notifications use kind="deadline" so the existing
e-mail outbox can deliver them when the notification worker is enabled.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import Company, CompanyProfile, FeatureFlag, TenantFeatureFlag
from app.services.billing.plan_features import tracking_company_scopes
from app.services.notifications.deadlines import add_notification
from app.services.qualifications.catalog import QUALIFICATIONS
from app.services.qualifications.checkup import _date, add_years

TRACKING_FLAG = "qualification_tracking"
EXPIRY_BANDS = (180, 90, 60, 30, 14, 7)
OVERDUE_GRACE_DAYS = 30


def tracking_policy(db: Session) -> tuple[bool, dict]:
    """(enabled_by_default, {tenant_id: enabled}) for the tracking flag; (False, {}) if absent."""
    flag = db.scalar(select(FeatureFlag).where(FeatureFlag.key == TRACKING_FLAG, FeatureFlag.status == "active"))
    if flag is None:
        return False, {}
    overrides = db.execute(
        select(TenantFeatureFlag.tenant_id, TenantFeatureFlag.enabled).where(TenantFeatureFlag.feature_flag_id == flag.id)
    ).all()
    return bool(flag.enabled_by_default), dict(overrides)


def _band(days_left: int) -> int | None:
    for band in sorted(EXPIRY_BANDS):
        if days_left <= band:
            return band
    return None


def scan_qualification_expiry(db: Session, *, now: datetime | None = None) -> int:
    today = (now or datetime.now(UTC)).date()
    default_on, overrides = tracking_policy(db)
    scopes = tracking_company_scopes(db, now or datetime.now(UTC))
    if not default_on and not any(overrides.values()) and not scopes:
        return 0
    created = 0
    query = select(CompanyProfile, Company).join(Company, (Company.id == CompanyProfile.company_id) & (Company.tenant_id == CompanyProfile.tenant_id))
    if not default_on:
        # Pilot mode: only tenants switched on explicitly are scanned.
        query = query.where(CompanyProfile.tenant_id.in_({t for t, on in overrides.items() if on} | {t for t, _ in scopes}))
    rows = db.execute(query).all()
    for profile, company in rows:
        if not overrides.get(profile.tenant_id, default_on) and (
            overrides.get(profile.tenant_id) is False or (profile.tenant_id, company.id) not in scopes
        ):
            continue
        data = profile.draft_json or {}
        for qualification in QUALIFICATIONS:
            if not qualification.certified_field or not qualification.validity_years:
                continue
            certified = _date(data.get(qualification.certified_field))
            if certified is None:
                continue
            expires: date = add_years(certified, qualification.validity_years)
            days_left = (expires - today).days
            if days_left < -OVERDUE_GRACE_DAYS:
                continue
            if days_left < 0:
                stage, severity = "expired", "critical"
                title = f"「{company.name}」的{qualification.name}资格已于 {expires.isoformat()} 到期"
            else:
                band = _band(days_left)
                if band is None:
                    continue
                stage = f"T-{band}"
                severity = "critical" if band <= 14 else "warning" if band <= 60 else "info"
                title = f"「{company.name}」的{qualification.name}资格将于 {expires.isoformat()} 到期（还有 {days_left} 天）"
            body = (
                f"按画像中的认定日期 {certified.isoformat()} 加 {qualification.validity_years} 年估算，"
                "以证书载明的有效期为准。请提前准备重新认定材料，并关注当年申报通知的时间窗口。"
            )
            if add_notification(
                db,
                tenant_id=profile.tenant_id,
                kind="deadline",
                title=title,
                body=body,
                dedup_key=f"qualification:{company.id}:{qualification.key}:{expires.isoformat()}:{stage}",
                severity=severity,
                entity_type="company",
                entity_id=str(company.id),
            ):
                created += 1
    if created:
        db.commit()
    return created
