"""application_outcomes

Revision ID: 20261203_0056
Revises: 20261202_0055
Create Date: 2026-12-03 10:59:10.456435
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '20261203_0056'
down_revision: str | None = '20261202_0055'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FLAG_ID = "8aa70374-bba2-40e2-b33b-359c9076d9dd"


def upgrade() -> None:
    op.create_table('application_outcomes',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('application_id', sa.UUID(), nullable=False),
        sa.Column('company_id', sa.UUID(), nullable=False),
        sa.Column('policy_version_id', sa.UUID(), nullable=True),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('result', sa.String(length=20), nullable=False),
        sa.Column('decided_on', sa.Date(), nullable=True),
        sa.Column('amount', sa.Numeric(precision=16, scale=2), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('change_reason', sa.String(length=300), nullable=True),
        sa.Column('proof_id', sa.UUID(), nullable=True),
        sa.Column('proof_sha256', sa.String(length=64), nullable=True),
        sa.Column('recorded_by', sa.UUID(), nullable=True),
        sa.Column('consented_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('consented_by', sa.UUID(), nullable=True),
        sa.Column('consent_withdrawn_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('eval_reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('eval_reviewed_by', sa.UUID(), nullable=True),
        sa.Column('eval_basis_sha256', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.CheckConstraint("(result='pending' AND decided_on IS NULL) OR (result<>'pending' AND decided_on IS NOT NULL)", name='ck_application_outcome_date'),
        sa.CheckConstraint("amount IS NULL OR (result='approved' AND amount >= 0)", name='ck_application_outcome_amount'),
        sa.CheckConstraint("result IN ('pending','approved','not_approved')", name='ck_application_outcome_result'),
        sa.ForeignKeyConstraint(['application_id'], ['applications.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['consented_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['eval_reviewed_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['policy_version_id'], ['policy_versions.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['proof_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['recorded_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('application_id', 'revision', name='uq_application_outcome_revision')
    )
    op.create_index(op.f('ix_application_outcomes_tenant_id'), 'application_outcomes', ['tenant_id'], unique=False)
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','application_outcomes','申报结果回收与独立评测授权',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM application_outcomes)")):
        raise RuntimeError("Application outcome history exists; disable the flag and retain the schema.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
    op.drop_index(op.f('ix_application_outcomes_tenant_id'), table_name='application_outcomes')
    op.drop_table('application_outcomes')
