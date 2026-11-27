"""M52.S01.T018 gate remediation (final review of 23f8c00).

* R1: the application role can only READ m52_resolver_keys, m52_tenancy_log and alembic_version; app_resolve_company hard-codes the
  allow-list (a table edit cannot widen it).
* R2: app_resolve_company compares in the column's native type ($1 cast to atttypid::regtype; unsupported types are refused), so the
  existing indexes are used instead of a `col::text` scan.
* R3: auth_impersonations.company_id pins an impersonation session to the company it started in.
* R4: REVOKE CREATE ON SCHEMA public FROM PUBLIC; every SECURITY DEFINER function runs with search_path = pg_catalog, pg_temp and
  schema-qualified names.

The app role is APP_DB_USER (default erp_app); scripts/ensure_app_role.py applies the same revokes. Downgrade restores the 0090 functions,
the DML grants and (PostgreSQL < 15 only) CREATE on public.
"""
import importlib.util
import os
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.db import tenancy as T

revision = "20261202_0091"
down_revision = "20261202_0090"
branch_labels = None
depends_on = None

DEFINER = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp"
SAFE_TYPES = "('uuid', 'text', 'character varying', 'integer', 'bigint')"


def _fn_resolve() -> str:
    keys = ", ".join(f"('{t}', '{c}')" for t, c in T.RESOLVER_KEYS)
    return f"""
CREATE OR REPLACE FUNCTION public.app_resolve_company(tbl text, col text, val text) RETURNS uuid[] {DEFINER} AS $f$
DECLARE out uuid[]; typ text;
BEGIN
  IF val IS NULL OR val = '' OR NOT EXISTS (SELECT 1 FROM (VALUES {keys}) k(t, c) WHERE k.t = tbl AND k.c = col) THEN
    RETURN ARRAY[]::uuid[];
  END IF;
  SELECT a.atttypid::pg_catalog.regtype::text INTO typ FROM pg_catalog.pg_attribute a
   WHERE a.attrelid = pg_catalog.to_regclass('public.' || pg_catalog.quote_ident(tbl)) AND a.attname = col AND a.attnum > 0 AND NOT a.attisdropped;
  IF typ IS NULL OR typ NOT IN {SAFE_TYPES} THEN
    RETURN ARRAY[]::uuid[];
  END IF;
  BEGIN
    EXECUTE format('SELECT coalesce(array_agg(c), ARRAY[]::uuid[]) FROM (SELECT DISTINCT company_id c FROM public.%I WHERE %I = $1::%s LIMIT 2) s',
                   tbl, col, typ) INTO out USING val;
  EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN
    RETURN ARRAY[]::uuid[];   -- the value is not a valid uuid / integer: it cannot match
  END;
  RETURN out;
END $f$"""


FN_DOMAIN = f"""
CREATE OR REPLACE FUNCTION public.app_company_by_domain(hosts text[]) RETURNS uuid[] {DEFINER} AS $f$
BEGIN
  RETURN coalesce((SELECT array_agg(c) FROM (SELECT DISTINCT company_id c FROM public.cms_sites WHERE lower(domain) = ANY(hosts) LIMIT 2) s), ARRAY[]::uuid[]);
END $f$"""
FN_PLATFORM = f"""
CREATE OR REPLACE FUNCTION public.app_platform_config_put(k text, v text, cat text, descr text) RETURNS void {DEFINER} AS $f$
BEGIN
  IF k <> 'web_push.vapid' THEN   -- the only genuinely platform-wide key
    RAISE EXCEPTION 'app_platform_config_put: % is not a platform key', k;
  END IF;
  INSERT INTO public.system_configs (id, key, value, category, description, is_editable, company_id, created_at, updated_at)
  VALUES (gen_random_uuid(), k, v, cat::public.configcategory, descr, false, NULL, now(), now()) ON CONFLICT DO NOTHING;
END $f$"""
FN_REFS = f"""
CREATE OR REPLACE FUNCTION public.app_check_company_refs() RETURNS trigger {DEFINER} AS $f$
DECLARE pair text; col text; ref text; v uuid; rc uuid;
BEGIN
  FOREACH pair IN ARRAY TG_ARGV LOOP
    col := split_part(pair, ':', 1); ref := split_part(pair, ':', 2);
    EXECUTE format('SELECT ($1).%I', col) INTO v USING NEW;
    IF v IS NOT NULL THEN
      EXECUTE format('SELECT company_id FROM public.%I WHERE id = $1', ref) INTO rc USING v;
      IF rc IS NOT NULL AND rc IS DISTINCT FROM NEW.company_id THEN
        RAISE EXCEPTION 'cross-company reference: %.% points at a % row of another company', TG_TABLE_NAME, col, ref
          USING ERRCODE = '23514', CONSTRAINT = 'cross_company_reference';
      END IF;
    END IF;
  END LOOP;
  RETURN NEW;
END $f$"""
FN_GUARD = f"""
CREATE OR REPLACE FUNCTION public.app_guard_company_change() RETURNS trigger {DEFINER} AS $f$
DECLARE pair text; child text; col text; hit int;
BEGIN
  IF OLD.company_id IS DISTINCT FROM NEW.company_id THEN
    FOREACH pair IN ARRAY TG_ARGV LOOP
      child := split_part(pair, ':', 1); col := split_part(pair, ':', 2);
      EXECUTE format('SELECT 1 FROM public.%I WHERE %I = $1 LIMIT 1', child, col) INTO hit USING OLD.id;
      IF hit IS NOT NULL THEN
        RAISE EXCEPTION 'cannot move a % row to another company: % rows still reference it', TG_TABLE_NAME, child
          USING ERRCODE = '23514', CONSTRAINT = 'cross_company_reference';
      END IF;
    END LOOP;
  END IF;
  RETURN NEW;
END $f$"""


def _app_role() -> str:
    return os.environ.get("APP_DB_USER", "erp_app")


def upgrade() -> None:
    bind = op.get_bind()
    for fn in (_fn_resolve(), FN_DOMAIN, FN_PLATFORM, FN_REFS, FN_GUARD):
        bind.exec_driver_sql(fn)
    bind.exec_driver_sql("ALTER TABLE auth_impersonations ADD COLUMN IF NOT EXISTS company_id uuid REFERENCES companies(id) ON DELETE CASCADE")
    bind.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    T.revoke_app_role_writes(bind, _app_role())


def downgrade() -> None:
    bind = op.get_bind()
    spec = importlib.util.spec_from_file_location("m52_0090", Path(__file__).with_name("20261202_0090_m52_tenancy_no_bypass.py"))
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    for fn in (old.FN_RESOLVE, old.FN_DOMAIN, old.FN_PLATFORM, old.FN_REFS, old.FN_GUARD):
        bind.exec_driver_sql(fn)
    bind.exec_driver_sql("ALTER TABLE auth_impersonations DROP COLUMN IF EXISTS company_id")
    if bind.execute(sa.text("SELECT current_setting('server_version_num')::int < 150000")).scalar():   # 15+ never granted it by default
        bind.exec_driver_sql("GRANT CREATE ON SCHEMA public TO PUBLIC")
    role = _app_role()
    if bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
        for t in T.APP_ROLE_READONLY:
            if bind.execute(sa.text("SELECT to_regclass(:t)"), {"t": T.q(t)}).scalar():
                bind.exec_driver_sql(f"GRANT INSERT, UPDATE, DELETE, TRUNCATE ON {T.q(t)} TO {T.q(role)}")
