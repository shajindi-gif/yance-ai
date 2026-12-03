"""Scoped funding pipeline and default-off switch."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "20261202_0050"
down_revision = "20261202_0049"
branch_labels = None
depends_on = None
FLAG_ID = "3088c0b3-9252-43f1-8980-fa7460b24226"
TABLE = "funding_pipeline_items"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("policy_id", UUID(as_uuid=True), sa.ForeignKey("policies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("policy_version_id", UUID(as_uuid=True), sa.ForeignKey("policy_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("opportunity_id", UUID(as_uuid=True), sa.ForeignKey("opportunities.id", ondelete="SET NULL")),
        sa.Column("application_id", UUID(as_uuid=True), sa.ForeignKey("applications.id", ondelete="SET NULL")),
        sa.Column("stage", sa.String(20), nullable=False),
        sa.Column("stage_dates", sa.JSON(), nullable=False),
        sa.Column("origin", sa.String(20), nullable=False),
        sa.Column("trigger_key", sa.String(80)),
        sa.Column("evidence_json", sa.JSON(), nullable=False),
        sa.Column("amount_text", sa.Text()),
        sa.Column("amount_min", sa.Numeric(16, 2)),
        sa.Column("amount_max", sa.Numeric(16, 2)),
        sa.Column("deadline", sa.DateTime(timezone=True)),
        sa.Column("approved_amount", sa.Numeric(16, 2)),
        sa.Column("received_amount", sa.Numeric(16, 2)),
        sa.Column("approved_document_id", UUID(as_uuid=True)),
        sa.Column("received_document_id", UUID(as_uuid=True)),
        sa.Column("approved_digest", sa.String(64)),
        sa.Column("received_digest", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "policy_version_id", name="uq_funding_pipeline_version"),
        sa.UniqueConstraint("application_id", name="uq_funding_pipeline_application"),
        sa.CheckConstraint("(approved_amount IS NULL OR approved_amount >= 0) AND "
                           "(received_amount IS NULL OR (approved_amount IS NOT NULL AND received_amount >= 0 "
                           "AND received_amount <= approved_amount))", name="ck_funding_pipeline_amounts"),
    )
    for field in ("tenant_id", "company_id"):
        op.create_index(f"ix_{TABLE}_{field}", TABLE, [field])
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','funding_pipeline','资质奖补联动及资金管线试点',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT FROM {TABLE})")):
        raise RuntimeError("Funding pipeline history exists; retain the schema and disable the pilot.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
    op.drop_table(TABLE)
