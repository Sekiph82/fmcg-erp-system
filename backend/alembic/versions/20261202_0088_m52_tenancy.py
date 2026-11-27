"""M52.S01.T017: multi-company row-level tenancy.

Every table that is not in app.db.tenancy.GLOBAL_TABLES becomes a tenant table: company_id NOT NULL (default
app_default_company_id(), i.e. the transaction's `app.company_id`, else the default company), an index, and FORCE ROW LEVEL SECURITY
with one policy. Existing rows are backfilled to the default company (created as "POVU" when the installation has none): the column
is added NOT NULL with a constant default, so populated tables are not rewritten. Business-key unique constraints become unique per
(company_id, key) under the same name. The original definitions are kept in m52_tenancy_log for the downgrade.

Downgrade: policies, defaults and the columns this migration added are removed; the unique definitions are restored (when the data
still allows it); company assignments that differ from the default company are archived first in
m52_company_assignments_archived_20261202_0088 (a company_id is evidence of ownership). Re-running either direction is harmless.
"""
from alembic import op
import sqlalchemy as sa

from app.db import tenancy as T

revision = "20261202_0088"
down_revision = "20261202_0087"
branch_labels = None
depends_on = None

ARCHIVE = "m52_company_assignments_archived_20261202_0088"


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("SELECT set_config('app.bypass_rls', 'on', true)")
    bind.exec_driver_sql("""CREATE TABLE IF NOT EXISTS m52_tenancy_log (
        kind varchar(30) NOT NULL, table_name varchar(120) NOT NULL, name varchar(120) NOT NULL, definition text NOT NULL,
        PRIMARY KEY (kind, table_name, name))""")
    default_id = T.ensure_default_company(bind)
    T.install_default_function(bind)
    T.grant_default_access(bind, default_id)
    # ~1000 tables with ~5 relations each: one transaction would hold more locks than max_locks_per_transaction allows (and starve
    # any later migration in the same run). Every statement below is idempotent, so it runs in autocommit; a failure is simply re-run.
    with op.get_context().autocommit_block():
        for table in T.tenant_tables(bind):
            state = T.apply_tenant_table(bind, table, default_id)
            if state == "added":
                T.log_change(bind, "added_column", table, "company_id", "")
            elif state == "was_nullable":
                T.log_change(bind, "was_nullable", table, "company_id", "")
            T.convert_uniques(bind, table)
            if table in T.NATURAL_PK_TABLES:
                T.convert_natural_pk(bind, table)


def _try(bind, sql: str) -> bool:
    try:
        bind.exec_driver_sql(sql)   # autocommit: a failed statement leaves nothing behind
        return True
    except Exception:   # noqa: BLE001 - e.g. the same key now exists in two companies: keep the per-company key
        return False


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("SELECT set_config('app.bypass_rls', 'on', true)")
    with op.get_context().autocommit_block():   # see upgrade(): too many relations for one transaction's lock table
        _downgrade(bind)


def _downgrade(bind) -> None:
    for (table,) in bind.execute(sa.text(
            "SELECT tablename FROM pg_policies WHERE schemaname = current_schema() AND policyname = :p"),
            {"p": T.POLICY}).all():
        T.remove_tenant_policy(bind, table)
    if not bind.execute(sa.text("SELECT to_regclass('m52_tenancy_log') IS NOT NULL")).scalar():
        return
    log = bind.execute(sa.text("SELECT kind, table_name, name, definition FROM m52_tenancy_log")).all()
    for kind, table, name, definition in log:
        t = T.q(table)
        if kind == "unique_constraint":
            bind.exec_driver_sql(f"ALTER TABLE {t} DROP CONSTRAINT IF EXISTS {T.q(name)}")
            if not _try(bind, f"ALTER TABLE {t} ADD CONSTRAINT {T.q(name)} {definition}"):
                bind.exec_driver_sql(f"ALTER TABLE {t} ADD CONSTRAINT {T.q(name)} UNIQUE (company_id, "
                                     f"{T._column_list(definition)})")
        elif kind == "primary_key":
            bind.exec_driver_sql(f"ALTER TABLE {t} DROP CONSTRAINT IF EXISTS {T.q(name)}")
            if not _try(bind, f"ALTER TABLE {t} ADD CONSTRAINT {T.q(name)} {definition}"):
                bind.exec_driver_sql(f"ALTER TABLE {t} ADD CONSTRAINT {T.q(name)} " + definition.replace("(", "(company_id, ", 1))
        elif kind == "unique_index":
            bind.exec_driver_sql(f"DROP INDEX IF EXISTS {T.q(name)}")
            if not _try(bind, definition):
                bind.exec_driver_sql(definition.replace("(", "(company_id, ", 1))
    default_id = bind.execute(sa.text("SELECT id FROM companies ORDER BY is_default DESC, is_active DESC, created_at, id LIMIT 1")).scalar()
    bind.exec_driver_sql(f"CREATE TABLE IF NOT EXISTS {ARCHIVE} (table_name text NOT NULL, row_key jsonb NOT NULL, company_id uuid NOT NULL)")
    for kind, table, name, definition in log:
        if kind not in ("added_column", "was_nullable"):
            continue
        t = T.q(table)
        if kind == "added_column":
            pk = bind.execute(sa.text(
                "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
                "WHERE i.indrelid = CAST(:t AS regclass) AND i.indisprimary ORDER BY a.attnum"), {"t": t}).scalars().all()
            if pk:
                key = ", ".join(f"'{c}', {T.q(c)}" for c in pk)
                bind.exec_driver_sql(
                    f"INSERT INTO {ARCHIVE} SELECT '{table}', jsonb_build_object({key}), company_id FROM {t} "
                    f"WHERE company_id IS DISTINCT FROM '{default_id}'::uuid")
            bind.exec_driver_sql(f"ALTER TABLE {t} DROP COLUMN IF EXISTS company_id")
        else:   # the column pre-dates this migration: back to what it was (nullable, no default)
            bind.exec_driver_sql(f"ALTER TABLE {t} ALTER COLUMN company_id DROP DEFAULT")
            bind.exec_driver_sql(f"ALTER TABLE {t} ALTER COLUMN company_id DROP NOT NULL")
    bind.exec_driver_sql(f"DROP FUNCTION IF EXISTS {T.DEFAULT_FN}() CASCADE")
    bind.exec_driver_sql("DROP TABLE IF EXISTS m52_tenancy_log")
