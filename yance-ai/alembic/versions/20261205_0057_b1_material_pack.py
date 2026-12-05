"""Default-off switch for B1 material source preview."""

from alembic import op

revision = "20261205_0057"
down_revision = "20261203_0056"
branch_labels = None
depends_on = None
FLAG_ID = "38f8ac3f-5765-4045-a2ab-357ba5254344"


def upgrade():
    op.execute(f"""
        INSERT INTO feature_flags (id,key,description,enabled_by_default,status,created_at,updated_at)
        VALUES ('{FLAG_ID}','b1_high_tech_material_pack','高企申报材料工作稿包试点',false,'active',now(),now())
    """)


def downgrade():
    op.execute(f"DELETE FROM feature_flags WHERE id='{FLAG_ID}'")
