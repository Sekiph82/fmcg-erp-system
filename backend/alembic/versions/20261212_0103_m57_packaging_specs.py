"""M57.S03.T006: packaging_specs (PackLab release -> DRAFT ERP packaging specification + first-article gate; tenant table)."""
from alembic import op

from app.db import tenancy as T

revision = "20261212_0103"
down_revision = "20261211_0102"
branch_labels = None
depends_on = None

TABLE = "packaging_specs"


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
