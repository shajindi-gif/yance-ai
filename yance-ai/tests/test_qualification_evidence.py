import hashlib
import uuid
from datetime import datetime, time, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_qualification_checkup import _enable, _register

from app.core.db import SessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.models import (
    Company,
    Document,
    DocumentContent,
    DocumentFactCandidate,
    Membership,
    Notification,
    QualificationEvidenceLink,
    User,
    UserRole,
)
from app.services.qualifications.checkup import CHINA_TIME
from app.services.qualifications.evidence import scan_evidence_expiry

FLAG = "qualification_evidence_library"
CRITERION = "high_tech/tech_staff"


def test_evidence_options_require_the_pilot():
    with TestClient(app) as client:
        headers, company = _register(client)
        _enable(company["tenant_id"])
        _enable(company["tenant_id"], "qualification_readiness")
        url = f"/api/v1/companies/{company['id']}/qualification-evidence/{CRITERION}"
        assert client.get(url, headers=headers).status_code == 404
        _enable(company["tenant_id"], FLAG)
        response = client.get(url, headers=headers)
        assert response.status_code == 200
        assert response.json()["options"] == []


def _enable_e2(tenant_id):
    for key in ("qualification_checkup", "qualification_readiness", FLAG):
        _enable(tenant_id, key)


def _document(db, company, *, page=None, value=12):
    text = f"合成文件：科技人员比例 {value}%"
    digest = hashlib.sha256(text.encode()).hexdigest()
    document = Document(
        company_id=uuid.UUID(company["id"]), tenant_id=uuid.UUID(company["tenant_id"]),
        filename="合成企业证明.pdf", object_key=f"synthetic/{uuid.uuid4().hex}.pdf",
        content_type="application/pdf", status="active", ingestion_status="completed", checksum_sha256=digest,
    )
    db.add(document)
    db.flush()
    assert document.id is not None
    db.add(DocumentContent(
        tenant_id=document.tenant_id, document_id=document.id, parser="pdf",
        parser_version="synthetic", text=text, text_sha256=digest, character_count=len(text), page_count=2,
    ))
    locator = {"character_start": 5, "character_end": len(text)}
    if page is not None:
        locator["page"] = page
    candidate = DocumentFactCandidate(
        tenant_id=document.tenant_id, company_id=document.company_id, document_id=document.id,
        field_key="tech_staff_ratio", status="accepted", value_json={"value": value}, confidence=1,
        evidence_excerpt=text, candidate_hash=digest, source_locator_json=locator,
    )
    db.add(candidate)
    db.flush()
    return str(document.id), str(candidate.id)


def test_evidence_is_company_scoped_and_requires_review():
    with TestClient(app) as client:
        headers, company = _register(client)
        foreign_headers, foreign_company = _register(client)
        _enable_e2(company["tenant_id"])
        _enable_e2(foreign_company["tenant_id"])
        tenant = uuid.UUID(company["tenant_id"])
        start = f"/api/v1/companies/{company['id']}/qualification-evidence"
        url = f"{start}/{CRITERION}"
        with SessionLocal() as db:
            sister = Company(tenant_id=tenant, name="合成同租户企业")
            db.add(sister)
            db.flush()
            document_id, candidate_id = _document(db, company, page=2)
            sibling_document, _ = _document(db, {**company, "id": str(sister.id)})
            other_document, _ = _document(db, foreign_company)
            _, missing_page = _document(db, company, page=999, value=18)
            sibling_id = str(sister.id)
            db.commit()

        options = client.get(url, headers=headers).json()["options"]
        assert not any(o["reference_id"] in {sibling_document, other_document} for o in options)
        assert next(o for o in options if o.get("candidate_id") == candidate_id)["locator"]["page"] == 2
        unlocated = next(o for o in options if o.get("candidate_id") == missing_page)
        assert "page" not in unlocated["locator"]
        assert unlocated["conflict"]

        assert client.get(url, headers=foreign_headers).status_code == 404
        for invalid in (sibling_document, other_document):
            assert client.post(url, headers=headers, json={"kind": "document", "reference_id": invalid}).status_code == 404
        payload = {"kind": "document", "reference_id": document_id, "candidate_id": candidate_id}
        proposed = client.post(url, headers=headers, json=payload)
        assert proposed.status_code == 200, proposed.text
        link = proposed.json()
        assert link["status"] == "suggested"
        assert client.post(url, headers=headers, json=payload).json()["id"] == link["id"]
        link_url = f"{start}/{link['id']}"
        sibling_link_url = f"/api/v1/companies/{sibling_id}/qualification-evidence/{link['id']}"
        assert client.patch(sibling_link_url, headers=headers, json={"status": "confirmed"}).status_code == 404
        assert client.patch(link_url, headers=foreign_headers, json={"status": "confirmed"}).status_code == 404
        with SessionLocal() as db:
            membership = db.scalar(select(Membership).where(Membership.tenant_id == tenant))
            membership.role = UserRole.viewer
            db.commit()
        assert client.get(url, headers=headers).json()["can_review"] is False
        assert client.patch(link_url, headers=headers, json={"status": "confirmed"}).status_code == 403
        with SessionLocal() as db:
            membership = db.scalar(select(Membership).where(Membership.tenant_id == tenant))
            membership.role = UserRole.owner
            db.commit()

        first = client.patch(link_url, headers=headers, json={"status": "confirmed"})
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "confirmed"
        assert first.json()["locator"]["page"] == 2
        assert client.patch(link_url, headers=headers, json={"status": "confirmed"}).json()["status"] == "confirmed"
        assert client.patch(link_url, headers=headers, json={"status": "revoked"}).json()["status"] == "revoked"
        assert client.post(url, headers=headers, json=payload).json()["status"] == "revoked"
        assert client.post(url, headers=headers, json={**payload, "renew": True}).json()["status"] == "suggested"
        assert client.patch(link_url, headers=headers, json={"status": "confirmed"}).json()["status"] == "confirmed"
        with SessionLocal() as db:
            db.get(Document, uuid.UUID(document_id)).status = "archived"
            db.commit()
        expired = client.get(url, headers=headers).json()["links"][0]
        assert expired["status"] == "invalid"
        assert expired["document_id"] is None
        assert expired["excerpt"] is None
        with SessionLocal() as db:
            db.delete(db.get(Document, uuid.UUID(document_id)))
            db.commit()
        deleted = client.get(url, headers=headers).json()["links"][0]
        assert deleted["id"] == link["id"]
        assert deleted["invalid_reason"] == "document_unavailable"


def test_published_fact_is_invalidated_on_new_version_and_reminders_are_deduplicated():
    with TestClient(app) as client:
        headers, company = _register(client)
        _enable_e2(company["tenant_id"])
        _enable(company["tenant_id"], "qualification_tracking")
        base = f"/api/v1/companies/{company['id']}"
        url = f"{base}/qualification-evidence/{CRITERION}"
        today = datetime.now(CHINA_TIME).date()
        assert client.put(f"{base}/profile", headers=headers, json={"tech_staff_ratio": 11}).status_code == 200
        assert client.post(f"{base}/profile/publish", headers=headers).status_code == 201
        choice = next(item for item in client.get(url, headers=headers).json()["options"] if item["kind"] == "company_fact")
        due = today + timedelta(days=2)
        payload = {"kind": choice["kind"], "reference_id": choice["reference_id"], "valid_until": due.isoformat()}
        proposed = client.post(url, headers=headers, json=payload)
        assert proposed.status_code == 200, proposed.text
        link = proposed.json()
        assert link["origin"] == "user_asserted"
        link_url = f"{base}/qualification-evidence/{link['id']}"
        assert client.patch(link_url, headers=headers, json={"status": "confirmed"}).json()["status"] == "confirmed"
        with SessionLocal() as db:
            moment = datetime.combine(today, time(12), tzinfo=CHINA_TIME)
            assert scan_evidence_expiry(db, now=moment) >= 1
            assert scan_evidence_expiry(db, now=moment) == 0
            tenant = uuid.UUID(company["tenant_id"])
            notice = db.scalar(select(Notification).where(
                Notification.tenant_id == tenant, Notification.kind == "qualification_evidence_expiry",
            ))
            assert notice.user_id is not None
            assert notice.entity_id == company["id"]
            notice_id = str(notice.id)
            member = User(tenant_id=tenant, full_name="合成普通成员", password_hash="synthetic", role=UserRole.member)
            db.add(member)
            db.flush()
            db.add(Membership(tenant_id=tenant, user_id=member.id, role=UserRole.member))
            member_token = create_access_token(user_id=member.id, tenant_id=tenant, role=member.role)
            row = db.get(QualificationEvidenceLink, uuid.UUID(link["id"]))
            row.valid_until = today - timedelta(days=1)
            db.commit()
        member_headers = {"Authorization": f"Bearer {member_token}"}
        assert client.get("/api/v1/notifications", headers=member_headers).json() == []
        assert client.get("/api/v1/notifications/unread-count", headers=member_headers).json()["unread"] == 0
        assert client.post(f"/api/v1/notifications/{notice_id}/read", headers=member_headers).status_code == 404
        assert client.post("/api/v1/notifications/read-all", headers=member_headers).json()["updated"] == 0
        assert client.get("/api/v1/notifications/unread-count", headers=headers).json()["unread"] == 1
        assert client.get(url, headers=headers).json()["links"][0]["status"] == "expired"
        assert client.put(f"{base}/profile", headers=headers, json={"tech_staff_ratio": 15}).status_code == 200
        assert client.post(f"{base}/profile/publish", headers=headers).status_code == 201
        assert client.get(url, headers=headers).json()["links"][0]["invalid_reason"] == "fact_superseded"
