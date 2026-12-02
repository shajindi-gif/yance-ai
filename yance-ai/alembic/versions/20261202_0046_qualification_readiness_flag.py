"""Default-off qualification readiness pilot.

Revision ID: 20261202_0046
Revises: 20261202_0045
"""

from alembic import op

revision = "20261202_0046"
down_revision = "20261202_0045"
branch_labels = None
depends_on = None

FLAG_ID = "95b57df5-cfd3-5b13-b3bb-69bfc62516d7"


def upgrade():
    op.execute(f"""
        INSERT INTO feature_flags (id, key, description, enabled_by_default, status, created_at, updated_at)
        VALUES ('{FLAG_ID}', 'qualification_readiness', '资质准备度、补证任务和义务日历试点', false, 'active', now(), now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute(f"DELETE FROM feature_flags WHERE id = '{FLAG_ID}'")
