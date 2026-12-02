"""Company qualification evidence and default-off pilot."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "20261202_0047"
down_revision = "20261202_0046"
branch_labels = None
depends_on = None

FLAG_ID = "d673a70b-1b80-4cc0-ab81-50c2b735efa4"
TABLE = "qualification_evidence_links"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("qualification_key", sa.String(60), nullable=False),
        sa.Column("criterion_key", sa.String(60), nullable=False),
        sa.Column("reference_kind", sa.String(16), nullable=False),
        sa.Column("reference_id", UUID(as_uuid=True), nullable=False),
        sa.Column("source_document_id", UUID(as_uuid=True)),
        sa.Column("source_sha256", sa.String(64)),
        sa.Column("text_sha256", sa.String(64)),
        sa.Column("candidate_id", UUID(as_uuid=True)),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("valid_until", sa.Date()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("confirmed_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "company_id", "qualification_key", "criterion_key",
                            "reference_kind", "reference_id", name="uq_qualification_evidence_subject"),
        sa.CheckConstraint("reference_kind IN ('document', 'company_fact')", name="ck_qualification_evidence_kind"),
        sa.CheckConstraint("status IN ('suggested', 'confirmed', 'rejected', 'revoked')", name="ck_qualification_evidence_status"),
    )
    op.create_index("ix_qualification_evidence_expiry", TABLE, ["status", "valid_until"])
    for field in ("tenant_id", "company_id"):
        op.create_index(f"ix_{TABLE}_{field}", TABLE, [field])
    op.execute(f"""
        INSERT INTO feature_flags (id, key, description, enabled_by_default, status, created_at, updated_at)
        VALUES ('{FLAG_ID}', 'qualification_evidence_library', '企业资质证据库试点', false, 'active', now(), now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT FROM {TABLE})")):
        raise RuntimeError("Qualification evidence history exists; keep the schema and disable the pilot.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
    op.drop_table(TABLE)
