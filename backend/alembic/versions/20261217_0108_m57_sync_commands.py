"""M57.S03.T002: sync_commands (accepted specialist commands and their outcomes; idempotency per company and key). Tenant table."""
from alembic import op

from app.db import tenancy as T

revision = "20261217_0108"
down_revision = "20261216_0107"
branch_labels = None
depends_on = None

TABLE = "sync_commands"


def upgrade() -> None:
    from app.db.base import Base
    import app.models.ecosystem_sync  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
