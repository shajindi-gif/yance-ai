"""Company IP assets, linked products and a default-off feature flag."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "20261202_0048"
down_revision = "20261202_0047"
branch_labels = None
depends_on = None

FLAG_ID = "f04234b4-09ec-4f47-8cb6-4671fd687ce9"


def owned_columns():
    return (
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade():
    op.create_table(
        "ip_assets",
        *owned_columns(),
        sa.Column("company_id", UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("number", sa.String(100), nullable=False),
        sa.Column("number_key", sa.String(100), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("acquisition", sa.String(20)),
        sa.Column("filed_on", sa.Date()),
        sa.Column("granted_on", sa.Date()),
        sa.Column("expires_on", sa.Date()),
        sa.Column("next_fee_due_on", sa.Date()),
        sa.Column("source_document_id", UUID(as_uuid=True)),
        sa.Column("source_checksum", sa.String(64)),
        sa.Column("updated_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.UniqueConstraint("company_id", "kind", "number_key", name="uq_ip_assets_number"),
    )
    op.create_table(
        "ip_product_links",
        *owned_columns(),
        sa.Column("asset_id", UUID(as_uuid=True), sa.ForeignKey("ip_assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_name", sa.String(240), nullable=False),
        sa.UniqueConstraint("asset_id", "product_name", name="uq_ip_product_link"),
    )
    for table, keys in (("ip_assets", ("company_id", "tenant_id")), ("ip_product_links", ("asset_id", "tenant_id"))):
        for key in keys:
            op.create_index(f"ix_{table}_{key}", table, [key])
    op.create_index("ix_ip_assets_fee_date", "ip_assets", ["next_fee_due_on"])
    op.create_index("ix_ip_assets_expiry_date", "ip_assets", ["expires_on"])
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','ip_register','企业知识产权台账试点',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM ip_assets)")):
        raise RuntimeError("IP register history exists; retain the schema and disable the pilot.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
    op.drop_table("ip_product_links")
    op.drop_table("ip_assets")
