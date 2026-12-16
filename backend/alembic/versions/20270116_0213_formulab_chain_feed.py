"""M60 (INT-120..122): stability studies from FormuLab, CoA feed entity, lot retest / QC status in the lot feed projection.

stability_studies: reviewed stability studies received through command formula_release.stability_result. lots gain retest_date,
retest_overdue and qc_status (released | quarantine | rejected | pending) and the `lot` feed projection publishes them; lot_coa_records
is published as feed entity `coa_result`.

Revision ID: 20270116_0213
Revises: 20270116_0212
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import tenancy as T

revision = "20270116_0213"
down_revision = "20270116_0212"
branch_labels = None
depends_on = None

LOT_FIELDS = ("id,lot_number,batch_number,manufacture_date,expiry_date,is_quarantine,product_id,material_id,supplier_id,"
              "retest_date,retest_overdue,qc_status")
LOT_FIELDS_OLD = "id,lot_number,batch_number,manufacture_date,expiry_date,is_quarantine,product_id,material_id,supplier_id"
COA_FIELDS = "id,lot_id,supplier_id,coa_number,issued_date,retest_date,expiry_date,results"

def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_col(table: str, col: str) -> bool:
    return col in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _trigger(table: str, entity: str, fields: str) -> None:
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {table}")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {table} "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture('{entity}', '{fields}')")


def _baseline(table: str, entity: str, fields: str) -> None:
    op.get_bind().execute(sa.text(
        f"INSERT INTO sync_change_events (company_id, entity, record_id, op, data) "
        f"SELECT t.company_id, :e, t.id, 'upsert', p.j FROM {table} t CROSS JOIN LATERAL (SELECT sync_project(to_jsonb(t), :f) AS j) p "
        f"ORDER BY t.id"), {"e": entity, "f": fields})


def upgrade() -> None:      # idempotent (the tenancy round trip re-runs upgrade bodies on an upgraded database)
    uid = postgresql.UUID(as_uuid=True)
    if not _has_table("stability_studies"):
        _create_stability(uid)
    fresh = not _has_col("lots", "qc_status")
    if fresh:
        op.add_column("lots", sa.Column("retest_date", sa.Date()))
        op.add_column("lots", sa.Column("retest_overdue", sa.Boolean(), nullable=False, server_default=sa.false()))
        op.add_column("lots", sa.Column("qc_status", sa.String(12), nullable=False, server_default="released"))
        op.create_check_constraint("ck_lots_qc_status", "lots", "qc_status IN ('released','quarantine','rejected','pending')")
        op.execute("UPDATE lots SET qc_status = 'quarantine' WHERE is_quarantine")
        op.execute("UPDATE lots l SET retest_date = p.retest_date FROM lot_shelf_life_profiles p WHERE p.lot_id = l.id AND p.retest_date IS NOT NULL")
    _trigger("lots", "lot", LOT_FIELDS)
    if fresh:
        _baseline("lots", "lot", LOT_FIELDS)
    _trigger("lot_coa_records", "coa_result", COA_FIELDS)
    if fresh:
        _baseline("lot_coa_records", "coa_result", COA_FIELDS)


def _create_stability(uid) -> None:
    op.create_table(
        "stability_studies",
        sa.Column("id", uid, primary_key=True),
        sa.Column("release_id", uid, nullable=False),
        sa.Column("release_import_id", uid, sa.ForeignKey("formula_release_imports.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("study_id", sa.String(200), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("has_open_critical_failure", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("failure_types", sa.JSON()),
        sa.Column("reviewer", sa.JSON(), nullable=False),
        sa.Column("reviewed_at", sa.String(30), nullable=False),
        sa.Column("conditions", sa.JSON(), nullable=False),
        sa.Column("time_points", sa.JSON(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("conclusion", sa.Text()),
        sa.Column("shelf_life_justification", sa.Text()),
        sa.Column("shelf_life_days", sa.Integer()),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("release_id", "study_id", name="uq_stability_studies_release_study"),
    )
    op.create_index("ix_stability_studies_release_id", "stability_studies", ["release_id"])
    op.create_index("ix_stability_studies_release_import_id", "stability_studies", ["release_import_id"])
    bind = op.get_bind()
    T.apply_tenant_table(bind, "stability_studies", T.ensure_default_company(bind))


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_sync_capture ON lot_coa_records")
    op.execute("DELETE FROM sync_change_events WHERE entity = 'coa_result'")
    _trigger("lots", "lot", LOT_FIELDS_OLD)
    op.execute("ALTER TABLE lots DROP CONSTRAINT IF EXISTS ck_lots_qc_status")
    for c in ("qc_status", "retest_overdue", "retest_date"):
        op.execute(f"ALTER TABLE lots DROP COLUMN IF EXISTS {c}")
    T.forget_tenant_table(op.get_bind(), "stability_studies")
    op.execute("DROP TABLE IF EXISTS stability_studies")
