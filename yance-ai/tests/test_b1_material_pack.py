"""Synthetic batch, source and tenant checks for the B1 preview."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient
from test_qualification_checkup import _enable, _register
from test_rd_statement import statement_fixture

from app.core.config import settings
from app.core.db import SessionLocal
from app.main import app
from app.models.models import Company, Opportunity, PolicyVersion, RequiredMaterial
from app.models.policy_collection import PolicyApplicationWindow


def approved_batch_fixture(db, application, policy, path_to_manifest):
    org = db.get(Company, application.company_id)
    org.province = "合成省"
    org.city = "合成市"
    version = db.get(PolicyVersion, db.get(Opportunity, application.opportunity_id).policy_version_id)
    policy.tenant_id = None
    version.tenant_id = None
    quote = "申报须提交研发项目说明。"
    version.content += quote
    version.content_sha256 = hashlib.sha256(version.content.encode()).hexdigest()
    now = datetime.now(UTC)
    window = PolicyApplicationWindow(policy_id=policy.id, policy_version_id=version.id, window_key="synthetic",
                                     start_date=now-timedelta(days=1), end_date=now+timedelta(days=4),
                                     entry_url=policy.source_url, status="open")
    material = RequiredMaterial(policy_id=policy.id, policy_version_id=version.id,
                                name="研发项目说明", source_quote=quote, is_hard_gate=True)
    db.add_all([window, material])
    db.commit()
    manifest = {
        "schema_version": 1, "window_id": str(window.id), "version_sha256": version.content_sha256,
        "official_url": policy.source_url, "province": org.province, "city": org.city,
        "attachment_sha256s": [], "materials": {str(material.id): "rd_statement"},
    }
    path_to_manifest.write_text(json.dumps(manifest))
    return org, version, window, material, manifest, now


def test_default_off_and_project_scoped_preview(monkeypatch, tmp_path):
    with TestClient(app) as client, SessionLocal() as db:
        owner, company = _register(client)
        outsider, other_company = _register(client)
        application, _, policy = statement_fixture(db, company)
        path = f"/api/v1/applications/{application.id}/material-pack"
        db.commit()
        assert client.get(path, headers=owner).status_code == 404
        _enable(company["tenant_id"], "b1_high_tech_material_pack")
        _enable(other_company["tenant_id"], "b1_high_tech_material_pack")
        missing = client.get(path, headers=owner)
        assert missing.status_code == 200, missing.text
        assert missing.json()["batch"] is None
        assert missing.json()["materials"] == []
        detail = client.get(path.removesuffix("/material-pack"), headers=owner)
        assert detail.json()["material_pack_enabled"] is True
        assert client.get(path, headers=outsider).status_code == 404

        path_to_manifest = tmp_path / "approved.json"
        org, version, window, material, manifest, now = approved_batch_fixture(
            db, application, policy, path_to_manifest,
        )
        quote = material.source_quote
        monkeypatch.setattr(settings, "b1_material_pack_manifest", str(path_to_manifest))
        preview = client.get(path, headers=owner)
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["batch"]["window_id"] == str(window.id)
        assert body["materials"][0]["quote"] == quote
        assert body["materials"][0]["template"] == "rd_statement"
        assert body["materials"][0]["quote_start"] == version.content.index(quote)
        assert client.get(path, headers=outsider).status_code == 404

        path_to_manifest.write_text(json.dumps({**manifest, "attachment_sha256s": ["1" * 64]}))
        assert client.get(path, headers=owner).json()["batch"] is None
        path_to_manifest.write_text(json.dumps({**manifest, "materials": {}}))
        uncovered = client.get(path, headers=owner).json()
        assert uncovered["materials"][0]["template"] is None
        assert "存在未映射的必需材料" in uncovered["blockers"]
        path_to_manifest.write_text(json.dumps(manifest))
        org.city = "其他合成市"
        db.commit()
        assert client.get(path, headers=owner).json()["batch"] is None

        org.city = manifest["city"]
        window.start_date = now - timedelta(days=8)
        window.end_date = now - timedelta(days=1)
        db.commit()
        assert client.get(path, headers=owner).json()["batch"] is None

        window.end_date = now + timedelta(days=4)
        material.source_quote = "原文未包含的合成条目"
        db.commit()
        tampered = client.get(path, headers=owner).json()
        assert tampered["materials"] == []
        assert "存在无法唯一定位原文的材料条目" in tampered["blockers"]


def test_pack_uses_confirmed_facts_and_requires_current_signature_and_project_entitlement(monkeypatch, tmp_path):
    from uuid import uuid4

    from sqlalchemy import select
    from test_rd_statement import statement_document

    from app.models.models import Entitlement, Order, Product

    with TestClient(app) as client, SessionLocal() as db:
        owner, company = _register(client)
        outsider, other_company = _register(client)
        application, project, policy = statement_fixture(db, company)
        manifest = tmp_path / "approved.json"
        approved_batch_fixture(db, application, policy, manifest)
        statement_document(db, application, "２０２５年度营业收入：１２０万元", 1200000)
        conflict = statement_document(db, application, "2025年度营业收入：123万元", 1230000)
        brother = Company(tenant_id=application.tenant_id, name="合成其他公司")
        db.add(brother)
        db.flush()
        statement_document(db, application, "2025年度营业收入：999万元", 9990000, company_id=brother.id)
        product = db.scalar(select(Product).where(Product.code == "APPLICATION_PLAN"))
        order = Order(tenant_id=application.tenant_id, order_no=f"test-{uuid4().hex}", product_code=product.code,
                      amount=699, currency="CNY", resource_type="plan", resource_id=application.id, status="paid")
        db.add(order)
        db.flush()
        entitlement = Entitlement(tenant_id=application.tenant_id, product_id=product.id, order_id=order.id,
                                  resource_type="plan", resource_id=application.id, status="active")
        db.add(entitlement)
        db.commit()
        for org in (company, other_company):
            _enable(org["tenant_id"], "b1_high_tech_material_pack")
        monkeypatch.setattr(settings, "b1_material_pack_manifest", str(manifest))
        url = f"/api/v1/applications/{application.id}/material-pack"
        payload = {"project_id": str(project.id)}
        assert client.post(url, headers=owner, json={**payload, "revenue": 999}).status_code == 422
        assert client.post(url, headers=outsider, json=payload).status_code == 404
        assert client.post(url, headers=owner, json=payload).status_code == 403
        order.resource_type = entitlement.resource_type = "b1_material_pack"
        order.material_pack_manifest_sha256 = client.get(url, headers=owner).json()["batch"]["manifest_sha256"]
        db.commit()
        created = client.post(url, headers=owner, json=payload)
        assert created.status_code == 200, created.text
        original = created.json()
        assert original["content"]["conflicts"]
        sign = {"confirmed": True, "checksum_sha256": original["checksum_sha256"]}
        assert client.post(f"{url}/{original['id']}/sign", headers=owner, json=sign).status_code == 409
        conflict.status = "archived"
        db.commit()
        current = client.post(url, headers=owner, json=payload).json()
        assert current["version"] == original["version"] + 1
        assert client.post(url, headers=owner, json=payload).json()["id"] == current["id"]
        assert {x["value"] for x in current["content"]["facts"]} == {"1200000"}
        assert not current["content"]["conflicts"]
        sign_url = f"{url}/{current['id']}/sign"
        download = f"{url}/{current['id']}/download"
        assert client.get(download, headers=owner).status_code == 409
        assert client.post(sign_url, headers=owner, json=sign).status_code == 409
        assert client.post(sign_url, headers=owner, json={
            "confirmed": True, "checksum_sha256": current["checksum_sha256"],
        }).status_code == 200
        exported = client.get(download, headers=owner)
        assert exported.status_code == 200
        with ZipFile(BytesIO(exported.content)) as docx:
            document = docx.read("word/document.xml").decode()
        assert "1200000" in document
        assert "9990000" not in document
        assert "申报须提交研发项目说明。" in document
        assert client.get(download, headers=outsider).status_code == 404
        legacy = f"/api/v1/applications/{application.id}/artifacts/{current['id']}/download"
        assert client.get(legacy, headers=owner).status_code == 404
        entitlement.status = "revoked"
        db.commit()
        assert client.get(download, headers=owner).status_code == 403


def test_b1_order_pins_manifest_and_settlement_grants_only_project_entitlement(monkeypatch, tmp_path):
    from uuid import uuid4

    from sqlalchemy import select

    from app.models.models import (
        Entitlement,
        FeatureFlag,
        Order,
        Payment,
        Refund,
        TenantFeatureFlag,
    )
    from app.services.payments.refunds import complete_refund
    from app.services.payments.settlement import settle_payment

    with TestClient(app) as client, SessionLocal() as db:
        owner, company = _register(client)
        outsider, foreign = _register(client)
        application, project, policy = statement_fixture(db, company)
        from test_rd_statement import statement_document
        statement_document(db, application, "2025年度营业收入：120万元", 1200000)
        manifest_path = tmp_path / "reviewed.json"
        approved_batch_fixture(db, application, policy, manifest_path)
        monkeypatch.setattr(settings, "b1_material_pack_manifest", str(manifest_path))
        _enable(company["tenant_id"], "b1_high_tech_material_pack")
        _enable(foreign["tenant_id"], "b1_high_tech_material_pack")
        base = f"/api/v1/applications/{application.id}/material-pack"
        draft = f"{base}/draft"
        order_path = "/api/v1/orders"
        payload = {
            "product_code": "APPLICATION_PLAN", "resource_id": str(application.id),
            "client_request_id": str(uuid4()),
        }
        assert client.post(order_path, headers=owner, json=payload).status_code == 409
        monkeypatch.setattr(settings, "b1_material_pack_sales_enabled", True)
        assert client.post(order_path, headers=outsider, json=payload).status_code == 404
        response = client.post(order_path, headers=owner, json=payload)
        assert response.status_code == 201, response.text
        body = response.json()
        pending = client.get(draft, headers=owner).json()
        assert pending["pending_order_id"] == body["id"]
        assert pending["quote"] is None
        assert client.get(draft, headers=outsider).status_code == 404
        checkout = client.get(f"{order_path}/{body['id']}/checkout", headers=owner).json()
        assert checkout["order"]["resource_type"] == "b1_material_pack"
        assert checkout["can_continue"] is True
        assert client.post(order_path, headers=owner, json=payload).json()["id"] == body["id"]
        assert client.post(order_path, headers=owner, json={**payload, "client_request_id": str(uuid4())}).status_code == 409
        from uuid import UUID
        order = db.get(Order, UUID(body["id"]))
        assert order.material_pack_manifest_sha256 == client.get(base, headers=owner).json()["batch"]["manifest_sha256"]
        payment = Payment(tenant_id=order.tenant_id, order_id=order.id, provider="alipay", amount=order.amount,
                          currency=order.currency, provider_trade_no=f"synthetic-{uuid4().hex}", status="pending")
        db.add(payment)
        db.commit()
        callback = dict(payment=payment, provider_event_id=f"synthetic-{uuid4().hex}", event_type="test",
                        paid_amount=order.amount, currency="CNY", payload=b"synthetic")
        assert settle_payment(db, **callback).accepted
        assert settle_payment(db, **callback).accepted
        entitlement = db.scalars(select(Entitlement).where(Entitlement.order_id == order.id)).one()
        assert entitlement.resource_type == "b1_material_pack" and entitlement.resource_id == application.id
        assert client.get(draft, headers=owner).json()["entitled"] is True
        manifest_data = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps({**manifest_data, "materials": {}}))
        assert client.get(draft, headers=owner).json()["entitled"] is False
        assert client.get(f"{order_path}/{body['id']}/checkout", headers=outsider).status_code == 404
        manifest_path.write_text(json.dumps(manifest_data))
        generated = client.post(base, headers=owner, json={"project_id": str(project.id)})
        assert generated.status_code == 200, generated.text
        artifact = generated.json()
        sign = client.post(f"{base}/{artifact['id']}/sign", headers=owner, json={
            "confirmed": True, "checksum_sha256": artifact["checksum_sha256"],
        })
        assert sign.status_code == 200, sign.text
        download = f"{base}/{artifact['id']}/download"
        flag = db.scalar(select(TenantFeatureFlag).join(FeatureFlag).where(
            TenantFeatureFlag.tenant_id == order.tenant_id, FeatureFlag.key == "b1_high_tech_material_pack",
        ))
        flag.enabled = False
        db.commit()
        assert client.get(download, headers=owner).status_code == 200
        refund = Refund(tenant_id=order.tenant_id, order_id=order.id, payment_id=payment.id,
                        provider=payment.provider, idempotency_key=str(uuid4()),
                        provider_refund_no=f"synthetic-{uuid4().hex}", reason="合成退款验收",
                        amount=order.amount, currency=order.currency)
        db.add(refund)
        db.commit()
        receipt = dict(provider_id="synthetic-refund-confirmed", amount=order.amount,
                       currency=order.currency, payload=b"synthetic-refund")
        complete_refund(db, refund, **receipt)
        complete_refund(db, refund, **receipt)
        assert order.status == "refunded"
        assert entitlement.status == "revoked"
        assert client.get(download, headers=owner).status_code == 404
