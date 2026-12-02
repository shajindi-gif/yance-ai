"""Default-off local evidence questions."""

from alembic import op

revision = "20261202_0053"
down_revision = "20261202_0052"
branch_labels = None
depends_on = None
FLAG_ID = "2eef824a-06cb-49f8-892d-2e210604a7ff"


def upgrade():
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','workspace_evidence_answers','本地企业材料与政策证据问答',false,'active',now(),now())
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
