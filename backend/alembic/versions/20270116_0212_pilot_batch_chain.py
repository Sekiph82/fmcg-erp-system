"""M60 (INT-123 / C4, INT-119): PILOT production orders, pilot batch records and published results, release decision columns.

production_orders.order_type (REGULAR | PILOT); pilot_batch_records (working measurements); pilot_batch_results (approved, immutable,
published as feed entity `pilot_batch_result`); formula_release_imports gains the decision (status imported | approved | rejected,
decided_by, decided_at, reason) and the QA waiver of the pilot precondition, published as feed entity `formula_release_decision`.

Revision ID: 20270116_0212
Revises: 20270116_0211
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270116_0212"
down_revision = "20270116_0211"
branch_labels = None
depends_on = None

RESULT_FIELDS = ("id,release_id,production_order_id,production_order_no,batch_no,planned,actual,yield_pct,scrap,scrap_reason,"
                 "measurements,verdict,notes,approver,approved_at")
DECISION_FIELDS = "id,release_id,status,decided_by,decided_at,reason,pilot_waiver"

def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_col(table: str, col: str) -> bool:
    return col in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _add_check(table: str, name: str, expr: str) -> None:
    op.execute(f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{name}') THEN "
               f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr}); END IF; END $$")


def _capture(entity: str, table: str, fields: str) -> None:
    bind = op.get_bind()
    bind.execute(sa.text(
        f"INSERT INTO sync_change_events (company_id, entity, record_id, op, data) "
        f"SELECT t.company_id, :e, t.id, 'upsert', p.j FROM {table} t CROSS JOIN LATERAL (SELECT sync_project(to_jsonb(t), :f) AS j) p "
        f"WHERE NOT EXISTS (SELECT 1 FROM sync_change_events e WHERE e.record_id = t.id) ORDER BY t.id"), {"e": entity, "f": fields})
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {table} "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture('{entity}', '{fields}')")


def upgrade() -> None:
    uid = postgresql.UUID(as_uuid=True)
    ts = lambda: sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)  # noqa: E731
    if not _has_col("production_orders", "order_type"):
        op.add_column("production_orders", sa.Column("order_type", sa.String(10), nullable=False, server_default="REGULAR"))
    _add_check("production_orders", "ck_production_orders_order_type", "order_type IN ('REGULAR','PILOT')")
    if not _has_table("pilot_batch_records"):
        _create_pilot_tables(uid, ts)
    for c, col in (("status", sa.Column("status", sa.String(12), nullable=False, server_default="imported")),
                   ("decided_by", sa.Column("decided_by", sa.String(255))), ("decided_at", sa.Column("decided_at", sa.String(30))),
                   ("reason", sa.Column("reason", sa.Text())), ("pilot_waiver", sa.Column("pilot_waiver", sa.JSON()))):
        if not _has_col("formula_release_imports", c):
            op.add_column("formula_release_imports", col)
    op.execute("UPDATE formula_release_imports SET status = 'approved' WHERE status = 'imported' AND recipe_id IN "
               "(SELECT id FROM recipes WHERE status = 'APPROVED')")
    _capture("pilot_batch_result", "pilot_batch_results", RESULT_FIELDS)
    _capture("formula_release_decision", "formula_release_imports", DECISION_FIELDS)


def _create_pilot_tables(uid, ts) -> None:
    op.create_table(
        "pilot_batch_records",
        sa.Column("id", uid, primary_key=True),
        sa.Column("production_order_id", uid, sa.ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("release_import_id", uid, sa.ForeignKey("formula_release_imports.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("measurements", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("scrap_qty", sa.Numeric(14, 3)), sa.Column("scrap_uom", sa.String(20)), sa.Column("scrap_reason", sa.Text()),
        sa.Column("notes", sa.Text()),
        sa.Column("status", sa.String(10), nullable=False, server_default="open"),
        sa.Column("created_by_id", uid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        ts(), sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("production_order_id", name="uq_pilot_batch_records_order"),
    )
    op.create_index("ix_pilot_batch_records_release_import_id", "pilot_batch_records", ["release_import_id"])
    op.create_table(
        "pilot_batch_results",
        sa.Column("id", uid, primary_key=True),
        sa.Column("record_id", uid, sa.ForeignKey("pilot_batch_records.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("release_id", uid, nullable=False),
        sa.Column("release_import_id", uid, sa.ForeignKey("formula_release_imports.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("production_order_id", uid, sa.ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("production_order_no", sa.String(50), nullable=False),
        sa.Column("batch_no", sa.String(100)),
        sa.Column("planned", sa.JSON(), nullable=False), sa.Column("actual", sa.JSON(), nullable=False),
        sa.Column("yield_pct", sa.String(20), nullable=False),
        sa.Column("scrap", sa.JSON()), sa.Column("scrap_reason", sa.Text()),
        sa.Column("measurements", sa.JSON(), nullable=False),
        sa.Column("verdict", sa.String(25), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("approver", sa.JSON(), nullable=False),
        sa.Column("approver_user_id", uid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("approved_at", sa.String(30), nullable=False),
        ts(),
        sa.UniqueConstraint("production_order_id", name="uq_pilot_batch_results_order"),
    )
    op.create_index("ix_pilot_batch_results_release_id", "pilot_batch_results", ["release_id"])
    bind = op.get_bind()
    default_company = T.ensure_default_company(bind)
    for t in ("pilot_batch_records", "pilot_batch_results"):
        T.apply_tenant_table(bind, t, default_company)


def downgrade() -> None:
    for table, entity in (("formula_release_imports", "formula_release_decision"), ("pilot_batch_results", "pilot_batch_result")):
        op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
        op.execute(f"DELETE FROM sync_change_events WHERE entity = '{entity}'")
    for c in ("pilot_waiver", "reason", "decided_at", "decided_by", "status"):
        op.execute(f"ALTER TABLE formula_release_imports DROP COLUMN IF EXISTS {c}")
    for t in ("pilot_batch_results", "pilot_batch_records"):
        T.forget_tenant_table(op.get_bind(), t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS ck_production_orders_order_type")
    op.execute("ALTER TABLE production_orders DROP COLUMN IF EXISTS order_type")
