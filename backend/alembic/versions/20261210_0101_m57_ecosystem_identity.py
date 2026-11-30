"""M57.S03.T003: IdP subject links, registered desktops and service accounts for the FormuLab/PackLab Bearer path.

Global tables (resolved before a company is active; see app/db/tenancy.py): identity_links, identity_devices, service_accounts
(the service account carries its own company_id)."""
from alembic import op

revision = "20261210_0101"
down_revision = "20261209_0100"
branch_labels = None
depends_on = None

TABLES = ("identity_links", "identity_devices", "service_accounts")


def upgrade() -> None:
    from app.db.base import Base
    import app.models.ecosystem_identity  # noqa: F401
    bind = op.get_bind()
    for t in TABLES:
        Base.metadata.tables[t].create(bind=bind, checkfirst=True)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
