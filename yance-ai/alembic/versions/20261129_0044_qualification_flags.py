"""Feature flags for the phase B qualification self-check and expiry tracking.

Revision ID: 20261129_0044
Revises: 20261117_0043

Data only: two flags, both off by default. The self-check is switched on for
everyone with the admin flag API; tracking is enabled per paying tenant.
"""

from alembic import op

revision = "20261129_0044"
down_revision = "20261117_0043"
branch_labels = None
depends_on = None

FLAGS = (
    ("qualification_checkup", "免费资质体检：高企、科技型中小企业、专精特新逐条自查，每条附政策原文"),
    ("qualification_tracking", "资质陪跑：资质到期提醒（按租户为付费客户开通）"),
)


def upgrade():
    for key, description in FLAGS:
        op.execute(
            f"""
            INSERT INTO feature_flags (id, key, description, enabled_by_default, status, created_at, updated_at)
            SELECT gen_random_uuid(), '{key}', '{description}', false, 'active', now(), now()
            WHERE NOT EXISTS (SELECT 1 FROM feature_flags WHERE key = '{key}')
            """
        )


def downgrade():
    for key, _ in FLAGS:
        op.execute(f"DELETE FROM feature_flags WHERE key = '{key}'")
