"""M60 INT-014/YENI-1: command idempotency is unique per company and key (a second company may reuse a key; the atomic claim in
ecosystem_commands relies on ON CONFLICT (company_id, idempotency_key)). Data is kept; only a global unique is rebuilt."""
from alembic import op

from app.db import tenancy as T

revision = "20270111_0160"
down_revision = "20270113_0181"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    T.convert_uniques(bind, "sync_commands")      # no-op when already (company_id, idempotency_key)
    op.execute("""
      DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid = 'sync_commands'::regclass AND c.contype = 'u'
                       AND pg_get_constraintdef(c.oid) ILIKE '%(company_id, idempotency_key)%') THEN
          ALTER TABLE sync_commands DROP CONSTRAINT IF EXISTS uq_sync_commands_idempotency_key;
          ALTER TABLE sync_commands ADD CONSTRAINT uq_sync_commands_idempotency_key UNIQUE (company_id, idempotency_key);
        END IF;
      END $$;""")


def downgrade() -> None:
    pass
