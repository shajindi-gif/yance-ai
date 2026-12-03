"""Add company RD projects, expenses, allocations and internal pilot flag."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "20261202_0049"
down_revision = "20261202_0048"
branch_labels = None
depends_on = None
FLAG_ID = "e3b1c09f-43c1-49ea-9636-54ce779bb0ba"


def owned_columns():
    return (
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def project_reference():
    return sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("rd_projects.id", ondelete="CASCADE"), nullable=False)


def upgrade():
    op.create_table(
        "rd_projects", *owned_columns(),
        sa.Column("company_id", UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("started_on", sa.Date(), nullable=False),
        sa.Column("ended_on", sa.Date()),
        sa.Column("budget", sa.Numeric(14, 2)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("description", sa.String(1200)),
        sa.UniqueConstraint("company_id", "code", name="uq_rd_project_code"),
    )
    op.create_table(
        "rd_expense_entries", *owned_columns(), project_reference(),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("voucher_ref", sa.String(120), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_document_id", UUID(as_uuid=True)),
        sa.Column("source_checksum", sa.String(64)),
        sa.Column("confirmed_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("project_id", "month", "category", "voucher_ref", name="uq_rd_expense_voucher_line"),
        sa.CheckConstraint("amount > 0", name="ck_rd_expense_amount"),
    )
    op.create_table(
        "rd_staff_allocations", *owned_columns(), project_reference(),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("staff_code", sa.String(24), nullable=False),
        sa.Column("percentage", sa.Numeric(5, 2), nullable=False),
        sa.UniqueConstraint("project_id", "month", "staff_code", name="uq_rd_staff_allocation"),
        sa.CheckConstraint("percentage >= 0 AND percentage <= 100", name="ck_rd_staff_percentage"),
    )
    for table, foreign in (("rd_projects", "company_id"), ("rd_expense_entries", "project_id"),
                           ("rd_staff_allocations", "project_id")):
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        op.create_index(f"ix_{table}_{foreign}", table, [foreign])
        if foreign == "project_id":
            name = "ix_rd_expense_tenant_month" if table == "rd_expense_entries" else "ix_rd_staff_tenant_month"
            op.create_index(name, table, ["tenant_id", "month"])
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','rd_ledger','企业研发原始台账隔离试点',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM rd_projects)")):
        raise RuntimeError("RD ledger history exists; retain the schema and disable the pilot.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
    for table in ("rd_staff_allocations", "rd_expense_entries", "rd_projects"):
        op.drop_table(table)
