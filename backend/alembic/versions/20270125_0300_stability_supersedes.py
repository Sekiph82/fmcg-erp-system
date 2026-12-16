"""M60 (contract 1.8.0, FormuLab ask): a corrected stability study names the study it replaces (supersedes_study_id); the old study
keeps its content and points to its replacement (superseded_by_id). Idempotent.

Revision ID: 20270125_0300
Revises: 20270121_0260
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20270125_0300"
down_revision = "20270121_0260"
branch_labels = None
depends_on = None

TABLE = "stability_studies"


def upgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    if "supersedes_study_id" not in cols:
        op.add_column(TABLE, sa.Column("supersedes_study_id", sa.String(200), nullable=True))
    if "superseded_by_id" not in cols:
        op.add_column(TABLE, sa.Column("superseded_by_id", postgresql.UUID(as_uuid=True),
                                       sa.ForeignKey("stability_studies.id", ondelete="SET NULL"), nullable=True))
        op.create_index("ix_stability_studies_superseded_by_id", TABLE, ["superseded_by_id"])


def downgrade() -> None:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    if "superseded_by_id" in cols:
        op.drop_index("ix_stability_studies_superseded_by_id", table_name=TABLE)
        op.drop_column(TABLE, "superseded_by_id")
    if "supersedes_study_id" in cols:
        op.drop_column(TABLE, "supersedes_study_id")
