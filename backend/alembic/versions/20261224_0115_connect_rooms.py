"""M53.S01.T003: POVU CONNECT business rooms per ERP access scope (department, sales region/team, branch, warehouse) per company."""
from alembic import op

revision = "20261224_0115"
down_revision = "20261223_0114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS connect_rooms (
            id uuid PRIMARY KEY,
            company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            scope_type varchar(80) NOT NULL,
            scope_id varchar(120) NOT NULL,
            room_id varchar(255) NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_connect_rooms_scope UNIQUE (company_id, scope_type, scope_id)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_connect_rooms_company_id ON connect_rooms (company_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS connect_rooms")
