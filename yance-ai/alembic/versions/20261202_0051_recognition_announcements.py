"""recognition_announcements

Revision ID: 20261202_0051
Revises: 20261202_0050
Create Date: 2026-12-02 06:05:00.471886
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '20261202_0051'
down_revision: str | None = '20261202_0050'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FLAG_ID = "869b7715-0154-422b-914e-2d56a06e6311"


def upgrade() -> None:
    op.create_table('recognition_announcements',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('batch_key', sa.String(length=64), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=24), nullable=False),
        sa.Column('city', sa.String(length=80), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('batch', sa.Integer(), nullable=True),
        sa.Column('notice_number', sa.String(length=80), nullable=True),
        sa.Column('phase', sa.String(length=16), nullable=False),
        sa.Column('authority', sa.String(length=160), nullable=False),
        sa.Column('source_url', sa.String(length=1000), nullable=False),
        sa.Column('list_url', sa.String(length=1000), nullable=False),
        sa.Column('source_sha256', sa.String(length=64), nullable=False),
        sa.Column('list_sha256', sa.String(length=64), nullable=False),
        sa.Column('snapshot_id', sa.UUID(), nullable=False),
        sa.Column('published_on', sa.Date(), nullable=False),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('review_json', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['snapshot_id'], ['policy_raw_evidence.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('batch_key', 'revision', name='uq_recognition_batch_revision')
    )
    op.create_index('ix_recognition_announcements_city_year', 'recognition_announcements', ['city', 'year'], unique=False)
    op.create_table('recognition_entries',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('announcement_id', sa.UUID(), nullable=False),
        sa.Column('company_name', sa.String(length=240), nullable=False),
        sa.Column('credit_code', sa.String(length=18), nullable=True),
        sa.Column('district', sa.String(length=80), nullable=True),
        sa.Column('recognized_on', sa.Date(), nullable=True),
        sa.Column('locator', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['announcement_id'], ['recognition_announcements.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_recognition_entries_announcement_id', 'recognition_entries', ['announcement_id'], unique=False)
    op.create_index('ix_recognition_entries_company_name', 'recognition_entries', ['company_name'], unique=False)
    op.create_index('ix_recognition_entries_credit_code', 'recognition_entries', ['credit_code'], unique=False)
    op.create_table('recognition_confirmations',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('company_id', sa.UUID(), nullable=False),
        sa.Column('entry_id', sa.UUID(), nullable=False),
        sa.Column('confirmed_by', sa.UUID(), nullable=True),
        sa.Column('identity', sa.String(length=24), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['confirmed_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['entry_id'], ['recognition_entries.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'entry_id', name='uq_recognition_company_entry')
    )
    op.create_index(op.f('ix_recognition_confirmations_tenant_id'), 'recognition_confirmations', ['tenant_id'], unique=False)
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','recognition_announcements','政府认定公示与同区对标试点',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM recognition_announcements)")):
        raise RuntimeError("Recognition evidence exists; retain the schema and disable the pilot.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
    op.drop_index(op.f('ix_recognition_confirmations_tenant_id'), table_name='recognition_confirmations')
    op.drop_table('recognition_confirmations')
    op.drop_index('ix_recognition_entries_credit_code', table_name='recognition_entries')
    op.drop_index('ix_recognition_entries_company_name', table_name='recognition_entries')
    op.drop_index('ix_recognition_entries_announcement_id', table_name='recognition_entries')
    op.drop_table('recognition_entries')
    op.drop_index('ix_recognition_announcements_city_year', table_name='recognition_announcements')
    op.drop_table('recognition_announcements')
