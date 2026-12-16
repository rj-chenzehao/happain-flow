"""Index owner-scoped assets and their R2 object lifecycle."""

import sqlalchemy as sa
from alembic import op

revision = "0069_asset_library"
down_revision = "0068_coordination_parent_thread"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("assets"):
        op.create_table(
            "assets",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("owner_id", sa.String(128), nullable=False),
            sa.Column("parent_id", sa.String(36)),
            sa.Column("kind", sa.String(8), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("name_key", sa.Text(), nullable=False),
            sa.Column("media_type", sa.String(128)),
            sa.Column("category", sa.String(16)),
            sa.Column("size", sa.BigInteger()),
            sa.Column("source", sa.String(32), nullable=False),
            sa.Column("source_ref", sa.String(255)),
            sa.Column("hidden", sa.Boolean(), nullable=False),
            sa.Column("state", sa.String(16), nullable=False),
            sa.Column("object_key", sa.String(1024)),
            sa.Column("object_store", sa.String(64)),
            sa.Column("upload_id", sa.Text()),
            sa.Column("deleted_root_id", sa.String(36)),
            sa.Column("deleted_at", sa.DateTime(timezone=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    op.create_index("ix_assets_directory", "assets", ["owner_id", "parent_id", "name_key"], if_not_exists=True)
    op.create_index("ix_assets_source", "assets", ["owner_id", "source", "source_ref"], if_not_exists=True)
    op.create_index("ix_assets_recovery", "assets", ["state", "updated_at"], if_not_exists=True)


def downgrade() -> None:
    op.drop_table("assets", if_exists=True)
