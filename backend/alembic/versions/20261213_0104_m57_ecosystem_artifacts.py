"""M57.S03.T007: ecosystem_artifacts (content-addressed engineering files; tenant table) and its public-resolver key (signed link)."""
import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261213_0104"
down_revision = "20261212_0103"
branch_labels = None
depends_on = None

TABLE = "ecosystem_artifacts"


def upgrade() -> None:
    from app.db.base import Base
    import app.models.ecosystem_artifacts  # noqa: F401
    bind = op.get_bind()
    Base.metadata.tables[TABLE].create(bind=bind, checkfirst=True)
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    T.convert_uniques(bind, TABLE)
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES (:t, 'id') ON CONFLICT DO NOTHING"), {"t": TABLE})


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('m52_resolver_keys') IS NOT NULL")).scalar():
        bind.execute(sa.text("DELETE FROM m52_resolver_keys WHERE table_name = :t"), {"t": TABLE})
    T.forget_tenant_table(bind, TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
