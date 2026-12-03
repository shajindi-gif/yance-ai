import io
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from test_qualification_checkup import _enable, _register
from test_qualification_evidence import _document

from app.core.db import SessionLocal
from app.main import app
from app.models.models import Company, Document, Membership, UserRole
from app.services.rd_ledger.review import load_review
from app.services.rd_ledger.workbook import SHEET, template


def test_ledger_requires_trial_switch():
    with TestClient(app) as client:
        headers, company = _register(client)
        path = f"/api/v1/companies/{company['id']}/rd-ledger"
        assert client.get(path, headers=headers).status_code == 404
        _enable(company["tenant_id"], "rd_ledger")
        response = client.get(path, headers=headers)
        assert response.status_code == 200
        assert response.json()["review"]["high_tech"]["status"] == "pending"


MONTH = "2026-12"


def _path(company):
    return f"/api/v1/companies/{company['id']}/rd-ledger"


def _project(client, root, headers, code="RD01"):
    payload = {"code": code, "name": "合成研发项目", "started_on": "2026-12-01", "status": "active", "budget": "100.01"}
    response = client.post(root + "/projects", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _reading(client, root, headers):
    result = client.get(root, headers=headers, params={"month": MONTH})
    assert result.status_code == 200, result.text
    return result.json()


def _expense(project, ref, amount):
    return {"project_id": project, "month": MONTH, "category": "materials", "amount": amount, "voucher_ref": ref}


def test_exact_monthly_reconciliation_and_stale_corrections():
    with TestClient(app) as client:
        owner, company = _register(client)
        _enable(company["tenant_id"], "rd_ledger")
        root = _path(company)
        project = _project(client, root, owner)
        for value in ("0.001", -0.12, 0.10, "NaN"):
            assert client.post(root + "/expenses", headers=owner, json=_expense(project, "bad", value)).status_code == 422
        outside = {**_expense(project, "early", "1.00"), "month": "2026-11"}
        assert client.post(root + "/expenses", headers=owner, json=outside).status_code == 422
        for code, amount in (("001", "0.10"), ("002", "0.20")):
            response = client.post(root + "/expenses", headers=owner, json=_expense(project, code, amount))
            assert response.status_code == 201, response.text
        result = _reading(client, root, owner)
        assert result["totals"] == {"recorded": "0.30", "confirmed": "0.00", "pending": "0.30"}
        assert all(review["amount"] is None for review in result["review"].values())
        first = result["expenses"][0]
        review_url = f"{root}/expenses/{first['id']}/review"
        assert client.post(review_url, headers=owner, json={"expected_updated_at": first["updated_at"], "status": "confirmed"}).status_code == 200
        assert _reading(client, root, owner)["totals"]["confirmed"] == "0.10"
        response = client.get(root + "/export", headers=owner, params={"month": MONTH})
        assert response.status_code == 200
        book = load_workbook(io.BytesIO(response.content), read_only=True)
        assert book["月度汇总"]["B2"].value == "0.30"
        assert book["月度汇总"]["B3"].value == "0.10"
        assert book["费用明细"]["E2"].value == "001"
        book.close()
        update_url = f"{root}/expenses/{first['id']}"
        corrected = _expense(project, "001", "0.40")
        assert client.put(update_url, headers=owner, json={**corrected, "expected_updated_at": first["updated_at"]}).status_code == 409
        newer = _reading(client, root, owner)["expenses"][0]
        assert client.put(update_url, headers=owner, json={**corrected, "expected_updated_at": newer["updated_at"]}).status_code == 200
        current = _reading(client, root, owner)
        assert current["totals"] == {"recorded": "0.60", "confirmed": "0.00", "pending": "0.60"}
        revised = current["expenses"][0]
        assert client.post(review_url, headers=owner, json={"expected_updated_at": revised["updated_at"], "status": "void"}).status_code == 200
        assert _reading(client, root, owner)["totals"]["recorded"] == "0.20"


def test_company_and_roles_scope_projects_expenses_documents_and_allocations():
    with TestClient(app) as client:
        owner, company = _register(client)
        outsider, foreign = _register(client)
        for item in (company, foreign):
            _enable(item["tenant_id"], "rd_ledger")
        tenant = uuid.UUID(company["tenant_id"])
        with SessionLocal() as db:
            sister = Company(tenant_id=tenant, name="合成分公司")
            db.add(sister)
            db.flush()
            sibling = {**company, "id": str(sister.id)}
            other_doc, _ = _document(db, sibling)
            source, _ = _document(db, company)
            db.commit()
        root, sibling_root = _path(company), _path(sibling)
        first = _project(client, root, owner)
        second = _project(client, root, owner, "RD02")
        sibling_project = _project(client, sibling_root, owner)
        assert client.get(root + "/export", headers=outsider).status_code == 404
        assert client.post(root + "/expenses", headers=owner, json=_expense(sibling_project, "X", "2.00")).status_code == 404
        assert client.post(root + "/expenses", headers=owner, json={**_expense(first, "X", "2.00"),
                                                                    "source_document_id": other_doc}).status_code == 404
        linked = client.post(root + "/expenses", headers=owner, json={**_expense(first, "X", "2.00"),
                                                                     "source_document_id": source})
        assert linked.status_code == 201
        row = _reading(client, root, owner)["expenses"][0]
        review_url = f"{root}/expenses/{row['id']}/review"
        body = {"expected_updated_at": row["updated_at"], "status": "confirmed"}
        assert client.post(f"{sibling_root}/expenses/{row['id']}/review", headers=owner, json=body).status_code == 404
        assert client.post(review_url, headers=owner, json=body).status_code == 200

        staff = {"month": MONTH, "staff_code": "person-01", "percentage": "60.10"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda project: client.put(
                root + "/staff", headers=owner, json={**staff, "project_id": project},
            ), (first, second)))
        assert sorted(reply.status_code for reply in replies) == [200, 409]
        assert client.put(sibling_root + "/staff", headers=owner, json={**staff, "project_id": sibling_project}).status_code == 200
        assert len(_reading(client, root, owner)["staff"]) == 1
        with SessionLocal() as db:
            member = db.scalar(select(Membership).where(Membership.tenant_id == tenant))
            member.role = UserRole.viewer
            db.get(Document, uuid.UUID(source)).status = "archived"
            db.commit()
        assert client.get(root + "/export", headers=owner).status_code == 403
        assert client.post(review_url, headers=owner, json=body).status_code == 403
        snapshot = _reading(client, root, owner)
        assert snapshot["expenses"][0]["status"] == "source_unavailable"
        assert snapshot["totals"]["confirmed"] == "0.00"


def _file(rows):
    book = load_workbook(io.BytesIO(template()))
    for row in rows:
        book[SHEET].append(row)
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def _import(client, root, headers, raw, digest=None):
    fields = {"month": MONTH}
    if digest:
        fields["confirmed_sha256"] = digest
    return client.post(root + "/import", headers=headers, files={"file": ("synthetic.xlsx", raw)}, data=fields)


def test_excel_preview_atomicity_formula_rejection_and_replay():
    with TestClient(app) as client:
        owner, company = _register(client)
        _enable(company["tenant_id"], "rd_ledger")
        root = _path(company)
        _project(client, root, owner)
        good = ["RD01", MONTH, "人员", "12.34", "0001", None]
        invalid = _file([good, good, ["RD01", "2026-11", "材料及直接投入", "0.01", "0002", None],
                         ["RD01", MONTH, "材料及直接投入", "=2+2", "0003", None]])
        plan = _import(client, root, owner, invalid)
        assert plan.status_code == 200, plan.text
        assert [row["status"] for row in plan.json()["rows"]] == ["ready", "error", "error", "error"]
        assert _import(client, root, owner, invalid, plan.json()["sha256"]).status_code == 409
        assert _reading(client, root, owner)["expenses"] == []
        valid = _file([good])
        preview = _import(client, root, owner, valid)
        digest = preview.json()["sha256"]
        assert _import(client, root, owner, invalid, digest).status_code == 409
        assert _import(client, root, owner, valid, digest).json()["inserted"] == 1
        assert _import(client, root, owner, valid, digest).json()["inserted"] == 0
        assert _reading(client, root, owner)["totals"]["recorded"] == "12.34"


def test_unreviewed_configuration_cannot_assert_a_tax_mapping(tmp_path):
    config = tmp_path / "review.yaml"
    config.write_text("""
high_tech:
  version: draft
  review_status: pending
  mappings: {personnel: accepted}
additional_deduction:
  version: draft
  review_status: pending
""", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid RD methodology"):
        load_review(config)
