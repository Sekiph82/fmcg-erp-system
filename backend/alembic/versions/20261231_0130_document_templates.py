"""M56.S01.T001: document_templates (pdfme template JSON per company, doc type, locale and version; two-person approval; tenant table).

Revision ID: 20261231_0130
Revises: 20261231_0129
"""
from alembic import op

from app.db import tenancy as T

revision = "20261231_0130"
down_revision = "20261231_0129"
branch_labels = None
depends_on = None

TABLE = "document_templates"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS document_templates (
            id uuid PRIMARY KEY,
            doc_type varchar(30) NOT NULL,
            locale varchar(5) NOT NULL DEFAULT 'en',
            version integer NOT NULL,
            status varchar(12) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED', 'RETIRED')),
            name varchar(120) NOT NULL,
            template_json jsonb NOT NULL,
            sample_inputs jsonb,
            created_by_id uuid REFERENCES users(id) ON DELETE SET NULL,
            approved_by_id uuid REFERENCES users(id) ON DELETE SET NULL,
            approved_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (approved_by_id IS NULL OR approved_by_id <> created_by_id))""")
    bind = op.get_bind()
    T.apply_tenant_table(bind, TABLE, T.ensure_default_company(bind))
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_document_templates_version ON document_templates (company_id, doc_type, locale, version)")


def downgrade() -> None:
    T.forget_tenant_table(op.get_bind(), TABLE)
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
