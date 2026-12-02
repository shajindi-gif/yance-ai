import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_qualification_checkup import _enable, _register
from test_qualification_evidence import _document

from app.core.db import SessionLocal
from app.main import app
from app.models.models import (
    Application,
    Company,
    Document,
    Membership,
    Opportunity,
    Policy,
    PolicyVersion,
    UserRole,
)
from app.services.funding import benefit_triggers, pipeline
from app.services.qualifications.checkup import policy_day


def test_funding_pipeline_needs_explicit_pilot():
    with TestClient(app) as client:
        headers, company = _register(client)
        path = f"/api/v1/companies/{company['id']}/funding-pipeline"
        assert client.get(path, headers=headers).status_code == 404
        _enable(company["tenant_id"], "funding_pipeline")
        result = client.get(path, headers=headers)
        assert result.status_code == 200
        assert result.json()["totals"] == {"approved": None, "received": None}


def _path(company):
    return f"/api/v1/companies/{company['id']}/funding-pipeline"


def _fixture(db, company, *, title="合成资金政策", amount="最高100万元", province=None, city=None):
    now = datetime.now(UTC)
    text = f"合成样例：已认定且有效的高新技术企业可提交材料。{amount}。"
    source = f"https://test.example.gov.cn/policy/{uuid.uuid4().hex}"
    policy = Policy(title=title, status="published", province=province, city=city,
                    issuing_authority="合成主管机构", source_url=source, support_amount=amount,
                    start_date=now - timedelta(days=2), deadline=now + timedelta(days=3))
    db.add(policy)
    db.flush()
    version = PolicyVersion(
        policy_id=policy.id, version=1, title=title, content=text, status="published",
        source_url=source, issuer=policy.issuing_authority, content_sha256=hashlib.sha256(text.encode()).hexdigest(),
        application_deadline=policy.deadline,
    )
    db.add(version)
    db.flush()
    owner = {"tenant_id": uuid.UUID(company["tenant_id"]), "company_id": uuid.UUID(company["id"])}
    opportunity = Opportunity(**owner, title=title, policy_id=policy.id, policy_version_id=version.id)
    db.add(opportunity)
    db.flush()
    application = Application(**owner, opportunity_id=opportunity.id, title=f"{title}的申报")
    db.add(application)
    db.flush()
    return policy, version, str(opportunity.id), str(application.id)


def _board(client, root, headers):
    answer = client.get(root, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _advance(client, root, headers, item, stage, **payload):
    return client.post(f"{root}/{item['id']}/transitions", headers=headers, json={
        "stage": stage, "occurred_on": pipeline.today().isoformat(), "reference": "合成业务核对记录",
        "expected_updated_at": item["updated_at"], **payload,
    })


def test_manual_funding_records_require_proof_and_separate_cash_from_approval():
    with TestClient(app) as client:
        owner, company = _register(client)
        outsider, foreign = _register(client)
        for org in (company, foreign):
            _enable(org["tenant_id"], pipeline.FLAG)
        tenant_id = uuid.UUID(company["tenant_id"])
        with SessionLocal() as db:
            _, _, opportunity, application = _fixture(db, company, amount="根据评审确定，视实际支出核定")
            sister = Company(tenant_id=tenant_id, name="合成姊妹企业")
            db.add(sister)
            db.flush()
            sibling = {**company, "id": str(sister.id)}
            _, _, sibling_opportunity, sibling_application = _fixture(db, sibling, title="其他公司的机会")
            approval_doc, _ = _document(db, company, value=12)
            receipt_doc, _ = _document(db, company, value=13)
            sibling_doc, _ = _document(db, sibling, value=14)
            db.commit()
        root = _path(company)
        assert client.get(root, headers=outsider).status_code == 404
        assert client.post(root + "/opportunities", headers=owner, json={"opportunity_id": sibling_opportunity}).status_code == 404
        with ThreadPoolExecutor(max_workers=2) as pool:
            created = list(pool.map(lambda _: client.post(
                root + "/opportunities", headers=owner, json={"opportunity_id": opportunity},
            ), range(2)))
        assert all(result.status_code == 200 for result in created)
        assert created[0].json() == created[1].json()
        initial = _board(client, root, owner)
        assert initial["totals"] == {"approved": None, "received": None}
        item = initial["items"][0]
        assert item["amount_text"] == "根据评审确定，视实际支出核定"
        assert item["amount_max"] is None
        assert _advance(client, root, owner, item, "approved", amount="19.20", document_id=approval_doc).status_code == 409
        bind = f"{root}/{item['id']}/application"
        body = {"expected_updated_at": item["updated_at"]}
        assert client.put(bind, headers=owner, json={**body, "application_id": sibling_application}).status_code == 404
        assert client.put(bind, headers=owner, json={**body, "application_id": application}).status_code == 200
        assert _advance(client, root, owner, item, "preparing").status_code == 409
        for stage in ("preparing", "submitted"):
            item = _board(client, root, owner)["items"][0]
            reply = _advance(client, root, owner, item, stage)
            assert reply.status_code == 200, reply.text
        item = _board(client, root, owner)["items"][0]
        assert _advance(client, root, owner, item, "approved", amount="19.20").status_code == 422
        assert _advance(client, root, owner, item, "approved", amount="19.20", document_id=sibling_doc).status_code == 404
        with SessionLocal() as db:
            membership = db.scalar(select(Membership).where(Membership.tenant_id == tenant_id))
            membership.role = UserRole.member
            db.commit()
        assert _advance(client, root, owner, item, "approved", amount="19.20", document_id=approval_doc).status_code == 403
        with SessionLocal() as db:
            membership = db.scalar(select(Membership).where(Membership.tenant_id == tenant_id))
            membership.role = UserRole.owner
            db.commit()
        assert _advance(client, root, owner, item, "approved", amount="19.20", document_id=approval_doc).status_code == 200
        item = _board(client, root, owner)["items"][0]
        assert _advance(client, root, owner, item, "received", amount="19.21", document_id=receipt_doc).status_code == 409
        assert _advance(client, root, owner, item, "received", amount="10.05", document_id=receipt_doc).status_code == 200
        totals = _board(client, root, owner)
        assert totals["totals"] == {"approved": "19.20", "received": "10.05"}
        assert totals["stages"]["approved"]["count"] == 0
        item = totals["items"][0]
        assert _advance(client, root, owner, item, "received", amount="9.05", document_id=receipt_doc).status_code == 200
        result = _board(client, root, owner)
        assert result["totals"] == {"approved": "19.20", "received": "9.05"}
        assert _board(client, _path(sibling), owner)["items"] == []
        with SessionLocal() as db:
            db.get(Document, uuid.UUID(receipt_doc)).status = "archived"
            db.commit()
        after = _board(client, root, owner)
        assert after["totals"] == {"approved": "19.20", "received": None}
        assert after["items"][0]["proof_unavailable"] is True


def test_reviewed_rules_match_only_current_proven_policy_and_published_region(monkeypatch):
    with TestClient(app) as client:
        owner, company = _register(client)
        _enable(company["tenant_id"], pipeline.FLAG)
        base = f"/api/v1/companies/{company['id']}"
        with SessionLocal() as db:
            policy, version, _, _ = _fixture(db, company, province="上海市", city="上海市")
            rule = benefit_triggers.Trigger(
                key="synthetic_01", province="上海市", city="上海市", qualification_key="high_tech",
                policy_version_id=version.id, content_sha256=version.content_sha256, source_url=version.source_url,
                issuer=policy.issuing_authority, anchor="已认定且有效的高新技术企业可提交材料",
                starts_on=policy_day(policy.start_date), ends_on=policy_day(policy.deadline),
                review_status="expert_reviewed", reviewed_by="合成规则测试", reviewed_at=pipeline.today(),
            )
            db.commit()
        wrong = rule.model_copy(update={"key": "synthetic_wrong_region", "province": "浙江省", "city": "杭州市"})
        missing = rule.model_copy(update={"key": "synthetic_missing_anchor", "anchor": "合成测试中不存在的引用段落"})
        expired = rule.model_copy(update={"key": "synthetic_expired", "ends_on": pipeline.today() - timedelta(days=1)})
        draft = rule.model_copy(update={"key": "synthetic_draft", "review_status": "draft"})
        monkeypatch.setattr(benefit_triggers, "TRIGGERS", (wrong, missing, expired, draft))
        certified = pipeline.today() - timedelta(days=60)
        profile = {"high_tech_status": "已认定", "high_tech_certified_at": certified.isoformat(), "province": "上海市", "city": "上海市"}
        assert client.put(base + "/profile", headers=owner, json=profile).status_code == 200
        assert client.post(base + "/profile/publish", headers=owner).status_code == 201
        result = client.post(_path(company) + "/discover", headers=owner).json()
        assert result["created"] == 0
        assert result["blocked"] == {"region_unconfirmed": 1, "anchor_missing": 1, "window_inactive": 1, "unreviewed": 1}
        assert _board(client, _path(company), owner)["items"] == []
        monkeypatch.setattr(benefit_triggers, "TRIGGERS", (rule,))
        assert client.post(base + "/profile/publish", headers=owner).status_code == 201
        assert client.post(_path(company) + "/discover", headers=owner).json()["created"] == 0
        item = _board(client, _path(company), owner)["items"][0]
        assert item["origin"] == "qualification" and item["source"]["anchor"] == rule.anchor
        assert item["amount_max"] == "1000000.00"
        assert _board(client, _path(company), owner)["totals"]["approved"] is None
