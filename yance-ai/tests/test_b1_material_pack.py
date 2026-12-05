"""Synthetic batch, source and tenant checks for the B1 preview."""

import hashlib
import json
from datetime import UTC, datetime, timedelta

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
