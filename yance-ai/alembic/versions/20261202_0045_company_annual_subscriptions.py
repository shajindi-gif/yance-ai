"""Company annual subscriptions and feature gates, preserving legacy purchases."""

import uuid

import sqlalchemy as sa

from alembic import op

revision = "20261202_0045"
down_revision = "20261129_0044"
branch_labels = None
depends_on = None

SKUS = (
    ("qualification_tracking", "资质陪跑", "QUALIFICATION_TRACKING_ANNUAL", 2980),
    ("growth", "成长版", "GROWTH_ANNUAL", 9800),
)
E0_FLAG = "annual_company_subscriptions"


def _key(name):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"https://yance.ai/billing/20261202/{name}")


def upgrade():
    op.add_column("orders", sa.Column("subscription_price_version_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_orders_subscription_price", "orders", "price_versions",
        ["subscription_price_version_id"], ["id"], ondelete="RESTRICT",
    )
    op.add_column("subscriptions", sa.Column("company_id", sa.Uuid(), nullable=True))
    op.add_column("subscriptions", sa.Column("order_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_subscriptions_company", "subscriptions", "companies", ["company_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_foreign_key(
        "fk_subscriptions_order", "subscriptions", "orders", ["order_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_unique_constraint("uq_subscriptions_order_id", "subscriptions", ["order_id"])
    op.create_index("ix_subscriptions_company_id", "subscriptions", ["company_id"])
    op.add_column("entitlements", sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("entitlements", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    bind = op.get_bind()
    bind.execute(sa.text("""
        INSERT INTO feature_flags (id, key, description, enabled_by_default, status, created_at, updated_at)
        VALUES (:id, :key, '企业年付试点', false, 'active', now(), now())
    """), {"id": _key(E0_FLAG), "key": E0_FLAG})
    for code, name, sku, amount in SKUS:
        bind.execute(sa.text("""
            INSERT INTO plans (id, code, name, description, tier, status, sales_motion,
                               limits_json, features_json, created_at, updated_at)
            VALUES (:id, :code, :name, '内部试点草案', 100, 'draft', 'pilot', '{}', '[]', now(), now())
        """), {"id": _key(code), "code": code, "name": name})
        bind.execute(sa.text("""
            INSERT INTO price_versions (id, plan_id, version, currency, unit_amount, billing_interval,
                                        status, effective_at, created_at, updated_at)
            VALUES (:id, :plan, 1, 'CNY', :amount, 'year', 'draft', now(), now(), now())
        """), {"id": _key(code + ":price"), "plan": _key(code), "amount": amount})
        bind.execute(sa.text("""
            INSERT INTO products (id, code, name, description, product_type, price, entitlement_type,
                                  active, sort_order, created_at, updated_at)
            VALUES (:id, :sku, :name, '企业年付试点', 'subscription', 0, 'company_subscription',
                    false, 100, now(), now())
        """), {"id": _key(sku), "sku": sku, "name": name})


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT EXISTS (SELECT FROM orders WHERE subscription_price_version_id IS NOT NULL)")):
        raise RuntimeError("Annual order history exists; roll back the application with E0 disabled.")
    bind.execute(sa.text("DELETE FROM feature_flags WHERE id=:id"), {"id": _key(E0_FLAG)})
    for code, _, sku, _ in SKUS:
        bind.execute(sa.text("DELETE FROM products WHERE id=:id"), {"id": _key(sku)})
        bind.execute(sa.text("DELETE FROM price_versions WHERE id=:id"), {"id": _key(code + ":price")})
        bind.execute(sa.text("DELETE FROM plans WHERE id=:id"), {"id": _key(code)})
    op.drop_column("entitlements", "expires_at")
    op.drop_column("entitlements", "starts_at")
    op.drop_index("ix_subscriptions_company_id", table_name="subscriptions")
    op.drop_constraint("uq_subscriptions_order_id", "subscriptions", type_="unique")
    op.drop_constraint("fk_subscriptions_order", "subscriptions", type_="foreignkey")
    op.drop_constraint("fk_subscriptions_company", "subscriptions", type_="foreignkey")
    op.drop_column("subscriptions", "order_id")
    op.drop_column("subscriptions", "company_id")
    op.drop_constraint("fk_orders_subscription_price", "orders", type_="foreignkey")
    op.drop_column("orders", "subscription_price_version_id")
