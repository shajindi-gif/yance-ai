"""park_aggregates

Revision ID: 20261202_0055
Revises: 20261202_0054
Create Date: 2026-12-02 12:40:47.590300
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '20261202_0055'
down_revision: str | None = '20261202_0054'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
CLIENT = "720c3e94-9ee1-4d13-b9ee-ef8ec79df1f1"
OPERATOR = "b221315b-c927-4405-b719-0c951494e5e0"


def upgrade() -> None:
    op.create_table('park_aggregate_pilots',
        sa.Column('park_id', sa.String(length=80), nullable=False),
        sa.Column('operator_tenant_id', sa.UUID(), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('basis_sha256', sa.String(length=64), nullable=True),
        sa.Column('publication_json', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['operator_tenant_id'], ['tenants.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['park_id'], ['parks.park_id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('park_id'),
        sa.UniqueConstraint('operator_tenant_id')
    )
    op.create_table('park_aggregate_consents',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('park_id', sa.String(length=80), nullable=False),
        sa.Column('company_id', sa.UUID(), nullable=False),
        sa.Column('entity_key', sa.String(length=64), nullable=False),
        sa.Column('document_id', sa.UUID(), nullable=True),
        sa.Column('document_sha256', sa.String(length=64), nullable=False),
        sa.Column('boundary_sha256', sa.String(length=64), nullable=False),
        sa.Column('verified_by', sa.UUID(), nullable=True),
        sa.Column('granted_by', sa.UUID(), nullable=True),
        sa.Column('granted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['granted_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['park_id'], ['park_aggregate_pilots.park_id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['verified_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', name='uq_park_consent_company'),
        sa.UniqueConstraint('entity_key', name='uq_park_consent_entity')
    )
    op.create_index(op.f('ix_park_aggregate_consents_park_id'), 'park_aggregate_consents', ['park_id'], unique=False)
    op.create_index(op.f('ix_park_aggregate_consents_tenant_id'), 'park_aggregate_consents', ['tenant_id'], unique=False)
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{CLIENT}','park_aggregate_consent','企业主动授权园区汇总',false,'active',now(),now()),
          ('{OPERATOR}','park_aggregate_operator','园区固定批次汇总',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM park_aggregate_pilots)")):
        raise RuntimeError("Park aggregate history exists; disable the flags and retain the schema.")
    op.execute(f"DELETE FROM feature_flags WHERE id IN ('{CLIENT}','{OPERATOR}')")
    op.drop_index(op.f('ix_park_aggregate_consents_tenant_id'), table_name='park_aggregate_consents')
    op.drop_index(op.f('ix_park_aggregate_consents_park_id'), table_name='park_aggregate_consents')
    op.drop_table('park_aggregate_consents')
    op.drop_table('park_aggregate_pilots')
