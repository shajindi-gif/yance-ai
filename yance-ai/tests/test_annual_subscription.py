import os
from datetime import UTC, datetime

import pytest

from app.services.billing.plan_features import annual_period_end


def test_annual_period_handles_leap_day():
    assert annual_period_end(datetime(2024, 2, 29, 13, tzinfo=UTC)) == datetime(
        2025, 2, 28, 13, tzinfo=UTC
    )


@pytest.mark.skipif(os.getenv("APP_ENV") != "test", reason="isolated PostgreSQL required")

def test_annual_checkout_settlement_expiry_refund_and_tenant_scope():
    import uuid
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from app.core.db import SessionLocal
    from app.main import app
    from app.models.models import (
        Company,
        Entitlement,
        FeatureFlag,
        Notification,
        Order,
        Payment,
        Plan,
        PriceVersion,
        Product,
        Refund,
        Subscription,
        TenantFeatureFlag,
        User,
    )
    from app.services.analytics.subscription_metrics import subscription_metrics
    from app.services.billing.plan_features import (
        E0_FLAG,
        scan_subscription_renewals,
        tracking_company_scopes,
    )
    from app.services.payments.refunds import complete_refund
    from app.services.payments.settlement import settle_payment

    def register(client, suffix):
        reply = client.post("/api/v1/auth/register", json={
            "company_name": f"合成年付企业-{suffix}", "owner_email": f"annual-{suffix}@example.com",
            "owner_name": "合成测试用户", "owner_password": "synthetic-password-123",
            "agreed_terms_version": "test-terms",
        })
        assert reply.status_code == 201, reply.text
        headers = {"Authorization": "Bearer " + reply.json()["access_token"]}
        company = client.get("/api/v1/companies", headers=headers).json()[0]
        return headers, uuid.UUID(company["id"]), uuid.UUID(company["tenant_id"])

    def order_for(client, headers, company_id, request_id=None):
        return client.post("/api/v1/billing/annual/orders", headers=headers, json={
            "company_id": str(company_id), "request_id": str(request_id or uuid.uuid4()),
        })

    def pay(db, order, *, suffix, moment, amount):
        p = Payment(tenant_id=order.tenant_id, order_id=order.id, provider="alipay",
                    provider_trade_no=order.order_no, amount=order.amount, currency=order.currency, status="created")
        db.add(p)
        db.flush()
        kwargs = dict(payment=p, provider_event_id=f"synthetic-{order.id}-{suffix}", event_type="TRADE_SUCCESS",
                      paid_amount=amount, currency="CNY", payload=b"synthetic", paid_at=moment)
        return p, kwargs, settle_payment(db, **kwargs)

    with TestClient(app) as client:
        headers, company_id, tenant_id = register(client, uuid.uuid4().hex[:10])
        operator_headers, foreign_company_id, foreign_tenant_id = register(client, uuid.uuid4().hex[:10])
        assert order_for(client, headers, company_id).status_code == 404
        with SessionLocal() as db:
            flag = db.scalar(select(FeatureFlag).where(FeatureFlag.key == E0_FLAG))
            db.add_all([
                TenantFeatureFlag(tenant_id=tenant, feature_flag_id=flag.id, enabled=True)
                for tenant in (tenant_id, foreign_tenant_id)
            ])
            sister = Company(tenant_id=tenant_id, name="同租户未购买的合成企业", metadata_json={})
            db.add(sister)
            db.commit()
            sister_id = sister.id
            plan = db.scalar(select(Plan).where(Plan.code == "qualification_tracking"))
            price = db.scalar(select(PriceVersion).where(PriceVersion.plan_id == plan.id))
            product = db.scalar(select(Product).where(Product.code == "QUALIFICATION_TRACKING_ANNUAL"))
            assert price.status == "draft" and not product.active
            assert not db.scalar(select(User.is_platform_admin).where(User.tenant_id == foreign_tenant_id))
            operator = db.scalar(select(User).where(User.tenant_id == foreign_tenant_id))
            operator.is_platform_admin = True
            price_id = str(price.id)
            db.commit()

        try:
            assert order_for(client, headers, foreign_company_id).status_code == 404
            assert client.get("/api/v1/admin/subscription-metrics", headers=headers).status_code == 403
            sale = {"price_version_id": price_id, "enabled": True}
            assert client.put("/api/v1/admin/annual-offer", headers=headers, json=sale).status_code == 403
            assert order_for(client, headers, company_id).status_code == 409
            assert client.put("/api/v1/admin/annual-offer", headers=operator_headers, json=sale).status_code == 200
            public_catalog = client.get("/api/v1/billing/plans").json()
            assert "qualification_tracking" not in {x["code"] for x in public_catalog["items"]}
            request_id = uuid.uuid4()
            opened = order_for(client, headers, company_id, request_id)
            assert opened.status_code == 201, opened.text
            key = uuid.UUID(opened.json()["id"])
            assert opened.json()["amount"] == 2980
            assert order_for(client, headers, company_id, request_id).json()["id"] == str(key)
            assert order_for(client, headers, sister_id, request_id).status_code == 409
            assert order_for(client, headers, company_id).status_code == 409
            pending = client.get("/api/v1/billing/annual", headers=headers).json()
            assert [row["id"] for row in pending["open_orders"]] == [str(key)]
            assert str(foreign_company_id) not in str(pending)

            moment = datetime.now(UTC)
            with SessionLocal() as db:
                order = db.get(Order, key)
                payment, kwargs, rejection = pay(db, order, suffix="wrong", moment=moment, amount=1)
                assert rejection.error_code == "amount_mismatch"
                assert not tracking_company_scopes(db, moment)
                kwargs.update(provider_event_id=f"synthetic-{key}-right", paid_amount=2980)
                payment_id = payment.id
                callback = {name: value for name, value in kwargs.items() if name != "payment"}

                def repeat_callback(_):
                    with SessionLocal() as competing:
                        return settle_payment(competing, payment=competing.get(Payment, payment_id), **callback)

                with ThreadPoolExecutor(max_workers=2) as pool:
                    receipts = list(pool.map(repeat_callback, range(2)))
                assert all(item.accepted for item in receipts)
                assert sum(item.replayed for item in receipts) == 1
                db.expire_all()
                assert db.scalar(select(func.count(Entitlement.id)).where(Entitlement.order_id == key)) == 1
                first = db.scalar(select(Subscription).where(Subscription.order_id == key))
                end = first.current_period_end
                assert tracking_company_scopes(db, moment) == {(tenant_id, company_id)}
                assert (tenant_id, sister_id) not in tracking_company_scopes(db, moment)
                assert not tracking_company_scopes(db, end)
                assert scan_subscription_renewals(db, now=end - timedelta(days=7)) == 1
                assert scan_subscription_renewals(db, now=end - timedelta(days=7)) == 0
                assert db.scalar(select(Notification).where(Notification.kind == "subscription_renewal")).entity_id == str(company_id)
                metrics = subscription_metrics(db, now=moment)
                assert int(float(metrics["arr_by_currency"]["CNY"])) >= 2980
                assert metrics["managed_companies_confirmed_facts_only"] == 0
                admin_metrics = client.get("/api/v1/admin/subscription-metrics", headers=operator_headers)
                assert admin_metrics.status_code == 200
                assert admin_metrics.json()["active_paid_companies"] >= 1

            renewed = order_for(client, headers, company_id)
            assert renewed.status_code == 201, renewed.text
            renewed_id = uuid.UUID(renewed.json()["id"])
            with SessionLocal() as db:
                renewal = db.get(Order, renewed_id)
                payment, _, result = pay(db, renewal, suffix="renewed", moment=end + timedelta(days=2), amount=2980)
                assert result.accepted
                assert not tracking_company_scopes(db, end)
                assert tracking_company_scopes(db, end + timedelta(days=2)) == {(tenant_id, company_id)}
                refund = Refund(tenant_id=tenant_id, order_id=renewed_id, payment_id=payment.id,
                                idempotency_key=str(uuid.uuid4()), provider="alipay",
                                provider_refund_no=uuid.uuid4().hex, reason="合成退款", currency="CNY", amount=2980)
                db.add(refund)
                db.commit()
                complete_refund(db, refund, provider_id="synthetic-refund", amount=2980, currency="CNY", payload=b"synthetic")
                assert not tracking_company_scopes(db, end + timedelta(days=2))
                assert tracking_company_scopes(db, moment) == {(tenant_id, company_id)}
        finally:
            with SessionLocal() as db:
                plan = db.scalar(select(Plan).where(Plan.code == "qualification_tracking"))
                price = db.scalar(select(PriceVersion).where(PriceVersion.plan_id == plan.id))
                product = db.scalar(select(Product).where(Product.code == "QUALIFICATION_TRACKING_ANNUAL"))
                plan.status = price.status = "draft"
                product.active = False
                db.commit()
