"""Third integrator audit (M60.S05) INT-N017: one reading per utility meter and time.

Readings of one meter stored at the same moment could both be written for the same time. Rows that share a meter and time today
keep the first stored one; the others become REJECTED with a note (the ledger keeps them as history), then a unique index (rejected
rows excluded) makes it a database rule.

Revision ID: 20270129_0360
Revises: 20270128_0350
"""
from alembic import op

revision = "20270129_0360"
down_revision = "20270128_0350"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
      UPDATE utility_readings r SET validated_status = 'REJECTED',
             validation_notes = concat_ws('; ', r.validation_notes, 'rejected: another reading of this meter has the same time'),
             updated_at = now()
      FROM (SELECT id, row_number() OVER (PARTITION BY device_id, reading_datetime ORDER BY created_at, id) AS rn
            FROM utility_readings WHERE validated_status <> 'REJECTED') d
      WHERE r.id = d.id AND d.rn > 1""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_utility_readings_device_dt ON utility_readings (device_id, reading_datetime) "
               "WHERE validated_status <> 'REJECTED'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_utility_readings_device_dt")
