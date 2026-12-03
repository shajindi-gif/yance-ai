"""Test synthetic client/agency grant boundaries in isolated PostgreSQL."""


def test_delegation_context_defaults_off():
    from fastapi.testclient import TestClient
    from test_qualification_checkup import _register

    from app.main import app

    with TestClient(app) as client:
        owner, _ = _register(client)
        result = client.get("/api/v1/agency-delegations/context", headers=owner)
    assert result.status_code == 200
    assert result.json() == {"can_grant": False, "can_receive": False, "can_manage": False, "recipient_id": None}


def test_delegation_never_grants_tenant_membership_and_revokes_old_links():
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.agency import AgencyDelegation
    from app.models.models import (
        Application,
        ApplicationRequirement,
        AuditLog,
        Company,
        Membership,
        Tenant,
        UserRole,
    )

    with TestClient(app) as client, SessionLocal() as db:
        client_a, company_a = _register(client)
        client_b, company_b = _register(client)
        agency_a, own_a = _register(client)
        agency_b, own_b = _register(client)
        for company in (company_a, company_b):
            _enable(company["tenant_id"], "agency_delegation")
        for company in (own_a, own_b):
            _enable(company["tenant_id"], "agency_receiver")
        aid, bid = UUID(own_a["tenant_id"]), UUID(own_b["tenant_id"])
        a_owner, b_owner = UUID(company_a["tenant_id"]), UUID(company_b["tenant_id"])
        a_company = UUID(company_a["id"])
        sibling = Company(tenant_id=a_owner, name="合成姊妹企业")
        db.add(sibling)
        db.flush()
        first = Application(tenant_id=a_owner, company_id=a_company, title="合成敏感项目标题", status="review")
        second = Application(tenant_id=a_owner, company_id=sibling.id, title="合成姊妹企业项目", status="submitted")
        db.add_all([first, second])
        db.flush()
        db.add(ApplicationRequirement(tenant_id=a_owner, application_id=first.id, title="合成原始证明", status="missing"))
        db.commit()
        base = "/api/v1/agency-delegations"
        target = f"{base}/outgoing/{a_company}"
        settings = client.get(f"{base}/context", headers=agency_a).json()
        assert settings["can_receive"] and settings["recipient_id"] == str(aid)
        official = client.get(f"{base}/recipient/{aid}", headers=client_a).json()
        assert official["id"] == str(aid)
        now = datetime.now(UTC)
        request = {"agency_id": str(aid), "recipient_name": official["name"],
                   "expires_at": (now + timedelta(days=15)).isoformat(), "confirmed": True}
        assert client.post(target, headers=client_b, json=request).status_code == 404
        assert client.post(target, headers=client_a, json={**request, "recipient_name": "合成错名"}).status_code == 409
        assert client.post(target, headers=client_a, json={**request, "expires_at": now.isoformat()}).status_code == 422
        assert client.post(target, headers=client_a, json={**request, "scope": "all"}).status_code == 422
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.post(target, headers=client_a, json=request), range(2)))
        assert sorted(result.status_code for result in responses) == [201, 409]
        first_grant = next(result.json() for result in responses if result.status_code == 201)
        grant_id = first_grant["id"]
        detail = f"{base}/incoming/{grant_id}"
        assert client.get(detail, headers=agency_b).status_code == 404
        assert client.get(detail, headers=client_a).status_code == 404
        assert client.get(f"/api/v1/companies/{a_company}", headers=agency_a).status_code == 404
        assert client.get(f"/api/v1/applications/{first.id}", headers=agency_a).status_code == 404
        listing = client.get(f"{base}/incoming", headers=agency_a)
        assert [item["company_id"] for item in listing.json()["items"]] == [str(a_company)]
        response = client.get(detail, headers=agency_a)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["summary"] == {
            "profile_published": False, "profile_completeness": None, "project_total": 1,
            "project_in_review": 1, "project_submitted": 0, "pending_requirements": 1,
        }
        assert "合成敏感" not in response.text and "合成原始证明" not in response.text

        membership = db.scalar(select(Membership).where(Membership.tenant_id == aid))
        membership.role = UserRole.viewer
        db.commit()
        assert client.get(detail, headers=agency_a).status_code == 404
        membership.role = UserRole.member
        db.commit()
        assert client.get(detail, headers=agency_a).status_code == 200
        assert client.get(f"{base}/context", headers=agency_a).json()["recipient_id"] is None
        membership.role = UserRole.owner
        db.commit()

        peer_b = db.get(Tenant, bid)
        other = client.post(f"{base}/outgoing/{company_b['id']}", headers=client_b, json={
            **request, "agency_id": str(bid), "recipient_name": peer_b.name,
        })
        assert other.status_code == 201
        assert client.get(f"{base}/incoming/{other.json()['id']}", headers=agency_a).status_code == 404
        revocation = f"{target}/{grant_id}/revoke"
        assert client.post(revocation, headers=agency_a).status_code == 404
        assert client.post(f"{base}/outgoing/{sibling.id}/{grant_id}/revoke", headers=client_a).status_code == 404
        for _ in range(2):
            assert client.post(revocation, headers=client_a).status_code == 200
        assert client.get(detail, headers=agency_a).status_code == 404
        assert client.get(f"{base}/incoming", headers=agency_a).json()["items"] == []
        renewal = client.post(target, headers=client_a, json=request)
        assert renewal.status_code == 201 and renewal.json()["id"] != grant_id
        assert client.get(detail, headers=agency_a).status_code == 404

        grant = db.get(AgencyDelegation, UUID(renewal.json()["id"]))
        grant.expires_at = now - timedelta(seconds=1)
        db.commit()
        assert client.get(f"{base}/incoming/{grant.id}", headers=agency_a).status_code == 404
        assert client.get(f"{base}/incoming", headers=agency_a).json()["items"] == []
        assert {row["status"] for row in client.get(target, headers=client_a).json()["items"]} == {"expired", "revoked"}
        logs = db.scalars(select(AuditLog).where(AuditLog.resource_id == grant_id)).all()
        assert {(row.tenant_id, row.action.rsplit(".", 1)[-1]) for row in logs} == {
            (tenant, action) for tenant in (a_owner, aid) for action in ("granted", "read", "revoked")
        }
        assert sum(row.action.endswith(".revoked") for row in logs) == 2
        assert b_owner not in {row.tenant_id for row in logs}


def test_both_flags_are_required_and_api_key_cannot_read():
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_qualification_checkup import _enable, _register

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import FeatureFlag, Membership, TenantFeatureFlag
    from app.services.enterprise.api_keys import create_api_key

    with TestClient(app) as client, SessionLocal() as db:
        customer, company = _register(client)
        receiver, agency = _register(client)
        _enable(company["tenant_id"], "agency_delegation")
        base = "/api/v1/agency-delegations"
        agency_id, customer_id = UUID(agency["tenant_id"]), UUID(company["tenant_id"])
        assert client.get(f"{base}/recipient/{agency_id}", headers=customer).status_code == 404
        _enable(agency["tenant_id"], "agency_receiver")
        identity = client.get(f"{base}/recipient/{agency_id}", headers=customer).json()
        target = f"{base}/outgoing/{company['id']}"
        response = client.post(target, headers=customer, json={
            "agency_id": str(agency_id), "recipient_name": identity["name"], "confirmed": True,
            "expires_at": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
        })
        assert response.status_code == 201
        grant_id = response.json()["id"]
        path = f"{base}/incoming/{grant_id}"
        member = db.scalar(select(Membership).where(Membership.tenant_id == agency_id))
        _, key = create_api_key(db, tenant_id=agency_id, user_id=member.user_id, name="合成验证", scopes=["read"])
        db.commit()
        assert client.get(path, headers={"X-API-Key": key}).status_code == 403
        assert client.get(path, headers=receiver).status_code == 200
        for flag_key, owner in (("agency_receiver", agency_id), ("agency_delegation", customer_id)):
            override = db.scalar(select(TenantFeatureFlag).join(
                FeatureFlag, FeatureFlag.id == TenantFeatureFlag.feature_flag_id,
            ).where(TenantFeatureFlag.tenant_id == owner, FeatureFlag.key == flag_key))
            override.enabled = False
            db.commit()
            assert client.get(path, headers=receiver).status_code == 404
            assert client.get(target, headers=customer).json()["items"][0]["status"] == "paused"
            ctx = client.get(f"{base}/context", headers=customer).json()
            assert ctx["can_manage"]
            if flag_key == "agency_delegation":
                assert not ctx["can_grant"]
                assert client.post(f"{target}/{grant_id}/revoke", headers=customer).status_code == 200
            override.enabled = True
            db.commit()
        assert client.get(path, headers=receiver).status_code == 404
