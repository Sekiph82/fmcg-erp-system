"""M58.S01.T001: attendance at a registered gate reader using the existing M42 business-card QR and a fresh GPS fix.
Sites (geofence + time zone), direction-specific terminals, single-use location evidence, punches (never deleted, voided by an
approved exception) and manager-approved exceptions. All tenant tables (company_id + FORCE RLS).

Revision ID: 20261231_0140
Revises: 20261231_0139
"""
from alembic import op

from app.db import tenancy as T

revision = "20261231_0140"
down_revision = "20261231_0139"
branch_labels = None
depends_on = None

TABLES = ("attendance_sites", "attendance_terminals", "attendance_location_checks", "attendance_punches", "attendance_exceptions")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS attendance_sites (
            id uuid PRIMARY KEY,
            name varchar(120) NOT NULL,
            lat numeric(10,7) NOT NULL CHECK (lat BETWEEN -90 AND 90),
            lng numeric(10,7) NOT NULL CHECK (lng BETWEEN -180 AND 180),
            radius_m integer NOT NULL DEFAULT 150 CHECK (radius_m BETWEEN 10 AND 5000),
            max_accuracy_m integer NOT NULL DEFAULT 100 CHECK (max_accuracy_m BETWEEN 5 AND 1000),
            timezone varchar(60) NOT NULL DEFAULT 'Africa/Nairobi',
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS attendance_terminals (
            id uuid PRIMARY KEY,
            site_id uuid NOT NULL REFERENCES attendance_sites(id),
            name varchar(120) NOT NULL,
            direction varchar(3) NOT NULL CONSTRAINT ck_attendance_terminal_direction CHECK (direction IN ('IN', 'OUT')),
            is_active boolean NOT NULL DEFAULT true,
            last_seen_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS attendance_location_checks (
            id uuid PRIMARY KEY,
            employee_id uuid NOT NULL REFERENCES hr_employees(id) ON DELETE CASCADE,
            site_id uuid NOT NULL REFERENCES attendance_sites(id),
            lat numeric(10,7) NOT NULL,
            lng numeric(10,7) NOT NULL,
            accuracy_m numeric(8,1) NOT NULL,
            distance_m numeric(8,1) NOT NULL,
            fix_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_attendance_location_checks_open ON attendance_location_checks (employee_id, site_id) "
               "WHERE consumed_at IS NULL")
    op.execute("""
        CREATE TABLE IF NOT EXISTS attendance_punches (
            id uuid PRIMARY KEY,
            employee_id uuid NOT NULL REFERENCES hr_employees(id) ON DELETE CASCADE,
            site_id uuid NOT NULL REFERENCES attendance_sites(id),
            terminal_id uuid REFERENCES attendance_terminals(id),
            direction varchar(3) NOT NULL CONSTRAINT ck_attendance_punch_direction CHECK (direction IN ('IN', 'OUT')),
            punched_at timestamptz NOT NULL,
            work_date date NOT NULL,
            source varchar(10) NOT NULL CONSTRAINT ck_attendance_punch_source CHECK (source IN ('READER', 'EXCEPTION')),
            evidence_id uuid UNIQUE REFERENCES attendance_location_checks(id) ON DELETE SET NULL,
            accuracy_m numeric(8,1),
            distance_m numeric(8,1),
            request_id varchar(80),
            exception_id uuid,
            recorded_by uuid REFERENCES users(id) ON DELETE SET NULL,
            voided_at timestamptz,
            void_exception_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_attendance_punch_request UNIQUE (terminal_id, request_id))""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_attendance_punches_emp_day ON attendance_punches (employee_id, work_date)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS attendance_exceptions (
            id uuid PRIMARY KEY,
            kind varchar(5) NOT NULL CONSTRAINT ck_attendance_exception_kind CHECK (kind IN ('ADD', 'VOID')),
            employee_id uuid NOT NULL REFERENCES hr_employees(id) ON DELETE CASCADE,
            site_id uuid REFERENCES attendance_sites(id),
            punch_id uuid REFERENCES attendance_punches(id),
            direction varchar(3),
            punched_at timestamptz,
            reason text NOT NULL,
            status varchar(10) NOT NULL DEFAULT 'PENDING'
                CONSTRAINT ck_attendance_exception_status CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
            requested_by uuid REFERENCES users(id) ON DELETE SET NULL,
            decided_by uuid REFERENCES users(id) ON DELETE SET NULL,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now())""")
    bind = op.get_bind()
    company = T.ensure_default_company(bind)
    for t in TABLES:
        T.apply_tenant_table(bind, t, company)


def downgrade() -> None:
    bind = op.get_bind()
    for t in reversed(TABLES):
        T.forget_tenant_table(bind, t)
        op.execute(f"DROP TABLE IF EXISTS {t}")
