"""M52.S01.T017 remediation after the independent review of the tenancy work.

* H1  user_role gets company_id: roles are assigned per company (NULL = all companies: superusers and anything not backfilled).
      Existing assignments of users with company access are copied to each of their companies and the NULL row is removed.
* H2  system_configs gets company_id: NULL = platform default, a company row overrides it. Everything that is company business
      configuration or a credential (all keys except the shared web-push key) moves to the default company. RLS: every company reads
      its own rows plus the platform rows; only its own rows are writable.
* H3  web_identities: the visitor-hash key becomes (company_id, visitor_hash).
* M1  a trigger rejects a row that references a row of ANOTHER company (the main business tables, every foreign key to a tenant table).

Downgrade: removes the triggers and function; system_configs rows of several companies for one key are archived (non-default company
copies) in m52_system_configs_archived_20261202_0089 before the unique key is restored; per-company role assignments are merged
into all-company assignments (a user then holds the union of their roles in every company: review before downgrading).
"""
from alembic import op
import sqlalchemy as sa

from app.db import tenancy as T

revision = "20261202_0089"
down_revision = "20261202_0088"
branch_labels = None
depends_on = None

NIL = "00000000-0000-0000-0000-000000000000"
PLATFORM_KEYS = ("web_push.vapid",)
CHECKED = ("customers", "suppliers", "products", "warehouses", "chart_of_accounts", "invoices", "invoice_lines", "sales_orders", "so_lines",
           "purchase_orders", "po_lines", "shipments", "shipment_lines", "payments", "purchase_payments", "purchase_invoices",
           "purchase_invoice_lines", "journal_entries", "journal_lines", "goods_receipts", "grn_lines", "stocks", "stock_movements",
           "quotations", "quotation_lines", "return_orders", "return_lines", "cost_centers", "accounting_periods", "supplier_payments")

TRIGGER_FN = """
CREATE OR REPLACE FUNCTION app_check_company_refs() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE pair text; col text; ref text; v uuid; rc uuid; prev text;
BEGIN
  prev := coalesce(current_setting('app.bypass_rls', true), 'off');
  PERFORM set_config('app.bypass_rls', 'on', true);   -- the referenced row may belong to another company: look at it anyway
  FOREACH pair IN ARRAY TG_ARGV LOOP
    col := split_part(pair, ':', 1); ref := split_part(pair, ':', 2);
    EXECUTE format('SELECT ($1).%I', col) INTO v USING NEW;
    IF v IS NOT NULL THEN
      EXECUTE format('SELECT company_id FROM %I WHERE id = $1', ref) INTO rc USING v;
      IF rc IS NOT NULL AND rc IS DISTINCT FROM NEW.company_id THEN
        PERFORM set_config('app.bypass_rls', prev, true);
        RAISE EXCEPTION 'cross-company reference: %.% points at a % row of another company', TG_TABLE_NAME, col, ref
          USING ERRCODE = '23514', CONSTRAINT = 'cross_company_reference';
      END IF;
    END IF;
  END LOOP;
  PERFORM set_config('app.bypass_rls', prev, true);
  RETURN NEW;
END $f$
"""


def _fk_pairs(bind, table: str) -> list[str]:
    """`column:referenced_table` for every single-column foreign key of `table` that points at the `id` of a tenant table."""
    rows = bind.execute(sa.text("""
        SELECT a.attname, cr.relname, ra.attname
        FROM pg_constraint k
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
        JOIN pg_class cr ON cr.oid = k.confrelid
        JOIN pg_attribute ra ON ra.attrelid = k.confrelid AND ra.attnum = k.confkey[1]
        WHERE k.contype = 'f' AND array_length(k.conkey, 1) = 1 AND k.conrelid = CAST(:t AS regclass)"""), {"t": T.q(table)}).all()
    return [f"{c}:{r}" for c, r, rc in rows if rc == "id" and T.is_tenant(r)]


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("SELECT set_config('app.bypass_rls', 'on', true)")
    default_id = T.ensure_default_company(bind)

    # ── H1 user_role.company_id ──
    bind.exec_driver_sql("ALTER TABLE user_role ADD COLUMN IF NOT EXISTS company_id uuid REFERENCES companies(id) ON DELETE CASCADE")
    bind.exec_driver_sql("ALTER TABLE user_role DROP CONSTRAINT IF EXISTS user_role_pkey")
    bind.exec_driver_sql(f"CREATE UNIQUE INDEX IF NOT EXISTS uq_user_role_company ON user_role (user_id, role_id, coalesce(company_id, '{NIL}'::uuid))")
    bind.exec_driver_sql("""
        INSERT INTO user_role (user_id, role_id, company_id)
        SELECT ur.user_id, ur.role_id, a.company_id FROM user_role ur
        JOIN users u ON u.id = ur.user_id AND NOT u.is_superuser
        JOIN user_company_access a ON a.user_id = ur.user_id
        WHERE ur.company_id IS NULL
        ON CONFLICT DO NOTHING""")
    bind.exec_driver_sql("""
        DELETE FROM user_role ur WHERE ur.company_id IS NULL
          AND EXISTS (SELECT 1 FROM users u WHERE u.id = ur.user_id AND NOT u.is_superuser)
          AND EXISTS (SELECT 1 FROM user_company_access a WHERE a.user_id = ur.user_id)""")

    # ── H2 system_configs: platform default + per-company override ──
    bind.exec_driver_sql("ALTER TABLE system_configs ADD COLUMN IF NOT EXISTS company_id uuid REFERENCES companies(id) ON DELETE CASCADE")
    keys = ", ".join(f"'{k}'" for k in PLATFORM_KEYS)
    bind.exec_driver_sql(f"UPDATE system_configs SET company_id = '{default_id}'::uuid WHERE company_id IS NULL AND key NOT IN ({keys})")
    for (name,) in bind.execute(sa.text(
            "SELECT i.relname FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid "
            "WHERE t.relname = 'system_configs' AND x.indisunique AND NOT x.indisprimary AND x.indnatts = 1 "
            "AND (SELECT attname FROM pg_attribute WHERE attrelid = t.oid AND attnum = x.indkey[0]) = 'key'")).all():
        con = bind.execute(sa.text("SELECT conname FROM pg_constraint WHERE conname = :n AND contype = 'u'"), {"n": name}).first()
        bind.exec_driver_sql(f"ALTER TABLE system_configs DROP CONSTRAINT {T.q(name)}" if con else f"DROP INDEX {T.q(name)}")
    bind.exec_driver_sql(f"ALTER TABLE system_configs ALTER COLUMN company_id SET DEFAULT {T.DEFAULT_FN}()")   # platform rows say NULL explicitly
    bind.exec_driver_sql(f"CREATE UNIQUE INDEX IF NOT EXISTS uq_system_configs_company_key ON system_configs (coalesce(company_id, '{NIL}'::uuid), key)")
    bind.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_system_configs_company_id ON system_configs (company_id)")
    bind.exec_driver_sql("ALTER TABLE system_configs ENABLE ROW LEVEL SECURITY")
    bind.exec_driver_sql("ALTER TABLE system_configs FORCE ROW LEVEL SECURITY")
    mine = f"current_setting('app.bypass_rls', true) = 'on' OR company_id = {T._SETTING}"
    for pol in ("tenant_isolation", "sc_select", "sc_insert", "sc_update", "sc_delete"):
        bind.exec_driver_sql(f"DROP POLICY IF EXISTS {pol} ON system_configs")
    bind.exec_driver_sql(f"CREATE POLICY sc_select ON system_configs FOR SELECT USING ({mine} OR company_id IS NULL)")
    bind.exec_driver_sql(f"CREATE POLICY sc_insert ON system_configs FOR INSERT WITH CHECK ({mine})")
    bind.exec_driver_sql(f"CREATE POLICY sc_update ON system_configs FOR UPDATE USING ({mine}) WITH CHECK ({mine})")
    bind.exec_driver_sql(f"CREATE POLICY sc_delete ON system_configs FOR DELETE USING ({mine})")

    # ── M1 cross-company reference guard ──
    bind.exec_driver_sql(TRIGGER_FN)
    with op.get_context().autocommit_block():
        bind.exec_driver_sql("SELECT set_config('app.bypass_rls', 'on', false)")
        if bind.execute(sa.text("SELECT to_regclass('web_identities') IS NOT NULL")).scalar():   # H3
            T.convert_natural_pk(bind, "web_identities")
        for table in CHECKED:
            if not bind.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar():
                continue
            pairs = _fk_pairs(bind, table)
            bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS tr_company_refs ON {T.q(table)}")
            if pairs:
                args = ", ".join("'" + p + "'" for p in pairs)
                bind.exec_driver_sql(f"CREATE TRIGGER tr_company_refs BEFORE INSERT OR UPDATE ON {T.q(table)} "
                                     f"FOR EACH ROW EXECUTE FUNCTION app_check_company_refs({args})")


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("SELECT set_config('app.bypass_rls', 'on', true)")
    with op.get_context().autocommit_block():
        bind.exec_driver_sql("SELECT set_config('app.bypass_rls', 'on', false)")
        T.downgrade_preflight(bind)   # a downgrade through 0088 must not start (and half-finish) when 0088 would refuse
        clash = bind.execute(sa.text("""
            SELECT p.key FROM system_configs p JOIN system_configs d ON d.key = p.key AND d.company_id IS NOT NULL
            WHERE p.company_id IS NULL AND d.company_id = (SELECT id FROM companies ORDER BY is_default DESC, is_active DESC, created_at, id LIMIT 1)""")).scalars().all()
        if clash:   # one global row per key is the 0088 shape: a platform row and the default company's own row cannot both stay
            raise RuntimeError("Cannot downgrade 20261202_0089: these system_configs keys exist both as a platform row and as the default "
                               "company's own row (" + ", ".join(sorted(set(clash))) + "). Delete one of the two and run again. Nothing was changed.")
        for (table,) in bind.execute(sa.text("SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                             "WHERE t.tgname = 'tr_company_refs'")).all():
            bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS tr_company_refs ON {T.q(table)}")
        bind.exec_driver_sql("DROP FUNCTION IF EXISTS app_check_company_refs()")
        # system_configs: back to one global row per key (other companies' copies are archived first)
        archive = "m52_system_configs_archived_20261202_0089"
        bind.exec_driver_sql(f"CREATE TABLE IF NOT EXISTS {archive} AS SELECT * FROM system_configs WHERE false")
        # named columns: an archive left by an earlier downgrade cycle can have another column order than the re-upgraded table
        cols = ", ".join(T.q(c) for c in bind.execute(sa.text(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :a "
            "AND column_name IN (SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'system_configs') ORDER BY ordinal_position"), {"a": archive}).scalars().all())
        bind.exec_driver_sql(f"""
            INSERT INTO {archive} ({cols}) SELECT {cols} FROM system_configs s WHERE s.company_id IS NOT NULL AND s.company_id <> (
              SELECT id FROM companies ORDER BY is_default DESC, is_active DESC, created_at, id LIMIT 1)""")
        bind.exec_driver_sql("""
            DELETE FROM system_configs s WHERE s.company_id IS NOT NULL AND s.company_id <> (
              SELECT id FROM companies ORDER BY is_default DESC, is_active DESC, created_at, id LIMIT 1)""")
        for pol in ("sc_select", "sc_insert", "sc_update", "sc_delete"):
            bind.exec_driver_sql(f"DROP POLICY IF EXISTS {pol} ON system_configs")
        bind.exec_driver_sql("ALTER TABLE system_configs NO FORCE ROW LEVEL SECURITY")
        bind.exec_driver_sql("ALTER TABLE system_configs DISABLE ROW LEVEL SECURITY")
        bind.exec_driver_sql("DROP INDEX IF EXISTS uq_system_configs_company_key")
        bind.exec_driver_sql("ALTER TABLE system_configs DROP COLUMN IF EXISTS company_id")
        bind.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS ix_system_configs_key_unique ON system_configs (key)")
        # user_role: per-company assignments are merged into all-company assignments
        bind.exec_driver_sql("""
            INSERT INTO user_role (user_id, role_id, company_id)
            SELECT DISTINCT user_id, role_id, NULL::uuid FROM user_role WHERE company_id IS NOT NULL
            ON CONFLICT DO NOTHING""")
        bind.exec_driver_sql("DELETE FROM user_role WHERE company_id IS NOT NULL")
        bind.exec_driver_sql("DROP INDEX IF EXISTS uq_user_role_company")
        bind.exec_driver_sql("ALTER TABLE user_role DROP COLUMN IF EXISTS company_id")
        bind.exec_driver_sql("ALTER TABLE user_role DROP CONSTRAINT IF EXISTS user_role_pkey")
        bind.exec_driver_sql("ALTER TABLE user_role ADD PRIMARY KEY (user_id, role_id)")
