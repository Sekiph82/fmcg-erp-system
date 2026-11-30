"""M57.S01.T003 (audit D4): artwork approval stages record the deciding user id, not only a display name.

Additive and reversible: a nullable approved_by_id foreign key with an index. Existing rows keep their text approved_by."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261204_0095"
down_revision = "20261203_0094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("asset_approval_stages", sa.Column("approved_by_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_asset_approval_stages_approved_by_id", "asset_approval_stages", "users",
                          ["approved_by_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_asset_approval_stages_approved_by_id", "asset_approval_stages", ["approved_by_id"])


def downgrade() -> None:
    op.drop_index("ix_asset_approval_stages_approved_by_id", table_name="asset_approval_stages")
    op.drop_constraint("fk_asset_approval_stages_approved_by_id", "asset_approval_stages", type_="foreignkey")
    op.drop_column("asset_approval_stages", "approved_by_id")
