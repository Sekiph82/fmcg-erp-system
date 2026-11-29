"""M52 R-E22: mpesa_reversals (Daraja Reversal API results), a tenant table: company_id + FORCE ROW LEVEL SECURITY like every other
tenant table (app.db.tenancy.apply_tenant_table). Created from the ORM definition (checkfirst). Downgrade archives the table (it is payment evidence)."""
from alembic import op

from app.db import tenancy as T

revision = "20261202_0092"
down_revision = "20261202_0091"
branch_labels = None
depends_on = None

TABLE = "mpesa_reversals"


def upgrade() -> None:
    import app.models  # noqa: F401
    from app.db.base import Base
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)   # the table is new when 0088 ran before it existed (e.g. after a downgrade archived it)


def downgrade() -> None:
    from app.db.downgrade_archive import archive_tables
    bind = op.get_bind()
    T.forget_tenant_table(bind, TABLE)
    archive_tables(bind, [TABLE], "0092")
