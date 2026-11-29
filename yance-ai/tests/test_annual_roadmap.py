"""Phase B: one-year calendar built only from dates already on record."""

import os
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import SessionLocal
from app.main import app
from app.models.models import (
    Application,
    Company,
    FeatureFlag,
    Opportunity,
    Policy,
    TenantFeatureFlag,
)

pytestmark = pytest.mark.skipif(os.getenv("APP_ENV") != "test", reason="isolated PostgreSQL required")


def _register(client):
    response = client.post("/api/v1/auth/register", json={
        "company_name": "合成日历企业", "owner_email": f"rm-{uuid.uuid4().hex}@example.com",
        "owner_name": "合成用户", "owner_password": "synthetic-password-123456", "agreed_terms_version": "test-terms",
    })
    assert response.status_code == 201, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    return headers, client.get("/api/v1/companies", headers=headers).json()[0]


def _enable(tenant_id):
    with SessionLocal() as db:
        flag = db.scalar(select(FeatureFlag).where(FeatureFlag.key == "qualification_checkup"))
        db.add(TenantFeatureFlag(tenant_id=uuid.UUID(tenant_id), feature_flag_id=flag.id, enabled=True))
        db.commit()


def _at(days):
    return datetime.now(UTC).replace(hour=8, minute=0, second=0, microsecond=0) + timedelta(days=days)


def test_flag_off_hides_the_roadmap():
    client = TestClient(app)
    headers, company = _register(client)
    assert client.get(f"/api/v1/companies/{company['id']}/annual-roadmap", headers=headers).status_code == 404


def test_roadmap_lists_only_recorded_dates_for_this_company():
    client = TestClient(app)
    headers, company = _register(client)
    other_headers, _ = _register(client)
    _enable(company["tenant_id"])
    tenant_id, company_id = uuid.UUID(company["tenant_id"]), uuid.UUID(company["id"])
    expiry = date.today() + timedelta(days=250)  # renewal prep lands on day 70
    certified = expiry.replace(year=expiry.year - 3)
    response = client.put(f"/api/v1/companies/{company['id']}/profile", headers=headers,
                          json={"high_tech_status": "已认定", "high_tech_certified_at": certified.isoformat()})
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        sibling = Company(tenant_id=tenant_id, name="同租户另一家企业", metadata_json={})
        open_policy = Policy(title="合成日历专项指南", status="published", content="正文。", deadline=_at(40))
        closed_policy = Policy(title="合成已截止指南", status="published", content="正文。", deadline=_at(-5))
        far_policy = Policy(title="合成明年后指南", status="published", content="正文。", deadline=_at(500))
        db.add_all([sibling, open_policy, closed_policy, far_policy])
        db.flush()
        db.add_all([
            # Two scans matched the same policy: it must appear once.
            Opportunity(tenant_id=tenant_id, company_id=company_id, policy_id=open_policy.id, title=open_policy.title),
            Opportunity(tenant_id=tenant_id, company_id=company_id, policy_id=open_policy.id, title=open_policy.title),
            Opportunity(tenant_id=tenant_id, company_id=company_id, policy_id=closed_policy.id, title=closed_policy.title),
            Opportunity(tenant_id=tenant_id, company_id=company_id, policy_id=far_policy.id, title=far_policy.title),
            Opportunity(tenant_id=tenant_id, company_id=sibling.id, policy_id=open_policy.id, title="别家的机会"),
            Application(tenant_id=tenant_id, company_id=company_id, title="合成申报A", status="draft", due_at=_at(20)),
            Application(tenant_id=tenant_id, company_id=company_id, title="已提交申报", status="submitted", due_at=_at(25)),
            Application(tenant_id=tenant_id, company_id=sibling.id, title="别家的申报", status="draft", due_at=_at(30)),
        ])
        db.commit()

    result = client.get(f"/api/v1/companies/{company['id']}/annual-roadmap", headers=headers)
    assert result.status_code == 200, result.text
    items = result.json()["items"]
    summary = [(item["kind"], item["source"], item["title"]) for item in items]
    assert summary == [
        ("application_due", "internal", "申报「合成申报A」截止"),
        ("policy_deadline", "official", "「合成日历专项指南」申报截止"),
        ("renewal_prep", "suggested", "建议开始准备高新技术企业重新认定"),
        ("qualification_expiry", "estimated", "高新技术企业资格预计到期"),
    ]
    dates = [item["date"] for item in items]
    assert dates == sorted(dates)
    assert dates[-1] == expiry.isoformat()
    assert dates[-2] == (expiry - timedelta(days=180)).isoformat()
    assert "以证书" in items[-1]["detail"]
    assert client.get(f"/api/v1/companies/{company['id']}/annual-roadmap", headers=other_headers).status_code == 404
