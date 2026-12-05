"""M56.S02.T003: order crates (one crate set per shipment, labelled, scanned onto the trip) and returnable crate movements.

Revision ID: 20261231_0133
Revises: 20261231_0132
"""
from alembic import op

from app.db import tenancy as T

revision = "20261231_0133"
down_revision = "20261231_0132"
branch_labels = None
depends_on = None

TABLES = ("shipment_crates", "crate_movements")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS shipment_crates (
            id uuid PRIMARY KEY,
            shipment_id uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
            seq integer NOT NULL CHECK (seq > 0),
            code varchar(80) NOT NULL,
            status varchar(10) NOT NULL DEFAULT 'PACKED' CHECK (status IN ('PACKED', 'LOADED', 'DELIVERED')),
            trip_id uuid REFERENCES delivery_trips(id) ON DELETE SET NULL,
            loaded_at timestamptz,
            loaded_by_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_shipment_crates_shipment_id ON shipment_crates (shipment_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_shipment_crates_trip_id ON shipment_crates (trip_id)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS crate_movements (
            id uuid PRIMARY KEY,
            customer_id uuid NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
            shipment_id uuid REFERENCES shipments(id) ON DELETE SET NULL,
            trip_id uuid REFERENCES delivery_trips(id) ON DELETE SET NULL,
            kind varchar(10) NOT NULL CHECK (kind IN ('OUT', 'RETURN')),
            qty integer NOT NULL CHECK (qty > 0),
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_crate_movements_customer_id ON crate_movements (customer_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_crate_movements_trip_id ON crate_movements (trip_id)")
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, company)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_shipment_crates_code ON shipment_crates (company_id, code)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_shipment_crates_seq ON shipment_crates (shipment_id, seq)")


def downgrade() -> None:
    bind = op.get_bind()
    for t in TABLES:
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
