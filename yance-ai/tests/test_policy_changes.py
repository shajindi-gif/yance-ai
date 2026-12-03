"""Phase B: alerts when a policy behind a company's opportunity gets a newer version."""

import hashlib
import os
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import SessionLocal
from app.main import app
from app.models.models import (
    Company,
    FeatureFlag,
    Notification,
    Opportunity,
    Policy,
    PolicyVersion,
    Tenant,
    TenantFeatureFlag,
)
from app.services.policy_watch.changes import diff_versions, scan_policy_changes

pytestmark = pytest.mark.skipif(os.getenv("APP_ENV") != "test", reason="isolated PostgreSQL required")

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
V1 = "第一条 支持对象为本市注册企业。第二条 每家补助不超过50万元。第三条 申报截止时间为2026年12月31日。"
V2 = "第一条 支持对象为本市注册企业。第二条 每家补助不超过30万元。第三条 申报截止时间为2026年12月20日。第四条 须提交审计报告。"


def _version(policy, number, text, *, deadline=None, sha=None, status="published"):
    return PolicyVersion(
        policy_id=policy.id, tenant_id=policy.tenant_id, version=number, title=policy.title, content=text,
        status=status, application_deadline=deadline,
        content_sha256=sha or hashlib.sha256(text.encode()).hexdigest(),
    )


def _setup(*, tracking=True, opportunity_status="identified"):
    with SessionLocal() as db:
        tenant = Tenant(name="合成变更租户", slug=f"pc-{uuid.uuid4().hex[:12]}")
        db.add(tenant)
        db.flush()
        company = Company(tenant_id=tenant.id, name=f"合成变更企业{uuid.uuid4().hex[:6]}", metadata_json={})
        policy = Policy(title=f"合成专项资金申报指南{uuid.uuid4().hex[:6]}", status="published", content=V1)
        db.add_all([company, policy])
        db.flush()
        v1 = _version(policy, 1, V1, deadline=datetime(2026, 12, 31, tzinfo=UTC))
        db.add(v1)
        db.flush()
        opportunity = Opportunity(tenant_id=tenant.id, company_id=company.id, policy_id=policy.id,
                                  policy_version_id=v1.id, title=policy.title, status=opportunity_status)
        db.add(opportunity)
        if tracking:
            flag = db.scalar(select(FeatureFlag).where(FeatureFlag.key == "qualification_tracking"))
            db.add(TenantFeatureFlag(tenant_id=tenant.id, feature_flag_id=flag.id, enabled=True))
        db.commit()
        return tenant.id, policy.id, opportunity.id


def _publish(policy_id, number, text, **kwargs):
    with SessionLocal() as db:
        policy = db.get(Policy, policy_id)
        db.add(_version(policy, number, text, **kwargs))
        db.commit()


def _notifications(tenant_id):
    with SessionLocal() as db:
        return db.scalars(select(Notification).where(Notification.tenant_id == tenant_id)).all()


def _scan():
    with SessionLocal() as db:
        return scan_policy_changes(db, now=NOW)


def test_diff_lists_changed_sentences_and_fields_only():
    old = PolicyVersion(content=V1, application_deadline=datetime(2026, 12, 31, tzinfo=UTC))
    new = PolicyVersion(content=V2, application_deadline=datetime(2026, 12, 20, tzinfo=UTC))
    diff = diff_versions(old, new)
    assert diff["removed"] == ["第二条 每家补助不超过50万元。", "第三条 申报截止时间为2026年12月31日。"]
    assert diff["added"] == ["第二条 每家补助不超过30万元。", "第三条 申报截止时间为2026年12月20日。", "第四条 须提交审计报告。"]
    assert diff["fields"] == [{"field": "application_deadline", "label": "申报截止", "old": "2026-12-31", "new": "2026-12-20"}]
    assert diff["truncated"] is False
    assert diff_versions(old, PolicyVersion(content=V1, application_deadline=old.application_deadline)) == {
        "added": [], "removed": [], "fields": [], "truncated": False,
    }


def test_no_alert_without_tracking_or_for_dismissed_opportunities():
    off, off_policy, _ = _setup(tracking=False)
    dismissed, dismissed_policy, _ = _setup(opportunity_status="dismissed")
    _publish(off_policy, 2, V2)
    _publish(dismissed_policy, 2, V2)
    _scan()
    assert _notifications(off) == []
    assert _notifications(dismissed) == []


def test_new_version_alerts_once_per_version():
    tenant_id, policy_id, opportunity_id = _setup()
    _scan()
    assert _notifications(tenant_id) == []  # nothing newer than the tracked version yet
    _publish(policy_id, 2, V2, deadline=datetime(2026, 12, 20, tzinfo=UTC))
    _scan()
    _scan()
    rows = _notifications(tenant_id)
    assert len(rows) == 1
    row = rows[0]
    assert row.kind == "deadline" and row.severity == "warning"  # deadline moved: e-mail eligible
    assert row.entity_type == "opportunity" and row.entity_id == str(opportunity_id)
    assert "第 2 版" in row.title
    assert "申报截止：2026-12-31 → 2026-12-20" in row.body
    _publish(policy_id, 3, V2 + "第五条 本指南自发布之日起施行。", deadline=datetime(2026, 12, 20, tzinfo=UTC))
    _scan()
    rows = _notifications(tenant_id)
    assert len(rows) == 2
    latest = next(r for r in rows if "第 3 版" in r.title)
    # Always compared with the version the opportunity was matched on, so earlier changes stay visible.
    assert "与匹配时的第 1 版相比" in latest.body and "申报截止" in latest.body


def test_text_only_change_is_in_app_only():
    tenant_id, policy_id, _ = _setup()
    _publish(policy_id, 2, V1 + "第四条 本指南自发布之日起施行。", deadline=datetime(2026, 12, 31, tzinfo=UTC))
    _scan()
    rows = _notifications(tenant_id)
    assert len(rows) == 1 and rows[0].severity == "info"
    assert "新增 1 句、删除 0 句" in rows[0].body


def test_unverified_or_unpublished_versions_are_ignored():
    tenant_id, policy_id, _ = _setup()
    _publish(policy_id, 2, V2, sha=hashlib.sha256(b"other").hexdigest())
    _publish(policy_id, 3, V2 + "草稿。", status="draft")
    _scan()
    assert _notifications(tenant_id) == []


def _register(client):
    response = client.post("/api/v1/auth/register", json={
        "company_name": "合成变更接口企业", "owner_email": f"pc-{uuid.uuid4().hex}@example.com",
        "owner_name": "合成用户", "owner_password": "synthetic-password-123456", "agreed_terms_version": "test-terms",
    })
    assert response.status_code == 201, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    return headers, client.get("/api/v1/companies", headers=headers).json()[0]


def test_change_endpoint_shows_diff_to_owner_only():
    client = TestClient(app)
    headers, company = _register(client)
    other_headers, _ = _register(client)
    with SessionLocal() as db:
        policy = Policy(title=f"合成接口指南{uuid.uuid4().hex[:6]}", status="published", content=V1)
        db.add(policy)
        db.flush()
        v1 = _version(policy, 1, V1)
        db.add(v1)
        db.flush()
        opportunity = Opportunity(tenant_id=uuid.UUID(company["tenant_id"]), company_id=uuid.UUID(company["id"]),
                                  policy_id=policy.id, policy_version_id=v1.id, title=policy.title)
        db.add(opportunity)
        db.commit()
        policy_id, opportunity_id = policy.id, opportunity.id
    url = f"/api/v1/opportunities/{opportunity_id}/policy-changes"
    unchanged = client.get(url, headers=headers).json()
    assert unchanged["changed"] is False and unchanged["tracked_version"] == 1
    _publish(policy_id, 2, V2)
    changed = client.get(url, headers=headers).json()
    assert changed["changed"] is True
    assert changed["tracked_version"] == 1 and changed["latest_version"] == 2
    assert "第四条 须提交审计报告。" in changed["diff"]["added"]
    assert client.get(url, headers=other_headers).status_code == 404
