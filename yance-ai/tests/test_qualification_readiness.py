import hashlib
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_qualification_checkup import _by_key, _enable, _register

from app.core.db import SessionLocal
from app.main import app
from app.models.models import Company, Membership, Policy, PolicyVersion, Tenant, UserRole
from app.services.qualifications import catalog, checkup
from app.services.qualifications.roadmap import build_roadmap


@pytest.mark.parametrize(
    ("key", "criterion_key", "fact", "met_value", "gap_value"),
    [
        ("innovative_sme", "qualified_equity", "qualified_equity_financing_3y", 5_000_000, 4_999_999),
        ("little_giant", "niche_years", "niche_market_since", "2022-12-31", "2023-01-01"),
    ],
)
def test_readiness_checks_only_the_sourced_subcondition(key, criterion_key, fact, met_value, gap_value):
    qualification = next(entry for entry in catalog.EXTENDED_QUALIFICATIONS if entry.key == key)
    criterion = next(entry for entry in qualification.criteria if entry.key == criterion_key)
    today = date(2026, 12, 2)
    assert checkup._judge(criterion, {fact: met_value}, criterion.anchor, today)[0] == "met"
    assert checkup._judge(criterion, {fact: gap_value}, criterion.anchor, today)[0] == "gap"
    assert checkup._judge(criterion, {}, criterion.anchor, today)[0] == "missing_info"
    assert checkup._judge(criterion, {fact: met_value}, None, today)[0] == "source_unverified"


def test_catalog_rejects_duplicate_keys(tmp_path):
    (tmp_path / "broken.yaml").write_text("qualifications: []\nqualifications: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="broken.yaml"):
        catalog.load_catalog(tmp_path)


def _add_source(db, *, title, source, content, **values):
    policy = Policy(
        title=title, status="published", source_url=source.urls[0],
        issuing_authority=source.issuer, level="national", **values,
    )
    db.add(policy)
    db.flush()
    db.add(PolicyVersion(
        policy_id=policy.id, tenant_id=policy.tenant_id, version=1, title=title, content=content,
        content_sha256=hashlib.sha256(content.encode()).hexdigest(), status="published",
    ))
    db.flush()
    return policy


def test_current_source_ignores_private_and_wrong_region_and_rejects_conflicts():
    qualification = next(q for q in catalog.EXTENDED_QUALIFICATIONS if q.key == "little_giant")
    title, source = qualification.policy_titles[0], qualification.source
    today = date(2026, 12, 2)
    with SessionLocal() as db:
        tenant = Tenant(name="合成原文隔离工作区", slug=uuid.uuid4().hex)
        db.add(tenant)
        db.flush()
        _add_source(db, title=title, source=source, content="合成私有", tenant_id=tenant.id)
        _add_source(db, title=title, source=source, content="合成省级", province="上海市")
        assert checkup.official_policy(db, title=title, source=source, today=today)[2] == "policy_not_found"
        current = _add_source(db, title=title, source=source, content="合成全国甲")
        with db.begin_nested() as context:
            _add_source(db, title=title, source=source, content="合成全国乙")
            assert checkup.official_policy(db, title=title, source=source, today=today)[2] == "source_conflict"
            context.rollback()
        db.add(PolicyVersion(
            policy_id=current.id, version=2, title=title, content="合成撤回",
            content_sha256=hashlib.sha256("合成撤回".encode()).hexdigest(), status="withdrawn",
        ))
        db.flush()
        assert checkup.official_policy(db, title=title, source=source, today=today)[2] == "policy_inactive"
        db.rollback()


def test_expanded_route_creates_one_evidence_task_and_keeps_tenants_isolated():
    qualification = next(q for q in catalog.EXTENDED_QUALIFICATIONS if q.key == "innovative_sme")
    source_text = "。".join((
        "合成验证，以下仅为测试锚点", qualification.anchor, *(c.anchor for c in qualification.criteria),
    ))
    with SessionLocal() as db:
        row = _add_source(db, title=qualification.policy_titles[0], source=qualification.source, content=source_text)
        source_id = row.id
        db.commit()
    try:
        with TestClient(app) as client:
            headers, company = _register(client)
            foreign, other_company = _register(client)
            for item in (company, other_company):
                _enable(item["tenant_id"])
            url = f"/api/v1/companies/{company['id']}"
            payload = {"qualification_key": qualification.key, "criterion_key": "qualified_equity"}
            assert client.post(url + "/qualification-evidence-tasks", headers=headers, json=payload).status_code == 404
            for item in (company, other_company):
                _enable(item["tenant_id"], catalog.EXTENDED_FLAG)
            check = client.get(url + "/qualification-checkup", headers=headers).json()
            innovative = _by_key(check, qualification.key)
            assert innovative["readiness"]["missing_info"] == 1
            assert innovative["review_status"] == "draft"
            assert client.post(url + "/qualification-evidence-tasks", headers=foreign, json=payload).status_code == 404
            with SessionLocal() as db:
                membership = db.scalar(select(Membership).where(Membership.tenant_id == uuid.UUID(company["tenant_id"])))
                membership.role = UserRole.viewer
                db.commit()
            assert client.post(url + "/qualification-evidence-tasks", headers=headers, json=payload).status_code == 403
            with SessionLocal() as db:
                membership = db.scalar(select(Membership).where(Membership.tenant_id == uuid.UUID(company["tenant_id"])))
                membership.role = UserRole.owner
                db.commit()
            opened = client.post(url + "/qualification-evidence-tasks", headers=headers, json=payload)
            assert opened.status_code == 200, opened.text
            duplicate = client.post(url + "/qualification-evidence-tasks", headers=headers, json=payload)
            assert duplicate.json() == opened.json()
            task_url = f"/api/v1/tasks/{opened.json()['task_id']}"
            assert client.get(task_url, headers=foreign).status_code == 404
            assert client.get(task_url, headers=headers).json()["qualification_evidence"]["due_on"] is None
            assert client.post(task_url + "/complete-qualification-evidence", headers=foreign).status_code == 404
            assert client.post(task_url + "/complete-qualification-evidence", headers=headers).json()["status"] == "evidence_completed"
            assert client.post(task_url + "/complete-qualification-evidence", headers=headers).json()["status"] == "evidence_completed"
    finally:
        with SessionLocal() as db:
            db.delete(db.get(Policy, source_id))
            db.commit()


def test_obligations_distinguish_current_holder_and_verified_date():
    today = date(2026, 12, 2)
    rule = next(item for item in catalog.OBLIGATIONS if item.key == "high_tech_report")
    with SessionLocal() as db:
        tenant = Tenant(name="合成义务租户", slug=uuid.uuid4().hex)
        db.add(tenant)
        db.flush()
        company = Company(tenant_id=tenant.id, name="合成企业")
        db.add(company)
        db.flush()
        profile = {"high_tech_status": "已认定", "high_tech_certified_at": "2025-05-31", "tech_sme_status": "已入库"}
        without_source = build_roadmap(db, company=company, profile=profile, today=today, expanded=True)
        assert not any(item["source"] == "obligation" for item in without_source["items"])
        _add_source(db, title=rule.source_policy_title, source=rule.source, content=f"合成报表依据：{rule.anchor}。")
        roadmap = build_roadmap(db, company=company, profile=profile, today=today, expanded=True)
        obligations = [item for item in roadmap["items"] if item["source"] == "obligation"]
        assert [(item["date"], item["review_status"]) for item in obligations] == [("2027-05-31", "draft")]
        assert roadmap["obligations_pending"][0]["title"] == "科技型中小企业年度评价"
        profile["high_tech_status"] = "未认定"
        roadmap = build_roadmap(db, company=company, profile=profile, today=today, expanded=True)
        assert not any(item["source"] == "obligation" for item in roadmap["items"])
        db.rollback()
