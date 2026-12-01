"""M57.S03.T004: ecosystem_crosswalks (ERP UUID + code <-> FormuLab/PackLab id, created only by an ERP decision); published in the
change feed as entity `crosswalk` by the S03.T001 capture trigger. Tenant table."""
from alembic import op

from app.db import tenancy as T

revision = "20261218_0109"
down_revision = "20261217_0108"
branch_labels = None
depends_on = None

TABLE = "ecosystem_crosswalks"
FIELDS = "id,entity,erp_id,erp_code,system,external_id,status,linked_at"


def upgrade() -> None:
    from app.db.base import Base
    import app.models.ecosystem_sync  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {TABLE}")
    op.execute(f"CREATE TRIGGER trg_sync_capture AFTER INSERT OR UPDATE OR DELETE ON {TABLE} "
               f"FOR EACH ROW EXECUTE FUNCTION sync_capture('crosswalk', '{FIELDS}')")


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS trg_sync_capture ON {TABLE}")
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
