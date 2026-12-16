"""M60 D2/D3/D4: stock_adjustments (pending count/transfer/scrap/sample differences awaiting manager approval). Tenant table."""
from alembic import op

from app.db import tenancy as T

revision = "20270111_0161"
down_revision = "20270111_0160"
branch_labels = None
depends_on = None

TABLE = "stock_adjustments"


def upgrade() -> None:
    from app.db.base import Base
    import app.models.stock_adjustment  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
