"""M52.S01.T017 second review: the application role can no longer step outside its company.

* Every cross-company operation becomes a SECURITY DEFINER function owned by the migration role (superuser or BYPASSRLS):
  app_resolve_company (token / slug / provider id -> company, allow-listed in m52_resolver_keys), app_company_by_domain,
  app_platform_config_put (platform rows of system_configs), and the reference guards below.
* The `app.bypass_rls` term is removed from every policy: nothing the API role can set bypasses RLS.
* Reference guards: the BEFORE INSERT trigger stays; the UPDATE trigger fires only when a foreign-key column or company_id changed;
  a new trigger on the referenced (parent) tables refuses moving a row to another company while children still reference it.

The migration role must be a superuser or hold BYPASSRLS (its functions run with its rights). Downgrade restores the bypass term.
"""
from alembic import op
import sqlalchemy as sa

from app.db import tenancy as T

revision = "20261202_0090"
down_revision = "20261202_0089"
branch_labels = None
depends_on = None

CHECKED = ("customers", "suppliers", "products", "warehouses", "chart_of_accounts", "invoices", "invoice_lines", "sales_orders", "so_lines",
           "purchase_orders", "po_lines", "shipments", "shipment_lines", "payments", "purchase_payments", "purchase_invoices",
           "purchase_invoice_lines", "journal_entries", "journal_lines", "goods_receipts", "grn_lines", "stocks", "stock_movements",
           "quotations", "quotation_lines", "return_orders", "return_lines", "cost_centers", "accounting_periods", "supplier_payments")
DEFINER = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp"

FN_RESOLVE = f"""
CREATE OR REPLACE FUNCTION app_resolve_company(tbl text, col text, val text) RETURNS uuid[] {DEFINER} AS $f$
DECLARE out uuid[];
BEGIN
  IF val IS NULL OR val = '' OR NOT EXISTS (SELECT 1 FROM m52_resolver_keys k WHERE k.table_name = tbl AND k.column_name = col) THEN
    RETURN ARRAY[]::uuid[];
  END IF;
  EXECUTE format('SELECT coalesce(array_agg(c), ARRAY[]::uuid[]) FROM (SELECT DISTINCT company_id c FROM %I WHERE %I::text = $1 LIMIT 2) s', tbl, col)
    INTO out USING val;
  RETURN out;
END $f$"""
FN_DOMAIN = f"""
CREATE OR REPLACE FUNCTION app_company_by_domain(hosts text[]) RETURNS uuid[] {DEFINER} AS $f$
BEGIN
  RETURN coalesce((SELECT array_agg(c) FROM (SELECT DISTINCT company_id c FROM cms_sites WHERE lower(domain) = ANY(hosts) LIMIT 2) s), ARRAY[]::uuid[]);
END $f$"""
FN_PLATFORM = f"""
CREATE OR REPLACE FUNCTION app_platform_config_put(k text, v text, cat text, descr text) RETURNS void {DEFINER} AS $f$
BEGIN
  IF k <> 'web_push.vapid' THEN   -- the only genuinely platform-wide key
    RAISE EXCEPTION 'app_platform_config_put: % is not a platform key', k;
  END IF;
  INSERT INTO system_configs (id, key, value, category, description, is_editable, company_id, created_at, updated_at)
  VALUES (gen_random_uuid(), k, v, cat::configcategory, descr, false, NULL, now(), now()) ON CONFLICT DO NOTHING;
END $f$"""
FN_REFS = f"""
CREATE OR REPLACE FUNCTION app_check_company_refs() RETURNS trigger {DEFINER} AS $f$
DECLARE pair text; col text; ref text; v uuid; rc uuid;
BEGIN
  FOREACH pair IN ARRAY TG_ARGV LOOP
    col := split_part(pair, ':', 1); ref := split_part(pair, ':', 2);
    EXECUTE format('SELECT ($1).%I', col) INTO v USING NEW;
    IF v IS NOT NULL THEN
      EXECUTE format('SELECT company_id FROM %I WHERE id = $1', ref) INTO rc USING v;
      IF rc IS NOT NULL AND rc IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'cross-company reference: %.% points at a % row of another company', TG_TABLE_NAME, col, ref
          USING ERRCODE = '23514', CONSTRAINT = 'cross_company_reference';
      END IF;
    END IF;
  END LOOP;
  RETURN NEW;
END $f$"""
FN_GUARD = f"""
CREATE OR REPLACE FUNCTION app_guard_company_change() RETURNS trigger {DEFINER} AS $f$
DECLARE pair text; child text; col text; hit int;
BEGIN
  IF OLD.company_id IS DISTINCT FROM NEW.company_id THEN
    FOREACH pair IN ARRAY TG_ARGV LOOP
      child := split_part(pair, ':', 1); col := split_part(pair, ':', 2);
      EXECUTE format('SELECT 1 FROM %I WHERE %I = $1 LIMIT 1', child, col) INTO hit USING OLD.id;
      IF hit IS NOT NULL THEN
        RAISE EXCEPTION 'cannot move a % row to another company: % rows still reference it', TG_TABLE_NAME, child
          USING ERRCODE = '23514', CONSTRAINT = 'cross_company_reference';
      END IF;
    END LOOP;
  END IF;
  RETURN NEW;
END $f$"""
# 0089's trigger function (restored by the downgrade)
OLD_REFS = """
CREATE OR REPLACE FUNCTION app_check_company_refs() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE pair text; col text; ref text; v uuid; rc uuid; prev text;
BEGIN
  prev := coalesce(current_setting('app.bypass_rls', true), 'off');
  PERFORM set_config('app.bypass_rls', 'on', true);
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
END $f$"""


def _fk_pairs(bind, table: str) -> list[tuple[str, str]]:
    rows = bind.execute(sa.text("""
        SELECT a.attname, cr.relname, ra.attname
        FROM pg_constraint k
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
        JOIN pg_class cr ON cr.oid = k.confrelid
        JOIN pg_attribute ra ON ra.attrelid = k.confrelid AND ra.attnum = k.confkey[1]
        WHERE k.contype = 'f' AND array_length(k.conkey, 1) = 1 AND k.conrelid = CAST(:t AS regclass)"""), {"t": T.q(table)}).all()
    return [(c, r) for c, r, rc in rows if rc == "id" and T.is_tenant(r)]


def _has(bind, table: str) -> bool:
    return bool(bind.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar())


def upgrade() -> None:
    bind = op.get_bind()
    ok = bind.execute(sa.text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar()
    if not ok:
        raise RuntimeError("The migration role must be a superuser or hold BYPASSRLS: the SECURITY DEFINER functions of the tenancy "
                           "layer run with its rights (docs/MULTI_COMPANY.md).")
    bind.exec_driver_sql("CREATE TABLE IF NOT EXISTS m52_resolver_keys (table_name text NOT NULL, column_name text NOT NULL, "
                         "PRIMARY KEY (table_name, column_name))")
    for t, c in T.RESOLVER_KEYS:
        bind.execute(sa.text("INSERT INTO m52_resolver_keys VALUES (:t, :c) ON CONFLICT DO NOTHING"), {"t": t, "c": c})
    for fn in (FN_RESOLVE, FN_DOMAIN, FN_PLATFORM, FN_REFS, FN_GUARD):
        bind.exec_driver_sql(fn)
    with op.get_context().autocommit_block():
        parents: dict[str, list[str]] = {}
        for table in CHECKED:
            if not _has(bind, table):
                continue
            pairs = _fk_pairs(bind, table)
            for trg in ("tr_company_refs", "tr_company_refs_upd"):
                bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {trg} ON {T.q(table)}")
            if not pairs:
                continue
            args = ", ".join("'" + f"{c}:{r}" + "'" for c, r in pairs)
            bind.exec_driver_sql(f"CREATE TRIGGER tr_company_refs BEFORE INSERT ON {T.q(table)} "
                                 f"FOR EACH ROW EXECUTE FUNCTION app_check_company_refs({args})")
            cols = ["company_id"] + [c for c, _ in pairs]
            when = " OR ".join(f"OLD.{T.q(c)} IS DISTINCT FROM NEW.{T.q(c)}" for c in cols)
            bind.exec_driver_sql(f"CREATE TRIGGER tr_company_refs_upd BEFORE UPDATE OF {', '.join(T.q(c) for c in cols)} ON {T.q(table)} "
                                 f"FOR EACH ROW WHEN ({when}) EXECUTE FUNCTION app_check_company_refs({args})")
            for c, r in pairs:
                parents.setdefault(r, []).append(f"{table}:{c}")
        for parent, kids in parents.items():
            bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS tr_company_guard ON {T.q(parent)}")
            args = ", ".join("'" + k + "'" for k in kids)
            bind.exec_driver_sql(f"CREATE TRIGGER tr_company_guard BEFORE UPDATE OF company_id ON {T.q(parent)} FOR EACH ROW "
                                 f"WHEN (OLD.company_id IS DISTINCT FROM NEW.company_id) EXECUTE FUNCTION app_guard_company_change({args})")
        # policies without the bypass term
        for table in T.tenant_tables(bind):
            t = T.q(table)
            bind.exec_driver_sql(f"DROP POLICY IF EXISTS {T.POLICY} ON {t}")
            bind.exec_driver_sql(f"CREATE POLICY {T.POLICY} ON {t} USING ({T._PREDICATE}) WITH CHECK ({T._PREDICATE})")
        mine = f"company_id = {T._SETTING}"
        for pol in ("sc_select", "sc_insert", "sc_update", "sc_delete"):
            bind.exec_driver_sql(f"DROP POLICY IF EXISTS {pol} ON system_configs")
        bind.exec_driver_sql(f"CREATE POLICY sc_select ON system_configs FOR SELECT USING ({mine} OR company_id IS NULL)")
        bind.exec_driver_sql(f"CREATE POLICY sc_insert ON system_configs FOR INSERT WITH CHECK ({mine})")
        bind.exec_driver_sql(f"CREATE POLICY sc_update ON system_configs FOR UPDATE USING ({mine}) WITH CHECK ({mine})")
        bind.exec_driver_sql(f"CREATE POLICY sc_delete ON system_configs FOR DELETE USING ({mine})")


def downgrade() -> None:
    bind = op.get_bind()
    old = f"current_setting('app.bypass_rls', true) = 'on' OR company_id = {T._SETTING}"
    with op.get_context().autocommit_block():
        for (table,) in bind.execute(sa.text("SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                             "WHERE t.tgname IN ('tr_company_refs_upd', 'tr_company_guard')")).all():
            for trg in ("tr_company_refs_upd", "tr_company_guard"):
                bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {trg} ON {T.q(table)}")
        bind.exec_driver_sql(OLD_REFS)
        for (table,) in bind.execute(sa.text("SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                             "WHERE t.tgname = 'tr_company_refs'")).all():
            args = bind.execute(sa.text("SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t WHERE t.tgname = 'tr_company_refs' "
                                        "AND t.tgrelid = CAST(:t AS regclass)"), {"t": T.q(table)}).scalar()
            bind.exec_driver_sql(f"DROP TRIGGER tr_company_refs ON {T.q(table)}")
            bind.exec_driver_sql(args.replace("BEFORE INSERT", "BEFORE INSERT OR UPDATE", 1))
        for fn in ("app_guard_company_change()", "app_resolve_company(text, text, text)", "app_company_by_domain(text[])",
                   "app_platform_config_put(text, text, text, text)"):
            bind.exec_driver_sql(f"DROP FUNCTION IF EXISTS {fn}")
        bind.exec_driver_sql("DROP TABLE IF EXISTS m52_resolver_keys")
        for table in T.tenant_tables(bind):
            t = T.q(table)
            bind.exec_driver_sql(f"DROP POLICY IF EXISTS {T.POLICY} ON {t}")
            bind.exec_driver_sql(f"CREATE POLICY {T.POLICY} ON {t} USING ({old}) WITH CHECK ({old})")
        mine = f"current_setting('app.bypass_rls', true) = 'on' OR company_id = {T._SETTING}"
        for pol in ("sc_select", "sc_insert", "sc_update", "sc_delete"):
            bind.exec_driver_sql(f"DROP POLICY IF EXISTS {pol} ON system_configs")
        bind.exec_driver_sql(f"CREATE POLICY sc_select ON system_configs FOR SELECT USING ({mine} OR company_id IS NULL)")
        bind.exec_driver_sql(f"CREATE POLICY sc_insert ON system_configs FOR INSERT WITH CHECK ({mine})")
        bind.exec_driver_sql(f"CREATE POLICY sc_update ON system_configs FOR UPDATE USING ({mine}) WITH CHECK ({mine})")
        bind.exec_driver_sql(f"CREATE POLICY sc_delete ON system_configs FOR DELETE USING ({mine})")
