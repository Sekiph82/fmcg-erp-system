# M52 final independent review (Opus, read-only), candidate 23f8c00, range e4c2097..23f8c00

**Verdict: ACCEPT_WITH_FIXES.** No High findings. The round-3 tenancy fixes are verified:
- SECURITY DEFINER functions have a fixed search_path.
- No bypass is left in the app.
- All 12 jobs run per company.
- Superuser creation is blocked.
- SSO roles are per company.
- There is no `.env` credential fallback for other companies.
- The dev and prod compose stacks start with a migrate step.

## Medium
- **M1.** `erp_app` has DML on `m52_resolver_keys` and `m52_tenancy_log`, so it can extend the resolver allow-list and turn `app_resolve_company` into a cross-company oracle.
- **M2.** `app_resolve_company` compares `%I::text = $1`, so uuid lookups scan the whole table. The public tracking pixel and portal requests become an unauthenticated CPU amplifier.
- **M3.** The impersonation ceiling is checked only in the active company. The session is not pinned to a company, so switching to another company escalates rights.

## Low
- **L1.** REVOKE CREATE ON SCHEMA public; schema-qualify the definer calls.
- **L2.** web_push vapid lookup must filter `company_id IS NULL`, and the key must be reserved.
- **L3.** `_by_secret` ignores the default company's `.env` callback secrets.
- **L4.** `query_status` holds `FOR UPDATE` across the Daraja HTTP call.
- **L5.** Cross-company existence oracle via the trigger message. Accepted.

## Weak tests
- `assert grants >= 0` proves nothing.
- `finance/accounts` accepts a 404 as a pass.
- No test that `erp_app` cannot write the resolver keys or call `app_platform_config_put` with another key.
