"""M54.S01.T003: connect_assistant_rooms (POVU Assistant chat per portal user -> CRM chat session) and connect_sync_state (Matrix
/sync position of CONNECT workers). Global tables (company resolved per row).

Revision ID: 20261231_0126
Revises: 20261231_0125
"""
from alembic import op

revision = "20261231_0126"
down_revision = "20261231_0125"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS connect_assistant_rooms (
            room_id varchar(255) PRIMARY KEY,
            portal_user_id uuid NOT NULL REFERENCES portal_users(id) ON DELETE CASCADE,
            matrix_user_id varchar(255) NOT NULL,
            company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            crm_session_id uuid REFERENCES crm_chat_sessions(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_connect_assistant_rooms_portal_user_id ON connect_assistant_rooms (portal_user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_connect_assistant_rooms_crm_session_id ON connect_assistant_rooms (crm_session_id)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS connect_sync_state (
            name varchar(40) PRIMARY KEY,
            next_batch text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now())""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS connect_sync_state")
    op.execute("DROP TABLE IF EXISTS connect_assistant_rooms")
