"""Store the reviewed batch identity on new material package orders."""

import sqlalchemy as sa

from alembic import op

revision = "20261207_0058"
down_revision = "20261205_0057"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders", sa.Column("material_pack_manifest_sha256", sa.String(64), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM orders WHERE material_pack_manifest_sha256 IS NOT NULL)")):
        raise RuntimeError("B1 order history exists; disable sales and keep the order binding column.")
    op.drop_column("orders", "material_pack_manifest_sha256")
