"""M52 job safety: natural unique keys that make retries and concurrent workers harmless.

- commission_txns: one commission per (order, invoice, rep, distributor, reversal flag). Existing duplicates are kept as evidence
  but voided (status VOID_DUPLICATE, the earliest row survives) before the partial unique index is created.
- ai_agent_jobs: at most one RUNNING job per agent (partial unique index; skipped with a notice if legacy data violates it).
- invoices: one invoice per shipment (partial unique index; created only when the data has no duplicate shipment invoices,
  otherwise skipped with a notice and the application-level row lock stays the guard).
Downgrade drops the three indexes only (voided rows stay voided: they are evidence, not schema).
"""

from alembic import op
import sqlalchemy as sa

revision = "20261202_0086"
down_revision = "20261202_0083"       # re-pointed at the newest head right before the hand-in (see alembic heads)
branch_labels = None
depends_on = None

Z = "'00000000-0000-0000-0000-000000000000'::uuid"
KEY = (f"COALESCE(sales_order_id, {Z}), COALESCE(invoice_id, {Z}), COALESCE(sales_rep_id, {Z}), "
       f"COALESCE(distributor_id, {Z}), COALESCE(is_reversal, false)")


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("commission_txns"):
        op.execute(f"""
            UPDATE commission_txns SET status = 'VOID_DUPLICATE'
            WHERE id IN (SELECT id FROM (
                SELECT id, row_number() OVER (PARTITION BY {KEY} ORDER BY created_at, id) AS rn
                FROM commission_txns
                WHERE (sales_order_id IS NOT NULL OR invoice_id IS NOT NULL) AND status <> 'VOID_DUPLICATE') ranked
              WHERE rn > 1)""")
        op.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS uq_commission_txn_natural ON commission_txns ({KEY})
                       WHERE (sales_order_id IS NOT NULL OR invoice_id IS NOT NULL) AND status <> 'VOID_DUPLICATE'""")
    if insp.has_table("invoices"):
        dup = bind.execute(sa.text("SELECT 1 FROM invoices WHERE shipment_id IS NOT NULL GROUP BY shipment_id HAVING count(*) > 1 LIMIT 1")).first()
        if dup:
            print("NOTICE: duplicate invoices per shipment exist; uq_invoices_shipment not created (resolve them, then rerun)")
        else:
            op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_invoices_shipment ON invoices (shipment_id) WHERE shipment_id IS NOT NULL")


    if insp.has_table("ai_agent_jobs"):
        dup = bind.execute(sa.text("SELECT 1 FROM ai_agent_jobs WHERE status = 'RUNNING' GROUP BY agent_id HAVING count(*) > 1 LIMIT 1")).first()
        if dup:
            print("NOTICE: an agent has several RUNNING jobs; uq_ai_agent_one_running not created (finish or fail them, then rerun)")
        else:
            # one RUNNING job per agent, enforced by the database (the tick's NOT IN check alone raced across workers)
            op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_agent_one_running ON ai_agent_jobs (agent_id) WHERE status = 'RUNNING'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_ai_agent_one_running")
    op.execute("DROP INDEX IF EXISTS uq_invoices_shipment")
    op.execute("DROP INDEX IF EXISTS uq_commission_txn_natural")
