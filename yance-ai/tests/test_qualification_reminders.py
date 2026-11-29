"""Phase B: qualification expiry reminders for tenants with tracking enabled."""

import os
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.db import SessionLocal
from app.models.models import (
    Company,
    CompanyProfile,
    FeatureFlag,
    Notification,
    Tenant,
    TenantFeatureFlag,
)
from app.services.qualifications.reminders import scan_qualification_expiry

pytestmark = pytest.mark.skipif(os.getenv("APP_ENV") != "test", reason="isolated PostgreSQL required")

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _company(certified: date | None, *, tracking: bool):
    with SessionLocal() as db:
        tenant = Tenant(name="合成提醒租户", slug=f"qr-{uuid.uuid4().hex[:12]}")
        db.add(tenant)
        db.flush()
        company = Company(tenant_id=tenant.id, name=f"合成提醒企业{uuid.uuid4().hex[:6]}", metadata_json={})
        db.add(company)
        db.flush()
        data = {"high_tech_status": "已认定"}
        if certified:
            data["high_tech_certified_at"] = certified.isoformat()
        db.add(CompanyProfile(tenant_id=tenant.id, company_id=company.id, status="draft", draft_json=data, completeness_score=10))
        if tracking:
            flag = db.scalar(select(FeatureFlag).where(FeatureFlag.key == "qualification_tracking"))
            db.add(TenantFeatureFlag(tenant_id=tenant.id, feature_flag_id=flag.id, enabled=True))
        db.commit()
        return tenant.id, company.id


def _notifications(tenant_id):
    with SessionLocal() as db:
        return db.scalars(select(Notification).where(Notification.tenant_id == tenant_id)).all()


def _certified_for_expiry_in(days: int) -> date:
    expiry = NOW.date() + timedelta(days=days)
    return expiry.replace(year=expiry.year - 3)


def test_no_reminders_without_tracking():
    tenant_id, _ = _company(_certified_for_expiry_in(20), tracking=False)
    with SessionLocal() as db:
        scan_qualification_expiry(db, now=NOW)
    assert _notifications(tenant_id) == []


def test_band_reminder_is_created_once_and_uses_the_deadline_channel():
    tenant_id, company_id = _company(_certified_for_expiry_in(20), tracking=True)
    with SessionLocal() as db:
        scan_qualification_expiry(db, now=NOW)
        scan_qualification_expiry(db, now=NOW)
    rows = _notifications(tenant_id)
    assert len(rows) == 1
    row = rows[0]
    assert row.kind == "deadline"
    assert row.entity_id == str(company_id)
    assert row.dedup_key.endswith(":T-30")
    assert "还有 20 天" in row.title
    assert "以证书载明的有效期为准" in row.body


def test_expired_reminder_and_grace_window():
    recent, _ = _company(_certified_for_expiry_in(-10), tracking=True)
    stale, _ = _company(_certified_for_expiry_in(-40), tracking=True)
    with SessionLocal() as db:
        scan_qualification_expiry(db, now=NOW)
    recent_rows = _notifications(recent)
    assert len(recent_rows) == 1 and recent_rows[0].dedup_key.endswith(":expired")
    assert _notifications(stale) == []


def test_far_from_expiry_is_quiet_and_renewal_restarts_the_cycle():
    tenant_id, company_id = _company(_certified_for_expiry_in(400), tracking=True)
    with SessionLocal() as db:
        scan_qualification_expiry(db, now=NOW)
    assert _notifications(tenant_id) == []
    with SessionLocal() as db:
        profile = db.scalar(select(CompanyProfile).where(CompanyProfile.company_id == company_id))
        profile.draft_json = {**profile.draft_json, "high_tech_certified_at": _certified_for_expiry_in(5).isoformat()}
        db.commit()
        scan_qualification_expiry(db, now=NOW)
    rows = _notifications(tenant_id)
    assert len(rows) == 1 and rows[0].dedup_key.endswith(":T-7")
