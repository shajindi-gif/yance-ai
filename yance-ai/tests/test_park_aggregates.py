def test_publication_requires_both_groups_to_clear_the_threshold():
    from app.services.park_registry.aggregates import count_band

    assert count_band(0, 10) is None
    assert count_band(5, 9) is None
    assert count_band(9, 10) is None
    assert count_band(5, 10) == "5–9"
    assert count_band(12, 20) == "10–19"


def _synthetic_credit(index):
    from app.services.recognition.parser import ALPHABET, WEIGHTS

    stem = f"990000000000{index:05d}"
    checksum = (-sum(ALPHABET.index(char) * weight for char, weight in zip(stem, WEIGHTS, strict=True))) % 31
    return stem + ALPHABET[checksum]


def synthetic_park(db, park_id, *, confirmed=True):
    from datetime import UTC, datetime

    from app.models.park_policy import Park

    park = Park(park_id=park_id, name=f"合成园区 {park_id}", park_type="tech_park",
                province="上海市", city="上海市", district="浦东新区",
                boundary_status="confirmed" if confirmed else "needs_confirmation",
                boundary_note="合成测试边界", source_url="https://example.invalid/park",
                verification_status="metadata_verified", verified_at=datetime.now(UTC), catalog_version="synthetic")
    db.add(park)
    db.flush()
    return park


def synthetic_member(db, tenant_id, index, *, district="浦东新区"):
    from datetime import timedelta
    from uuid import uuid4

    from app.models.models import Company, Document
    from app.services.company_profiles import get_or_create_company_profile, publish_company_profile
    from app.services.funding.pipeline import today

    company = Company(tenant_id=tenant_id, name=f"合成园区企业 {index}", unified_credit_code=_synthetic_credit(index))
    db.add(company)
    db.flush()
    profile = get_or_create_company_profile(db, company)
    held = index % 10 < 5
    profile.draft_json = {
        **profile.draft_json, "province": "上海市", "city": "上海市", "district": district,
        "high_tech_status": "已认定" if held else "未认定",
        "high_tech_certified_at": (today() - timedelta(days=1070)).isoformat() if held else None,
        "specialized_sme_status": "已认定" if index % 10 == 0 else "未认定",
    }
    publish_company_profile(db, profile, created_by=None)
    doc = Document(tenant_id=tenant_id, company_id=company.id, filename="合成归属证明.pdf",
                   content_type="application/pdf", object_key=f"synthetic/{uuid4().hex}.pdf",
                   status="active", ingestion_status="completed", checksum_sha256="a" * 64)
    db.add(doc)
    db.flush()
    return company, doc


def test_fixed_publication_uses_verified_opt_ins_and_revocation_suspends_it():
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import AuditLog, User
    from app.models.park_aggregate import ParkAggregateConsent

    with TestClient(app) as client, SessionLocal() as db:
        admin, admin_org = _register(client)
        customer, customer_org = _register(client)
        operator, operator_org = _register(client)
        outsider, other_org = _register(client)
        admin_user = db.scalar(select(User).where(User.tenant_id == UUID(admin_org["tenant_id"])))
        admin_user.is_platform_admin = True
        tenant_id = UUID(customer_org["tenant_id"])
        synthetic_park(db, "e10-a")
        synthetic_park(db, "e10-b")
        synthetic_park(db, "e10-unverified", confirmed=False)
        pairs = [synthetic_member(db, tenant_id, index) for index in range(10)]
        wrong, wrong_doc = synthetic_member(db, tenant_id, 11, district="闵行区")
        db.commit()
        _enable(customer_org["tenant_id"], "park_aggregate_consent")
        for org in (operator_org, other_org):
            _enable(org["tenant_id"], "park_aggregate_operator")
        base = "/api/v1/park-aggregates"
        binding = {"operator_tenant_id": operator_org["tenant_id"]}
        assert client.post(f"{base}/admin/e10-a/bind", headers=customer, json=binding).status_code == 403
        assert client.post(f"{base}/admin/e10-unverified/bind", headers=admin, json=binding).status_code == 409
        assert client.post(f"{base}/admin/e10-a/bind", headers=admin, json=binding).status_code == 201
        assert client.post(f"{base}/admin/e10-b/bind", headers=admin, json={
            "operator_tenant_id": other_org["tenant_id"],
        }).status_code == 201

        def verification(company, document, host="e10-a"):
            return client.post(f"{base}/admin/{host}/verify/{company.id}", headers=admin, json={
                "document_id": str(document.id), "confirmed_registration": True,
            })

        own_first, doc_first = pairs[0]
        common_grant = {"days": 30, "confirmed": True}
        assert client.get(f"{base}/customer/{own_first.id}", headers=operator).status_code == 404
        assert client.post(f"{base}/customer/{own_first.id}/e10-a/grant", headers=customer, json=common_grant).status_code == 404
        assert verification(wrong, wrong_doc).status_code == 409
        assert verification(own_first, wrong_doc).status_code == 404
        for index, (company, doc) in enumerate(pairs):
            action = verification(company, doc)
            assert action.status_code == 201, action.text
            if index == 0:
                assert verification(company, doc, host="e10-b").status_code == 409
            response = client.post(f"{base}/customer/{company.id}/e10-a/grant", headers=customer, json=common_grant)
            assert response.status_code == 200, response.text
            if index == 8:
                assert client.post(f"{base}/admin/e10-a/publish", headers=admin).status_code == 409
        path = f"{base}/operator/e10-a"
        assert client.get(path, headers=outsider).status_code == 404
        assert client.get(f"{base}/operator/e10-b", headers=operator).status_code == 404
        assert client.get(path, headers=operator).json()["status"] == "awaiting_publication"
        result = client.post(f"{base}/admin/e10-a/publish", headers=admin)
        assert result.status_code == 200, result.text
        board = client.get(path, headers=operator)
        assert board.status_code == 200
        assert board.headers["Cache-Control"] == "no-store"
        assert board.json()["status"] == "released"
        bands = board.json()["bands"]
        assert bands["high_tech"] == "5–9" and bands["expires_90_days"] == "5–9"
        assert bands["specialized_sme"] is None and bands["funding_received"] is None
        assert not any(str(company.id) in board.text for company, _ in pairs)
        assert client.post(f"{base}/admin/e10-a/publish", headers=admin).status_code == 409

        compliance = db.scalar(select(ParkAggregateConsent).where(ParkAggregateConsent.company_id == own_first.id))
        saved_expiry = compliance.expires_at
        compliance.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
        expired = client.get(path, headers=operator).json()
        assert expired["status"] == "suspended" and expired["bands"] is None
        compliance.expires_at = saved_expiry
        doc_first.status = "archived"
        db.commit()
        assert client.get(path, headers=operator).json()["status"] == "suspended"
        doc_first.status = "active"
        db.commit()
        revoke = f"{base}/customer/{own_first.id}/e10-a/revoke"
        assert client.post(revoke, headers=outsider).status_code == 404
        for _ in range(2):
            assert client.post(revoke, headers=customer).status_code == 200
        result = client.get(path, headers=operator).json()
        assert result["status"] == "suspended" and result["bands"] is None
        assert client.post(f"{base}/admin/e10-a/publish", headers=admin).status_code == 409
        records = db.scalars(select(AuditLog).where(AuditLog.tenant_id == UUID(operator_org["tenant_id"]),
                                                    AuditLog.action == "park_aggregates.read")).all()
        assert records and all(set(item.details) == {"status"} for item in records)


def test_funding_metrics_keep_opportunity_approval_and_receipt_separate():
    from uuid import UUID

    from fastapi.testclient import TestClient
    from test_qualification_checkup import _enable, _register
    from test_rd_statement import statement_document, statement_fixture

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import FundingPipelineItem, Opportunity
    from app.services.funding import pipeline
    from app.services.park_registry.aggregates import metric_set

    with TestClient(app) as client, SessionLocal() as db:
        _, org = _register(client)
        tenant_id = UUID(org["tenant_id"])
        _enable(org["tenant_id"], pipeline.FLAG)
        company, _ = synthetic_member(db, tenant_id, 100)
        application, _, policy = statement_fixture(db, {"id": str(company.id), "tenant_id": str(tenant_id)})
        opportunity = db.get(Opportunity, application.opportunity_id)
        profile = pipeline.published_profile(db, company)
        assert profile is not None
        # Flush seeded policy evidence so it can be retrieved by the metric.
        db.flush()
        metrics = metric_set(db, company, profile, pipeline.today())
        assert "funding_opportunity" in metrics
        assert "funding_approved" not in metrics and "funding_received" not in metrics
        approval = statement_document(db, application, "合成获批证明", 0)
        payment = statement_document(db, application, "合成到账证明", 0)
        item = FundingPipelineItem(
            tenant_id=tenant_id, company_id=company.id, policy_id=policy.id,
            policy_version_id=opportunity.policy_version_id, opportunity_id=opportunity.id,
            application_id=application.id, stage="received", origin="manual",
            approved_amount=100, received_amount=50, approved_document_id=approval.id,
            received_document_id=payment.id, approved_digest=approval.checksum_sha256,
            received_digest=payment.checksum_sha256,
        )
        db.add(item)
        db.flush()
        assert {"funding_opportunity", "funding_approved", "funding_received"} <= metric_set(
            db, company, profile, pipeline.today(),
        )
        payment.status = "archived"
        policy.status = "archived"
        db.flush()
        metrics = metric_set(db, company, profile, pipeline.today())
        assert "funding_approved" in metrics
        assert "funding_opportunity" not in metrics and "funding_received" not in metrics
        approval.status = "archived"
        db.flush()
        assert "funding_approved" not in metric_set(db, company, profile, pipeline.today())
