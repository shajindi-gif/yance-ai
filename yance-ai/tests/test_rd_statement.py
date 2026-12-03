from datetime import date

import pytest


def test_fact_comparison_uses_amount_unit_and_period():
    from app.services.applications.rd_statement import parse_fact

    yuan = parse_fact("annual_revenue", "2025年度营业收入：1200000元")
    assert yuan == parse_fact("annual_revenue", "2025年度营业收入：120万元")
    assert yuan != parse_fact("annual_revenue", "2024年度营业收入：120万元")
    assert yuan != parse_fact("annual_revenue", "2025年度营业收入：119.99万元")
    for line in ("营业收入：120万元", "2025年度营业收入：120", "2025年度营业收入：120万欧元",
                 "2025年度营业收入：1,20万元", "2025年度营业收入：120万元（预计）"):
        assert parse_fact("annual_revenue", line) is None
    assert parse_fact("founded_date", "成立日期：2022年3月1日") == ("成立日期", "企业存续", date(2022, 3, 1))
    assert parse_fact("founded_date", "成立日期：2022年2月30日") is None


@pytest.mark.parametrize("line", ["123 万元", "历史营业收入预计达到5万元", "2026 年项目预算：5 万元"])
def test_unlabelled_forecast_and_project_budget_do_not_become_financial_facts(line):
    from app.services.applications.rd_statement import parse_fact

    assert parse_fact("annual_revenue", line) is None


def statement_fixture(db, company):
    import hashlib
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    from app.models.models import (
        Application,
        Company,
        EligibilityResult,
        EligibilityRule,
        Evidence,
        Opportunity,
        Policy,
        PolicyChunk,
        PolicyVersion,
        RDProject,
    )
    from app.services.company_profiles import get_or_create_company_profile, publish_company_profile

    org = db.get(Company, UUID(company["id"]))
    profile = get_or_create_company_profile(db, org)
    profile.draft_json = {**profile.draft_json, "industry": "人工智能"}
    snapshot = publish_company_profile(db, profile, created_by=None)
    text = "合成政策第一条：支持人工智能企业。"
    digest = hashlib.sha256(text.encode()).hexdigest()
    now = datetime.now(UTC)
    dates = {"effective_at": now - timedelta(days=2), "expires_at": now + timedelta(days=30),
             "deadline": now + timedelta(days=20)}
    policy = Policy(tenant_id=org.tenant_id, level="national", title="合成研发政策", status="published",
                    content=text, source_url="https://policy.example.invalid/rd", **dates)
    project = RDProject(tenant_id=org.tenant_id, company_id=org.id, code="RD-1", name="合成研发项目",
                        started_on=date(now.year, 1, 1), status="active")
    db.add_all([policy, project])
    db.flush()
    version = PolicyVersion(tenant_id=org.tenant_id, policy_id=policy.id, version=1, title=policy.title,
                            content=text, content_sha256=digest, status="published")
    db.add(version)
    db.flush()
    chunk = PolicyChunk(tenant_id=org.tenant_id, policy_id=policy.id, policy_version_id=version.id,
                        chunk_index=0, content=text, char_start=0, char_end=len(text), content_sha256=digest)
    rule = EligibilityRule(tenant_id=org.tenant_id, policy_id=policy.id, policy_version_id=version.id,
                           name="合成行业条件", fact_key="industry", operator="equals",
                           expected_json={"value": "人工智能"}, source_quote=text, is_hard_gate=True)
    opportunity = Opportunity(tenant_id=org.tenant_id, company_id=org.id, title=policy.title, policy_id=policy.id,
                              policy_version_id=version.id, profile_version_id=snapshot.id)
    db.add_all([rule, chunk, opportunity])
    db.flush()
    result = EligibilityResult(
        tenant_id=org.tenant_id, opportunity_id=opportunity.id, policy_version_id=version.id,
        profile_version_id=snapshot.id, status="POTENTIALLY_ELIGIBLE", summary="合成条件结果",
        criteria_json=[{"rule_id": str(rule.id), "fact_key": rule.fact_key, "operator": rule.operator,
                        "expected": "人工智能", "actual": "人工智能", "status": "PASS", "is_hard_gate": True}],
    )
    application = Application(tenant_id=org.tenant_id, company_id=org.id, opportunity_id=opportunity.id,
                              title="合成申报项目", status="preparing")
    db.add_all([result, application])
    db.flush()
    db.add(Evidence(tenant_id=org.tenant_id, opportunity_id=opportunity.id, eligibility_result_id=result.id,
                    eligibility_rule_id=rule.id, policy_version_id=version.id, policy_chunk_id=chunk.id,
                    source_title=policy.title, source_url=policy.source_url, quote=text, quote_start=0,
                    quote_end=len(text), verified=True))
    return application, project, policy


def statement_document(db, application, text, value, *, company_id=None, filename="合成收入材料.pdf"):
    import hashlib
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.models.models import (
        ApplicationDocumentLink,
        Document,
        DocumentContent,
        DocumentFactCandidate,
    )

    digest = hashlib.sha256(text.encode()).hexdigest()
    tenant_id, owner = application.tenant_id, company_id or application.company_id
    document = Document(tenant_id=tenant_id, company_id=owner, filename=filename,
                        object_key=f"synthetic/{uuid4().hex}.pdf", content_type="application/pdf",
                        status="active", ingestion_status="completed", checksum_sha256=digest)
    db.add(document)
    db.flush()
    db.add_all([
        ApplicationDocumentLink(tenant_id=tenant_id, application_id=application.id, document_id=document.id),
        DocumentContent(tenant_id=tenant_id, document_id=document.id, parser="pdf", parser_version="synthetic",
                        text=text, text_sha256=digest, character_count=len(text)),
        DocumentFactCandidate(tenant_id=tenant_id, company_id=owner, document_id=document.id,
                              field_key="annual_revenue", confidence=1, value_json={"value": value},
                              candidate_hash=digest, evidence_excerpt=text,
                              source_locator_json={"character_start": 4, "character_end": len(text)},
                              status="accepted", reviewed_at=datetime.now(UTC)),
    ])
    db.flush()
    return document


def test_scoped_statement_conflicts_idempotency_sign_and_revocation():
    import os
    from uuid import UUID

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import Company, Membership, UserRole

    if os.getenv("APP_ENV") != "test":
        pytest.skip("isolated PostgreSQL required")
    with TestClient(app) as client, SessionLocal() as db:
        owner, company = _register(client)
        outsider, foreign = _register(client)
        application, project, policy = statement_fixture(db, company)
        first = statement_document(db, application, "2025年度营业收入：120万元", 1200000)
        statement_document(db, application, "2025年度营业收入：1200000元", 1200000, filename="合成等值材料.pdf")
        statement_document(db, application, "2024年度营业收入：110万元", 1100000)
        conflict = statement_document(db, application, "2025年度营业收入：123万元", 1230000)
        sibling = Company(tenant_id=application.tenant_id, name="合成同工作区其他企业")
        db.add(sibling)
        db.flush()
        statement_document(db, application, "2025年度营业收入：999万元", 9990000, company_id=sibling.id)
        db.commit()
        path = f"/api/v1/applications/{application.id}/rd-statement"
        data = {"project_id": str(project.id)}
        assert client.get(path, headers=owner).status_code == 404
        for org in (company, foreign):
            _enable(org["tenant_id"], "rd_statement_v2")
        assert client.get(path, headers=outsider).status_code == 404
        assert client.post(path, headers=outsider, json=data).status_code == 404
        assert client.post(path, headers=owner, json={**data, "amount": 1}).status_code == 422
        created = client.post(path, headers=owner, json=data)
        assert created.status_code == 200, created.text
        item = created.json()
        assert item["content"]["blockers"] == []
        assert len(item["content"]["conflicts"]) == 1
        assert len(item["content"]["facts"]) == 4
        assert client.post(path, headers=owner, json=data).json()["id"] == item["id"]
        sign = f"{path}/{item['id']}/sign"
        deliverable = f"{path}/{item['id']}/download?kind=deliverable&format=json"
        assert client.post(sign, headers=owner, json={"confirmed": True}).status_code == 409
        assert client.get(deliverable, headers=owner).status_code == 409
        assert client.get(f"{path}/{item['id']}/download?format=json", headers=owner).json()["release_status"] == "内部工作稿"
        legacy = f"/api/v1/applications/{application.id}/artifacts/{item['id']}/download"
        assert client.get(legacy, headers=owner).status_code == 404

        conflict.status = "archived"
        db.commit()
        clean = client.post(path, headers=owner, json=data).json()
        assert clean["version"] == 2 and not clean["content"]["conflicts"]
        clean_sign = f"{path}/{clean['id']}/sign"
        clean_export = f"{path}/{clean['id']}/download?kind=deliverable&format=json"
        membership = db.scalar(select(Membership).where(Membership.tenant_id == UUID(company["tenant_id"])))
        membership.role = UserRole.member
        db.commit()
        assert client.post(clean_sign, headers=owner, json={"confirmed": True}).status_code == 403
        membership.role = UserRole.owner
        db.commit()
        signed = client.post(clean_sign, headers=owner, json={"confirmed": True})
        assert signed.status_code == 200, signed.text
        assert signed.json()["deliverable"]
        assert client.get(clean_export, headers=owner).json()["release_status"] == "可交付稿（客户已复核）"
        assert client.get(clean_export, headers=outsider).status_code == 404
        first.status = "archived"
        db.commit()
        assert client.get(clean_export, headers=owner).status_code == 409
        # Source withdrawal blocks an independently signed regenerated version.
        revised = client.post(path, headers=owner, json=data).json()
        revised_path = f"{path}/{revised['id']}"
        assert client.post(f"{revised_path}/sign", headers=owner, json={"confirmed": True}).status_code == 200
        policy.status = "archived"
        db.commit()
        assert client.get(f"{revised_path}/download?kind=deliverable", headers=owner).status_code == 409
