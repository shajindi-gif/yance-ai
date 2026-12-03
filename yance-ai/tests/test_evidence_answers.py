"""E8 tests use only synthetic material."""

def test_material_retrieval_requires_a_relevant_exact_term():
    from app.services.consultant.evidence_answers import related

    assert related("请问光伏组件检测报告里写了什么？", "合成光伏组件检测报告：额定功率正常。")
    assert related("RD-501", "编号 RD-501 对应本企业研发预算。")
    assert not related("这个怎么样？", "这个企业是某科技公司")
    assert not related("RD-501", "编号 RD-5019 对应研发预算。")
    assert not related("光伏组件检测", "附录：这里写的是建筑工程，不包含测试。")


def document_fixture(db, company, title, text, *, status="active", ingestion_status="completed"):
    from uuid import UUID, uuid4

    from app.models.models import Document, DocumentChunk, DocumentContent
    from app.services.consultant.evidence_answers import digest

    digest_value = digest(text)
    doc = Document(tenant_id=UUID(company["tenant_id"]), company_id=UUID(company["id"]),
                   filename=title, object_key=f"synthetic/{uuid4()}.txt", content_type="text/plain",
                   status=status, ingestion_status=ingestion_status, checksum_sha256=digest_value)
    db.add(doc)
    db.flush()
    db.add_all([
        DocumentContent(tenant_id=doc.tenant_id, document_id=doc.id, parser="text", parser_version="synthetic", text=text,
                        text_sha256=digest_value, character_count=len(text)),
        DocumentChunk(tenant_id=doc.tenant_id, document_id=doc.id, sequence=0, content=text.strip(),
                      content_sha256=digest(text.strip()), character_start=0, character_end=len(text), token_estimate=50),
    ])
    db.flush()
    return doc


def _events(response):
    import json

    assert response.status_code == 200, response.text
    return {event: json.loads(data) for event, data in (block.removeprefix("event: ").split("\ndata: ", 1)
                                                       for block in response.text.strip().split("\n\n"))}


def test_workspace_evidence_is_local_scoped_and_revocable(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from uuid import UUID, uuid4

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register

    from app.api.routes import workspace
    from app.core.config import settings
    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import (
        Company,
        ConversationMessage,
        DocumentChunk,
        Membership,
        Policy,
        PolicyChunk,
        PolicyVersion,
        UserRole,
    )
    from app.services.consultant.evidence_answers import digest

    monkeypatch.setattr(settings, "workspace_ask_enabled", True)

    async def no_provider(*args, **kwargs):
        raise AssertionError("E8 must not invoke a provider")
        yield  # pragma: no cover

    monkeypatch.setattr(workspace.gateway, "complete_stream", no_provider)
    with TestClient(app) as client, SessionLocal() as db:
        owner, company = _register(client)
        outside, other = _register(client)
        sibling = Company(tenant_id=UUID(company["tenant_id"]), name="合成姊妹企业")
        db.add(sibling)
        db.flush()
        own = document_fixture(
            db, company, "合成光伏资料.txt", "  合成光伏组件检测结果：功率正常。<style>合成测试内容</style>",
        )
        document_fixture(db, other, "外租户材料", "光伏组件检测：外租户秘密。")
        document_fixture(db, {"tenant_id": company["tenant_id"], "id": str(sibling.id)},
                         "外企业资料", "光伏组件检测：姊妹企业秘密。")
        document_fixture(db, company, "已归档材料", "光伏组件检测：归档内容。", status="archived")
        document_fixture(db, company, "尚未解析", "光伏组件检测：等待解析。", ingestion_status="queued")
        now = datetime.now(UTC)
        policy_text = "合成光伏组件检测政策条款：应保存检测记录。"
        policy = Policy(tenant_id=UUID(company["tenant_id"]), title="合成光伏组件检测政策", level="national",
                        status="published", effective_at=now - timedelta(days=1),
                        expires_at=now + timedelta(days=5), deadline=now + timedelta(days=4))
        db.add(policy)
        db.flush()
        policy_version = PolicyVersion(tenant_id=policy.tenant_id, policy_id=policy.id, version=1,
                                       title=policy.title, status="published", content=policy_text,
                                       content_sha256=digest(policy_text))
        db.add(policy_version)
        db.flush()
        db.add(PolicyChunk(tenant_id=policy.tenant_id, policy_id=policy.id, policy_version_id=policy_version.id,
                           chunk_index=0, content=policy_text, content_sha256=digest(policy_text),
                           char_start=0, char_end=len(policy_text)))
        db.commit()
        request_id = str(uuid4())
        payload = {"company_id": company["id"], "question": "请查光伏组件检测", "request_id": request_id,
                   "local_evidence": True}
        assert client.post("/api/v1/ask", headers=owner, json=payload).status_code == 403
        for org in (company, other):
            _enable(org["tenant_id"], "workspace_evidence_answers")
        assert client.post("/api/v1/ask", headers=outside, json=payload).status_code == 404
        events = _events(client.post("/api/v1/ask", headers=owner, json=payload))
        assert events["done"]["answer_kind"] == "local_evidence"
        citations = events["citations"]["citations"]
        assert [item["source_type"] for item in citations] == ["document", "policy"]
        assert citations[0]["document_id"] == str(own.id)
        assert citations[1]["policy_quote"] == policy_text
        assert citations[0]["policy_quote"] == "合成光伏组件检测结果：功率正常。"
        assert citations[0]["char_start"] == 2
        assert client.post("/api/v1/ask", headers=owner, json=payload).status_code == 409

        messages = db.scalars(select(ConversationMessage).where(
            ConversationMessage.conversation_id == UUID(request_id), ConversationMessage.role == "assistant"
        )).all()
        assert len(messages) == 1
        assert "功率正常" not in messages[0].content and "policy_quote" not in messages[0].citations_json[0]
        path = f"/api/v1/workspace/conversations/{request_id}"
        assert client.get(path, headers=outside).status_code == 404
        assert client.get(path, headers=owner).json()["messages"][-1]["citations"] == citations
        membership = db.scalar(select(Membership).where(Membership.tenant_id == UUID(company["tenant_id"])))
        membership.role = UserRole.viewer
        db.commit()
        assert client.get(path, headers=owner).json()["messages"][-1]["citations"] == []
        assert client.post("/api/v1/ask", headers=owner, json={**payload, "request_id": str(uuid4())}).status_code == 403
        membership.role = UserRole.owner
        db.commit()
        chunk = db.scalar(select(DocumentChunk).where(DocumentChunk.document_id == own.id))
        before = chunk.content
        chunk.content = "合成光伏组件检测：伪造结果。"
        db.commit()
        assert client.get(path, headers=owner).json()["messages"][-1]["citations"] == []
        chunk.content = before
        own.status = "archived"
        db.commit()
        revoked = client.get(path, headers=owner).json()["messages"][-1]
        assert revoked["citations"] == [] and "失效" in revoked["content"]
        monkeypatch.setattr(settings, "llm_daily_call_limit", 2)
        empty_payload = {**payload, "question": "无匹配的合成查询 ZZ-999", "request_id": str(uuid4())}
        result = _events(client.post("/api/v1/ask", headers=owner, json=empty_payload))
        assert "没有找到依据" in result["token"]["text"]
        assert client.post("/api/v1/ask", headers=owner, json={**empty_payload, "request_id": str(uuid4())}).status_code == 429


def test_qualification_routes_to_published_evidence_and_rejects_conflict(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    from fastapi.testclient import TestClient
    from test_qualification_checkup import HIGH_TECH_TEXT, _enable, _register
    from test_qualification_readiness import _add_source

    from app.core.config import settings
    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import Company
    from app.services.company_profiles import get_or_create_company_profile, publish_company_profile
    from app.services.qualifications.catalog import QUALIFICATIONS

    monkeypatch.setattr(settings, "workspace_ask_enabled", True)
    definition = next(item for item in QUALIFICATIONS if item.key == "high_tech")
    with TestClient(app) as client, SessionLocal() as db:
        owner, company = _register(client)
        _enable(company["tenant_id"], "workspace_evidence_answers")
        request = {"company_id": company["id"], "question": "我们符合高企资格吗？", "local_evidence": True}
        assert "先发布" in _events(client.post("/api/v1/ask", headers=owner, json=request))["token"]["text"]
        org = db.get(Company, UUID(company["id"]))
        profile = get_or_create_company_profile(db, org)
        publish_company_profile(db, profile, created_by=None)
        policy = _add_source(db, title=definition.policy_titles[0], source=definition.source, content=HIGH_TECH_TEXT)
        policy.level = "national"
        db.commit()
        grounded = _events(client.post("/api/v1/ask", headers=owner, json=request))
        assert grounded["done"]["answer_kind"] == "qualification_check"
        assert "画像缺少必要事实" in grounded["token"]["text"]
        assert grounded["citations"]["citations"]
        # A competing snapshot from the same configured source blocks qualification.
        second = _add_source(db, title=definition.policy_titles[0], source=definition.source,
                                content=HIGH_TECH_TEXT + " 合成冲突。")
        second.level = "national"
        db.commit()
        conflict = _events(client.post("/api/v1/ask", headers=owner, json=request))
        assert "冲突" in conflict["token"]["text"] and not conflict["citations"]["citations"]
        second.expires_at = policy.expires_at = datetime.now(UTC) - timedelta(days=2)
        db.commit()
        expired = _events(client.post("/api/v1/ask", headers=owner, json=request))
        assert "过期" in expired["token"]["text"] and not expired["citations"]["citations"]
        db.delete(second)
        db.delete(policy)
        db.commit()
