def test_evaluation_is_aggregate_only_and_suppresses_one_sided_samples():
    from app.services.applications.outcomes import evaluation_cells

    group = ("2026-Q4", "public-policy-version", "POTENTIALLY_ELIGIBLE")
    assert evaluation_cells({group: (5, 4)}) == []
    assert evaluation_cells({group: (0, 20)}) == []
    assert evaluation_cells({group: (5, 6)}) == [
        {"quarter": "2026-Q4", "policy_version": "public-policy-version",
         "prediction": "POTENTIALLY_ELIGIBLE", "approved": 5, "not_approved": 6},
    ]


def outcome_fixture(db, customer, index, *, policy=None, version=None, company=None, proof=None):
    import hashlib
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    from test_park_aggregates import synthetic_member

    from app.models.models import Application, EligibilityResult, Opportunity, Policy, PolicyVersion
    from app.services.funding.pipeline import published_profile

    tenant_id = UUID(customer["tenant_id"])
    if company is None:
        company, proof = synthetic_member(db, tenant_id, index + 1000)
    if not version:
        text = "合成的公开申报政策固定版本。"
        policy = Policy(title="合成公开政策", level="national", status="published", content=text)
        db.add(policy)
        db.flush()
        version = PolicyVersion(policy_id=policy.id, version=1, title=policy.title, content=text,
                                content_sha256=hashlib.sha256(text.encode()).hexdigest(), status="published")
        db.add(version)
        db.flush()
    profile = published_profile(db, company)
    opportunity = Opportunity(tenant_id=tenant_id, company_id=company.id, title=policy.title,
                              policy_id=policy.id, policy_version_id=version.id, profile_version_id=profile.id)
    db.add(opportunity)
    db.flush()
    application = Application(tenant_id=tenant_id, company_id=company.id, opportunity_id=opportunity.id,
                              title="合成敏感企业项目标题", status="submitted")
    db.add(application)
    db.add(EligibilityResult(
        tenant_id=tenant_id, opportunity_id=opportunity.id, policy_version_id=version.id,
        profile_version_id=profile.id, status="POTENTIALLY_ELIGIBLE", summary="合成判断",
        verified_at=datetime.now(UTC) - timedelta(days=14),
    ))
    db.flush()
    return application, company, proof, policy, version


def test_result_is_private_versioned_and_idempotent():
    from concurrent.futures import ThreadPoolExecutor
    from uuid import UUID, uuid4

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register
    from test_rd_statement import statement_document

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import FundingPipelineItem, Membership, UserRole
    from app.services.funding.pipeline import today

    with TestClient(app) as client, SessionLocal() as db:
        customer, org = _register(client)
        outsider, other = _register(client)
        application, _, proof, policy, version = outcome_fixture(db, org, 100)
        _, _, foreign_doc, _, _ = outcome_fixture(db, other, 101, policy=policy, version=version)
        db.commit()
        path = f"/api/v1/applications/{application.id}/outcome"
        assert client.get(path, headers=customer).status_code == 404
        for enabled in (org, other):
            _enable(enabled["tenant_id"], "application_outcomes")
        payload = {"expected_revision": 0, "result": "approved", "policy_version_id": str(version.id),
                   "decided_on": today().isoformat(), "proof_id": str(proof.id), "note": "合成客户私密备注"}
        assert client.get(path, headers=outsider).status_code == 404
        assert client.put(path, headers=outsider, json=payload).status_code == 404
        assert client.put(path, headers=customer, json={**payload, "policy_version_id": str(uuid4())}).status_code == 409
        assert client.put(path, headers=customer, json={**payload, "proof_id": str(foreign_doc.id)}).status_code == 404
        assert client.put(path, headers=customer, json={**payload, "amount": 100}).status_code == 422
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.put(path, headers=customer, json=payload), range(2)))
        assert all(response.status_code == 200 for response in responses)
        row = responses[0].json()
        assert row["id"] == responses[1].json()["id"] and row["amount"] is None
        assert row["evaluation_allowed"] is False
        changed = {**payload, "expected_revision": 1, "amount": "100.20", "change_reason": "合成补记金额"}
        assert client.put(path, headers=customer, json={**changed, "change_reason": ""}).status_code == 422
        second = client.put(path, headers=customer, json=changed)
        assert second.status_code == 200 and second.json()["revision"] == 2
        assert second.json()["amount"] == "100.20"
        assert client.put(path, headers=customer, json={**changed, "amount": "25"}).status_code == 409
        assert client.put(f"{path}/evaluation-consent", headers=customer, json={"revision": 1, "allowed": True}).status_code == 409
        got = client.get(path, headers=customer)
        assert got.headers["Cache-Control"] == "no-store" and len(got.json()["history"]) == 2
        assert got.json()["confirmed_received_amount"] is None
        _enable(org["tenant_id"], "funding_pipeline")
        receipt = statement_document(db, application, "合成到账凭证，已核对", 0)
        db.add(FundingPipelineItem(tenant_id=application.tenant_id, company_id=application.company_id,
                                  policy_id=policy.id, policy_version_id=version.id, application_id=application.id,
                                  stage="received", origin="manual", approved_amount=100, received_amount=50,
                                  approved_document_id=proof.id, approved_digest=proof.checksum_sha256,
                                  received_document_id=receipt.id, received_digest=receipt.checksum_sha256))
        db.commit()
        assert client.get(path, headers=customer).json()["confirmed_received_amount"] == "50.00"
        receipt.status = "archived"
        db.commit()
        assert client.get(path, headers=customer).json()["confirmed_received_amount"] is None
        member = db.scalar(select(Membership).where(Membership.tenant_id == UUID(org["tenant_id"])))
        member.role = UserRole.member
        db.commit()
        assert client.get(path, headers=customer).status_code == 403
        assert client.put(path, headers=customer, json=changed).status_code == 403


def test_evaluation_candidate_is_aggregate_quarantined_and_withdrawn():
    import json
    from uuid import UUID

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import EvalCase, EvalDataset, EvalDatasetVersion, User
    from app.services.applications.outcomes import DATASET, REVIEW
    from app.services.funding.pipeline import today

    with TestClient(app) as client, SessionLocal() as db:
        owner, org = _register(client)
        admin, admin_org = _register(client)
        db.scalar(select(User).where(User.tenant_id == UUID(admin_org["tenant_id"]))).is_platform_admin = True
        first = outcome_fixture(db, org, 0)
        policy, version = first[3:]
        rows = [first, *(outcome_fixture(db, org, index, policy=policy, version=version) for index in range(1, 11))]
        rows.append(outcome_fixture(db, org, 12, policy=policy, version=version, company=first[1], proof=first[2]))
        db.commit()
        _enable(org["tenant_id"], "application_outcomes")
        endpoint = "/api/v1/admin/application-outcomes"
        private = []
        for index, (application, _, doc, _, _) in enumerate(rows):
            path = f"/api/v1/applications/{application.id}/outcome"
            result = client.put(path, headers=owner, json={
                "expected_revision": 0, "result": "approved" if index < 5 or index >= 10 else "not_approved",
                "policy_version_id": str(version.id), "decided_on": today().isoformat(), "proof_id": str(doc.id),
                "note": "合成企业名、账号和备注都不能进入数据集",
            })
            assert result.status_code == 200, result.text
            target = f"{endpoint}/{result.json()['id']}/review"
            allow = {"revision": 1, "allowed": True}
            if index == 10:
                assert client.post(target, headers=admin, json={"confirmed_against_proof": True}).status_code == 409
                continue
            assert client.put(f"{path}/evaluation-consent", headers=owner, json=allow).status_code == 200
            assert client.post(target, headers=owner, json={"confirmed_against_proof": True}).status_code == 403
            response = client.post(target, headers=admin, json={"confirmed_against_proof": True})
            assert response.status_code == 200, response.text
            private.append((path, target))
        built = client.post(f"{endpoint}/rebuild", headers=admin)
        assert built.status_code == 200 and built.json()["cells"] == 1
        built_version = built.json()["version"]
        dataset = db.scalar(select(EvalDataset).where(EvalDataset.key == DATASET))
        stored = db.scalar(select(EvalDatasetVersion).where(EvalDatasetVersion.version == built_version))
        case = db.scalar(select(EvalCase).where(EvalCase.dataset_version_id == stored.id))
        assert dataset.status == "quarantined" and stored.review_status == REVIEW
        assert case.ground_truth_json == {"approved": 5, "not_approved": 5}
        assert set(case.input_json) == {"quarter", "policy_version", "prediction"}
        assert case.expected_evidence_json == []
        safe = json.dumps([stored.card_json, case.input_json, case.ground_truth_json], ensure_ascii=False)
        for application, company, doc, _, _ in rows:
            assert str(application.id) not in safe and str(company.id) not in safe and str(doc.id) not in safe
        assert "账号和备注" not in safe
        assert client.post(f"{endpoint}/rebuild", headers=admin).json()["status"] == "unchanged"
        assert client.post("/api/v1/admin/evals/runs", headers=admin, json={"eval_type": dataset.eval_type}).status_code == 422

        path, target = private[5]
        consent_url = f"{path}/evaluation-consent"
        assert client.put(consent_url, headers=owner, json={"revision": 1, "allowed": False}).status_code == 200
        db.refresh(stored)
        assert stored.review_status == "withdrawn"
        assert client.post(f"{endpoint}/rebuild", headers=admin).json()["status"] == "insufficient"
        assert client.put(consent_url, headers=owner, json={"revision": 1, "allowed": True}).status_code == 200
        assert client.post(f"{endpoint}/rebuild", headers=admin).json()["status"] == "insufficient"
        assert client.post(target, headers=admin, json={"confirmed_against_proof": True}).status_code == 200
        replacement = client.post(f"{endpoint}/rebuild", headers=admin).json()
        assert replacement["status"] == "created" and replacement["version"] != built_version
        assert case.ground_truth_json == {"approved": 5, "not_approved": 5}
