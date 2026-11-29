"""Phase B: free qualification self-check tied to verbatim policy text."""

import hashlib
import os
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import SessionLocal
from app.main import app
from app.models.models import FeatureFlag, Policy, PolicyVersion, TenantFeatureFlag

pytestmark = pytest.mark.skipif(os.getenv("APP_ENV") != "test", reason="isolated PostgreSQL required")

HIGH_TECH_TEXT = (
    "第十一条 认定为高新技术企业须同时满足以下条件："
    "（一）企业申请认定时须注册成立一年以上；"
    "（二）企业通过自主研发、受让、受赠、并购等方式，获得对其主要产品（服务）在技术上发挥核心支持作用的知识产权的所有权；"
    "（三）对企业主要产品（服务）发挥核心支持作用的技术属于《国家重点支持的高新技术领域》规定的范围；"
    "（四）企业从事研发和相关技术创新活动的科技人员占企业当年职工总数的比例不低于10%；"
    "（五）企业近三个会计年度的研究开发费用总额占同期销售收入总额的比例符合如下要求："
    "1.最近一年销售收入小于5,000万元（含）的企业，比例不低于5%；"
    "3.最近一年销售收入在2亿元以上的企业，比例不低于3%；"
    "（六）近一年高新技术产品（服务）收入占企业同期总收入的比例不低于60%；"
    "（七）企业创新能力评价应达到相应要求；"
    "（八）企业申请认定前一年内未发生重大安全、重大质量事故或严重环境违法行为。"
)  # synthetic fixture: the 5,000万–2亿 tier sentence is deliberately left out


def _register(client):
    response = client.post("/api/v1/auth/register", json={
        "company_name": "合成资质体检企业", "owner_email": f"qc-{uuid.uuid4().hex}@example.com",
        "owner_name": "合成用户", "owner_password": "synthetic-password-123456", "agreed_terms_version": "test-terms",
    })
    assert response.status_code == 201, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    company = client.get("/api/v1/companies", headers=headers).json()[0]
    return headers, company


def _enable(tenant_id, key="qualification_checkup"):
    with SessionLocal() as db:
        flag = db.scalar(select(FeatureFlag).where(FeatureFlag.key == key))
        db.add(TenantFeatureFlag(tenant_id=uuid.UUID(tenant_id), feature_flag_id=flag.id, enabled=True))
        db.commit()


@pytest.fixture(scope="module", autouse=True)
def _high_tech_policy():
    """One global high-tech measure; tech-SME and SRDI measures are absent on purpose."""
    with SessionLocal() as db:
        policy = Policy(title="高新技术企业认定管理办法（合成样例）", status="published", content=HIGH_TECH_TEXT)
        db.add(policy)
        db.flush()
        db.add(PolicyVersion(policy_id=policy.id, version=1, title=policy.title, content=HIGH_TECH_TEXT, status="published",
                             content_sha256=hashlib.sha256(HIGH_TECH_TEXT.encode()).hexdigest()))
        db.commit()
        policy_id = policy.id
    yield
    with SessionLocal() as db:
        db.query(PolicyVersion).filter(PolicyVersion.policy_id == policy_id).delete()
        db.query(Policy).filter(Policy.id == policy_id).delete()
        db.commit()


def _profile(client, headers, company_id, **fields):
    body = dict(fields)
    response = client.put(f"/api/v1/companies/{company_id}/profile", headers=headers, json=body)
    assert response.status_code == 200, response.text


def _by_key(result, key):
    return next(item for item in result["qualifications"] if item["key"] == key)


def test_flag_off_hides_the_checkup():
    client = TestClient(app)
    headers, company = _register(client)
    assert client.get(f"/api/v1/companies/{company['id']}/qualification-checkup", headers=headers).status_code == 404


def test_criteria_are_judged_only_against_verified_source_text():
    client = TestClient(app)
    headers, company = _register(client)
    _enable(company["tenant_id"])
    _profile(
        client, headers, company["id"],
        founded_date=(date.today() - timedelta(days=800)).isoformat(),
        tech_staff_ratio=8, annual_revenue=30_000_000, rd_expense_ratio=6,
        intellectual_property=["发明专利 1 项"],
    )
    response = client.get(f"/api/v1/companies/{company['id']}/qualification-checkup", headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert "不是认定结论" in result["disclaimer"]
    assert "符合资格" not in response.text

    high_tech = _by_key(result, "high_tech")
    assert high_tech["source_status"] == "verified"
    status = {item["key"]: item["status"] for item in high_tech["criteria"]}
    assert status == {
        "founded": "met",
        "core_ip": "needs_review",
        "tech_field": "needs_review",
        "tech_staff": "gap",
        "rd_ratio": "met",
        "high_tech_revenue": "missing_info",
        "innovation": "needs_review",
        "no_incident": "needs_review",
    }
    for item in high_tech["criteria"]:
        source = item["source"]
        assert source is not None
        assert HIGH_TECH_TEXT[source["char_start"]:source["char_end"]] == source["anchor"]
        assert source["anchor"] in source["quote"]

    # Measures not in the policy library are never judged, whatever the profile says.
    for key in ("tech_sme", "specialized_sme"):
        qualification = _by_key(result, key)
        assert qualification["source_status"] == "policy_not_found"
        assert {item["status"] for item in qualification["criteria"]} == {"source_unverified"}
        assert all(item["source"] is None for item in qualification["criteria"])
        assert all("尚未收录" in item["reason"] for item in qualification["criteria"])


def test_missing_anchor_is_not_judged_even_when_figures_look_fine():
    client = TestClient(app)
    headers, company = _register(client)
    _enable(company["tenant_id"])
    # 1 亿 revenue falls in the 5,000万–2亿 tier, whose sentence is absent from the source.
    _profile(client, headers, company["id"], annual_revenue=100_000_000, rd_expense_ratio=9)
    result = client.get(f"/api/v1/companies/{company['id']}/qualification-checkup", headers=headers).json()
    rd = next(item for item in _by_key(result, "high_tech")["criteria"] if item["key"] == "rd_ratio")
    assert rd["status"] == "source_unverified"
    assert rd["source"] is None


def test_another_tenants_private_policy_is_never_a_source_and_companies_stay_private():
    client = TestClient(app)
    headers, company = _register(client)
    other_headers, other_company = _register(client)
    _enable(company["tenant_id"])
    _enable(other_company["tenant_id"])
    with SessionLocal() as db:
        private = Policy(
            tenant_id=uuid.UUID(other_company["tenant_id"]), title="科技型中小企业评价办法（他人私有）",
            status="published", content="职工总数不超过500人。年销售收入不超过2亿元。资产总额不超过2亿元。",
        )
        db.add(private)
        db.flush()
        db.add(PolicyVersion(policy_id=private.id, tenant_id=private.tenant_id, version=1, title=private.title,
                             content=private.content, status="published",
                             content_sha256=hashlib.sha256(private.content.encode()).hexdigest()))
        db.commit()
    mine = client.get(f"/api/v1/companies/{company['id']}/qualification-checkup", headers=headers).json()
    assert _by_key(mine, "tech_sme")["source_status"] == "policy_not_found"
    theirs = client.get(f"/api/v1/companies/{other_company['id']}/qualification-checkup", headers=other_headers).json()
    assert _by_key(theirs, "tech_sme")["source_status"] == "verified"
    assert client.get(f"/api/v1/companies/{other_company['id']}/qualification-checkup", headers=headers).status_code == 404


def test_held_qualification_reports_estimated_expiry():
    client = TestClient(app)
    headers, company = _register(client)
    _enable(company["tenant_id"])
    _profile(client, headers, company["id"], high_tech_status="已认定", high_tech_certified_at="2024-02-29")
    high_tech = _by_key(client.get(f"/api/v1/companies/{company['id']}/qualification-checkup", headers=headers).json(), "high_tech")
    assert high_tech["held"] is True
    assert high_tech["certified_at"] == "2024-02-29"
    assert high_tech["estimated_expiry"] == "2027-02-28"


def test_tampered_policy_text_is_not_used_as_a_source():
    client = TestClient(app)
    headers, company = _register(client)
    _enable(company["tenant_id"])
    text = "（专精特新合成样例）上年度研发费用总额不低于100万元。"
    with SessionLocal() as db:
        policy = Policy(title="优质中小企业梯度培育管理暂行办法（合成）", status="published", content=text)
        db.add(policy)
        db.flush()
        db.add(PolicyVersion(policy_id=policy.id, version=1, title=policy.title, content=text, status="published",
                             content_sha256=hashlib.sha256("另一段文字".encode()).hexdigest()))
        db.commit()
        policy_id = policy.id
    try:
        _profile(client, headers, company["id"], rd_expense_amount=2_000_000)
        srdi = _by_key(client.get(f"/api/v1/companies/{company['id']}/qualification-checkup", headers=headers).json(), "specialized_sme")
        assert srdi["source_status"] == "integrity_failed"
        assert {item["status"] for item in srdi["criteria"]} == {"source_unverified"}
    finally:
        with SessionLocal() as db:
            db.query(PolicyVersion).filter(PolicyVersion.policy_id == policy_id).delete()
            db.query(Policy).filter(Policy.id == policy_id).delete()
            db.commit()
