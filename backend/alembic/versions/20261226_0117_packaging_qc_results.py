"""Contract 1.3.0: packaging_qc_results (PackLab QC measurements + the ERP verdict against the released tolerances; tenant table)."""
from alembic import op

from app.db import tenancy as T

revision = "20261226_0117"
down_revision = "20261225_0116"
branch_labels = None
depends_on = None

TABLE = "packaging_qc_results"


def upgrade() -> None:
    from app.db.base import Base
    import app.models.ecosystem_packaging  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
