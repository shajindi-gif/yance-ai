import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from test_qualification_checkup import _enable, _register
from test_qualification_evidence import _document
from test_qualification_readiness import _add_source

from app.core.db import SessionLocal
from app.main import app
from app.models.models import Company, Document, Membership, Notification, Policy, UserRole
from app.services.ip_register.register import readiness_assets, scan_ip_dates
from app.services.ip_register.workbook import SHEET, build_workbook
from app.services.qualifications.catalog import QUALIFICATIONS
from app.services.qualifications.checkup import CHINA_TIME


def test_ip_register_requires_the_pilot():
    with TestClient(app) as client:
        headers, company = _register(client)
        path = f"/api/v1/companies/{company['id']}/ip-assets"
        assert client.get(path, headers=headers).status_code == 404
        _enable(company["tenant_id"], "ip_register")
        result = client.get(path, headers=headers)
        assert result.status_code == 200
        assert result.json()["items"] == []


def _path(company):
    return f"/api/v1/companies/{company['id']}/ip-assets"


def _asset(number="001234", **values):
    return {"kind": "invention", "number": number, "title": "合成专利", "status": "active", **values}


def test_ip_assets_are_role_and_company_scoped_and_detect_stale_updates():
    with TestClient(app) as client:
        owner, company = _register(client)
        other, foreign = _register(client)
        for row in (company, foreign):
            _enable(row["tenant_id"], "ip_register")
        tenant_id = uuid.UUID(company["tenant_id"])
        profile = f"/api/v1/companies/{company['id']}/profile"
        assert client.put(profile, headers=owner, json={"core_products": ["合成研发平台"]}).status_code == 200
        with SessionLocal() as db:
            same_tenant = Company(tenant_id=tenant_id, name="合成分公司")
            db.add(same_tenant)
            db.flush()
            sibling = {**company, "id": str(same_tenant.id)}
            source, _ = _document(db, company)
            sibling_source, _ = _document(db, sibling)
            foreign_source, _ = _document(db, foreign)
            db.commit()
        assert client.get(_path(company), headers=other).status_code == 404
        for wrong in (sibling_source, foreign_source):
            assert client.post(_path(company), headers=owner, json=_asset(source_document_id=wrong)).status_code == 404
        assert client.post(_path(company), headers=owner, json=_asset(products=["不存在的产品"])).status_code == 422
        body = _asset(source_document_id=source, products=["合成研发平台"], acquisition="self")
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.post(_path(company), headers=owner, json=body), range(2)))
        assert sorted(response.status_code for response in responses) == [201, 409]
        assert client.post(_path(company), headers=owner, json=_asset(" ００１２３４ ")).status_code == 409
        assert client.post(_path(sibling), headers=owner, json=_asset()).status_code == 201
        entry = client.get(_path(company), headers=owner).json()["items"][0]
        assert entry["source_status"] == "available"
        assert entry["products"] == ["合成研发平台"]
        edit = {**body, "title": "更新后的合成专利", "expected_updated_at": entry["updated_at"]}
        assert client.put(f"{_path(sibling)}/{entry['id']}", headers=owner, json=edit).status_code == 404
        assert client.put(f"{_path(company)}/{entry['id']}", headers=owner, json=edit).status_code == 200
        assert client.put(f"{_path(company)}/{entry['id']}", headers=owner, json=edit).status_code == 409
        with SessionLocal() as db:
            membership = db.scalar(select(Membership).where(Membership.tenant_id == tenant_id))
            membership.role = UserRole.viewer
            db.get(Document, uuid.UUID(source)).status = "archived"
            db.commit()
        assert client.get(_path(company) + "/export", headers=owner).status_code == 403
        assert client.post(_path(company), headers=owner, json=_asset("002")).status_code == 403
        result = client.get(_path(company), headers=owner).json()
        assert result["can_edit"] is False
        assert result["items"][0]["source_status"] == "unavailable"
        with SessionLocal() as db:
            org = db.get(Company, uuid.UUID(company["id"]))
            assert readiness_assets(db, org, today=datetime.now(CHINA_TIME).date()) == []


def _upload(client, root, headers, payload, digest=None):
    return client.post(root + "/import", headers=headers,
                       files={"file": ("synthetic.xlsx", payload, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                       data={"confirmed_sha256": digest} if digest else {})


def test_excel_previews_duplicates_and_retries_without_overwriting():
    with TestClient(app) as client:
        owner, company = _register(client)
        _enable(company["tenant_id"], "ip_register")
        root = _path(company)
        invalid = build_workbook([_asset("0001"), _asset("0001"), _asset("0002", next_fee_due_on="invalid")])
        preview = _upload(client, root, owner, invalid)
        assert preview.status_code == 200, preview.text
        assert [row["status"] for row in preview.json()["rows"]] == ["ready", "error", "error"]
        assert _upload(client, root, owner, invalid, preview.json()["sha256"]).status_code == 409
        assert client.get(root, headers=owner).json()["items"] == []
        valid = build_workbook([_asset("0001", title="=2+2"), _asset("0002")])
        preview = _upload(client, root, owner, valid)
        assert preview.status_code == 200, preview.text
        digest = preview.json()["sha256"]
        assert _upload(client, root, owner, invalid, digest).status_code == 409
        assert _upload(client, root, owner, valid, digest).json()["inserted"] == 2
        assert _upload(client, root, owner, valid, digest).json()["inserted"] == 0
        conflict = _upload(client, root, owner, build_workbook([_asset("0001", title="其他名称")]))
        assert conflict.json()["can_commit"] is False
        formula = load_workbook(io.BytesIO(build_workbook([_asset("0003")])))
        formula[SHEET]["C2"] = "=2+2"
        unsafe = io.BytesIO()
        formula.save(unsafe)
        formula.close()
        assert _upload(client, root, owner, unsafe.getvalue()).json()["rows"][0]["status"] == "error"
        exported = client.get(root + "/export", headers=owner)
        sheet = load_workbook(io.BytesIO(exported.content), read_only=True)[SHEET]
        rows = list(sheet.iter_rows(min_row=2))
        assert {row[1].value for row in rows} == {"0001", "0002"}
        dangerous = next(row[2] for row in rows if row[1].value == "0001")
        assert dangerous.value == "=2+2" and dangerous.data_type == "s"


def test_reminders_use_enterprise_dates_and_dedupe_by_recipient():
    with TestClient(app) as client:
        owner, company = _register(client)
        for flag in ("ip_register", "qualification_tracking"):
            _enable(company["tenant_id"], flag)
        now = datetime.now(CHINA_TIME)
        today = now.date()
        fee = (today + timedelta(days=3)).isoformat()
        end = (today + timedelta(days=12)).isoformat()
        assert client.post(_path(company), headers=owner, json=_asset("010", next_fee_due_on=fee, expires_on=end)).status_code == 201
        assert client.post(_path(company), headers=owner, json=_asset("020", kind="software", next_fee_due_on=fee)).status_code == 422
        assert client.post(_path(company), headers=owner, json=_asset("030")).status_code == 201
        with SessionLocal() as db:
            assert scan_ip_dates(db, now=now) >= 2
            assert scan_ip_dates(db, now=now) == 0
            rows = list(db.scalars(select(Notification).where(
                Notification.tenant_id == uuid.UUID(company["tenant_id"]), Notification.kind == "ip_register_due",
            )))
            assert len(rows) == 2
            assert all(row.user_id is not None and row.entity_id == company["id"] for row in rows)


def test_qualification_and_evidence_task_use_the_same_register_state():
    rule = next(item for item in QUALIFICATIONS if item.key == "high_tech")
    criterion = next(item for item in rule.criteria if item.key == "core_ip")
    with SessionLocal() as db:
        policy = _add_source(db, title=rule.policy_titles[0], source=rule.source,
                             content=f"合成依据：{rule.anchor}。{criterion.anchor}。")
        policy_id = policy.id
        db.commit()
    try:
        with TestClient(app) as client:
            owner, company = _register(client)
            for flag in ("ip_register", "qualification_checkup", "qualification_readiness"):
                _enable(company["tenant_id"], flag)
            base = f"/api/v1/companies/{company['id']}"
            assert client.put(base + "/profile", headers=owner, json={"intellectual_property": ["合成旧画像"]}).status_code == 200
            result = client.get(base + "/qualification-checkup", headers=owner).json()
            detail = next(item for item in result["qualifications"] if item["key"] == rule.key)
            item = next(item for item in detail["criteria"] if item["key"] == criterion.key)
            assert item["status"] == "missing_info"
            assert item["ip_register"]["total"] == 0
            task = client.post(base + "/qualification-evidence-tasks", headers=owner,
                               json={"qualification_key": rule.key, "criterion_key": criterion.key})
            assert task.status_code == 200, task.text
            assert client.post(_path(company), headers=owner, json=_asset()).status_code == 201
            result = client.get(base + "/qualification-checkup", headers=owner).json()
            detail = next(item for item in result["qualifications"] if item["key"] == rule.key)
            item = next(item for item in detail["criteria"] if item["key"] == criterion.key)
            assert item["status"] == "needs_review"
            assert item["ip_register"]["total"] == 1
    finally:
        with SessionLocal() as db:
            db.delete(db.get(Policy, policy_id))
            db.commit()
