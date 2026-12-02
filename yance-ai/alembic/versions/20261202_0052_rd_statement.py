"""Default-off switch for the evidence-pinned R&D statement."""

import sqlalchemy as sa

from alembic import op

revision = "20261202_0052"
down_revision = "20261202_0051"
branch_labels = None
depends_on = None
FLAG_ID = "a312b60a-71b8-41eb-bec3-b3266eb65fd8"


def upgrade():
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','rd_statement_v2','研发项目说明、跨文档核对与客户签署',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM application_artifacts WHERE artifact_type = 'rd_project_statement')"
    )):
        raise RuntimeError("R&D statement history exists; keep the schema and disable the flag.")
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
