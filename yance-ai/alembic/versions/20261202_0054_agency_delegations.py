"""Company-specific delegation and separate client/agency opt-ins."""

import sqlalchemy as sa

from alembic import op

revision = "20261202_0054"
down_revision = "20261202_0053"
branch_labels = None
depends_on = None
CLIENT = "b2a14968-4232-4eb9-b4ba-fdd3a77256d8"
AGENCY = "0661a953-b6d6-4275-981c-8665fc527daa"


def upgrade():
    op.create_table(
        "agency_delegations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", sa.UUID(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agency_tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("granted_by", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("revoked_by", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("tenant_id <> agency_tenant_id", name="ck_agency_delegation_distinct_tenants"),
    )
    op.create_index("ix_agency_delegations_tenant_id", "agency_delegations", ["tenant_id"])
    op.create_index("ix_agency_delegations_incoming", "agency_delegations", ["agency_tenant_id", "id"])
    op.create_index("ix_agency_delegations_outgoing", "agency_delegations", ["company_id", "agency_tenant_id", "id"])
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES
          ('{CLIENT}','agency_delegation','企业主动授权服务机构',false,'active',now(),now()),
          ('{AGENCY}','agency_receiver','经平台确认可接收企业委托的机构',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM agency_delegations)")):
        raise RuntimeError("Agency delegation history exists; disable the flags and retain the schema.")
    op.execute(f"DELETE FROM feature_flags WHERE id IN ('{CLIENT}','{AGENCY}')")
    op.drop_table("agency_delegations")
