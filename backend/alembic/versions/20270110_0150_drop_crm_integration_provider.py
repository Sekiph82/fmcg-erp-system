"""Remove the unused external-CRM provider value (HubSpot / Salesforce / Zoho) from integrationprovider (M60, owner decision).

The ERP has its own CRM; no external CRM connector will exist. Existing integration_logs / integration_configs rows that carry
provider CRM (never written by any real adapter) are re-labelled GENERIC, then the enum type is rebuilt without CRM.
Idempotent: a database whose enum has no CRM value is left alone.

Revision ID: 20270110_0150
Revises: 20270111_0163
"""
from alembic import op

revision = "20270110_0150"
down_revision = "20270111_0163"
branch_labels = None
depends_on = None

TABLES = ("integration_logs", "integration_configs")
KEEP = ("MPESA", "SHOPIFY", "WOOCOMMERCE", "BARCODE", "IOT", "GENERIC", "META_ADS", "GOOGLE_ADS", "TIKTOK_ADS",
        "SOCIAL_ANALYTICS", "ECOMMERCE_ANALYTICS")


def upgrade() -> None:
    bind = op.get_bind()
    has_crm = bind.exec_driver_sql(
        "SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = 'integrationprovider' AND e.enumlabel = 'CRM'"
    ).first()
    if not has_crm:
        return
    for t in TABLES:
        bind.exec_driver_sql(f"ALTER TABLE {t} DISABLE TRIGGER USER")
        bind.exec_driver_sql(f"UPDATE {t} SET provider = 'GENERIC' WHERE provider::text = 'CRM'")
        bind.exec_driver_sql(f"ALTER TABLE {t} ENABLE TRIGGER USER")
    bind.exec_driver_sql("ALTER TYPE integrationprovider RENAME TO integrationprovider_old")
    labels = ", ".join(f"'{k}'" for k in KEEP)
    bind.exec_driver_sql(f"CREATE TYPE integrationprovider AS ENUM ({labels})")
    for t in TABLES:
        bind.exec_driver_sql(
            f"ALTER TABLE {t} ALTER COLUMN provider TYPE integrationprovider USING provider::text::integrationprovider")
    bind.exec_driver_sql("DROP TYPE integrationprovider_old")


def downgrade() -> None:
    """Puts the enum value back so the schema matches 20270111_0163 again (rows re-labelled GENERIC stay GENERIC)."""
    op.get_bind().exec_driver_sql("ALTER TYPE integrationprovider ADD VALUE IF NOT EXISTS 'CRM'")
