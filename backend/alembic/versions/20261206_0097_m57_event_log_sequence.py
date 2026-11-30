"""M57.S01.T012 (audit D5): webhook_event_logs.sequence_no is filled from a database sequence (it was never written).

Existing rows are numbered in created_at order first, so the sequence continues after them."""
import sqlalchemy as sa
from alembic import op

revision = "20261206_0097"
down_revision = "20261205_0096"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS webhook_event_log_seq AS bigint")
    op.alter_column("webhook_event_logs", "sequence_no", type_=sa.BigInteger(), existing_nullable=True)
    op.execute("UPDATE webhook_event_logs SET sequence_no = s.n FROM (SELECT id, nextval('webhook_event_log_seq') AS n FROM "
               "(SELECT id FROM webhook_event_logs WHERE sequence_no IS NULL ORDER BY created_at, id) o) s "
               "WHERE webhook_event_logs.id = s.id")
    op.alter_column("webhook_event_logs", "sequence_no", server_default=sa.text("nextval('webhook_event_log_seq')"))
    op.execute("ALTER SEQUENCE webhook_event_log_seq OWNED BY webhook_event_logs.sequence_no")
    op.create_index("ix_webhook_event_logs_sequence_no", "webhook_event_logs", ["sequence_no"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index("ix_webhook_event_logs_sequence_no", table_name="webhook_event_logs")
    op.alter_column("webhook_event_logs", "sequence_no", server_default=None)
    op.execute("DROP SEQUENCE IF EXISTS webhook_event_log_seq")
    op.alter_column("webhook_event_logs", "sequence_no", type_=sa.Integer(), existing_nullable=True)
