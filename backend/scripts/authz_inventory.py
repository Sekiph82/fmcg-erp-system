"""M52.S01.T006 authorization inventory: every APIRoute of the real app with its guards, and the risk flags.

Usage (no DB is contacted; the app is only imported):
  python backend/scripts/authz_inventory.py [--out coordination/milestones/M52/authz]
Writes route_inventory.json and route_inventory_summary.md. Importable: build_inventory() -> list[dict].
"""
from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from fastapi import APIRouter  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402

from app.core.deps import get_current_user  # noqa: E402
from app.core.external_auth import get_portal_user, get_supplier_user  # noqa: E402
from app.services.ecosystem_identity import get_service_principal  # noqa: E402  M57.S03 service-account realm
from app.core.module_registry import PUBLIC_ROUTES, register_endpoint_routes, register_module_routes  # noqa: E402
from app.core.route_guard import _OWN_CHECK, _body_source  # noqa: E402

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
HELPER_CHECK = re.compile(
    r"\b(_require_\w+|_gate|_guard|_admin|_editor|_approver|_may_\w+|_staff_access|_need\w*|_visible|_manage_access|"
    r"_superuser\w*|_assert_\w+|_authorize\w*|_check_\w*access\w*|_can_\w+|_my_\w+|_own\w*|_van_access\w*|"
    r"require_van\w*|ensure_\w+|authorize_\w+|assert_\w+_access)\s*\(")
EXPORT_PATH = re.compile(r"export|\.csv|xlsx|download|/pdf|\.pdf|dump|backup", re.I)
CALLBACK_PATH = re.compile(r"callback|webhook|ipn|notify|/events?\b|inbound|provider", re.I)
SIGNATURE_CHECK = re.compile(r"hmac|compare_digest|verify_\w*|signature|X-Hub|secret|token|bearer|check_\w*secret", re.I)
MOBILE_PATH = re.compile(r"^/(field-app|field|mobile|van-sales|moto-sales|driver|pwa|offline|dsd|route-sales)", re.I)
IMPERSONATION = re.compile(r"impersonat|erp_imp|act_as|login_as|switch_user", re.I)
BODY_ANY_CHECK = re.compile(r"\w*(need|require|perm|assert|allow|can_|authoriz|guard|forbid|ensure|owner|admin)\w*\s*\(", re.I)
COMPANY_OWNED: set[str] = set()


def _walk(router, prefix, inherited):
    for item in router.routes:
        if isinstance(item, APIRoute):
            yield re.sub(r"\{(\w+):uuid\}", r"{\1}", prefix + item.path), item, inherited   # {x:uuid} is the same reviewed route as {x}
        elif hasattr(item, "original_router"):
            ctx = item.include_context
            deps = [d.dependency for d in (ctx.dependencies or [])]
            yield from _walk(item.original_router, prefix + (ctx.prefix or ""), inherited + deps)


def _dep_calls(dependant, acc):
    for d in dependant.dependencies:
        acc.append(d.call)
        _dep_calls(d, acc)
    return acc


def _closure_strings(fn) -> list[str]:
    out = []
    for cell in getattr(fn, "__closure__", None) or ():
        try:
            v = cell.cell_contents
        except ValueError:
            continue
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, (tuple, list, frozenset, set)):
            out += [x for x in v if isinstance(x, str)]
    return out


def _company_models() -> set[str]:
    import app.models  # noqa: F401  (register every model)
    from app.db.base import Base
    return {m.class_.__name__ for m in Base.registry.mappers if "company_id" in m.local_table.c}


def _classify(path, route, inherited):
    calls = _dep_calls(route.dependant, []) + list(inherited)
    names = [getattr(c, "__qualname__", repr(c)) for c in calls]
    methods = sorted(set(route.methods) - {"HEAD", "OPTIONS"})
    realm = next((n for c, n in zip(calls, names) if c in (get_portal_user, get_supplier_user, get_service_principal)), None)
    has_user = get_current_user in calls
    perm_codes: list[str] = []
    module_guard = False
    for c, n in zip(calls, names):
        if "require_permission" in n or "require_any_permission" in n or "require_scoped_permission" in n or "require_record_access" in n:
            perm_codes += _closure_strings(c)
        elif "_module_permission" in n:
            module_guard = True
            perm_codes += [f"{m}.*" for m in _closure_strings(c)]
        elif "require_module_access" in n or "_check" == n.split(".")[-1]:
            perm_codes += _closure_strings(c)
    src = _body_source(route.endpoint)
    own = bool(_OWN_CHECK.search(src))
    helper = bool(HELPER_CHECK.search(src))
    dep_guard = any(re.search(r"permission|require|superuser|guard|realm|verify_|access|gate|need|admin|staff|editor|approver|visible|_may", n, re.I) for n in names
                    if n not in ("get_current_user", "get_db"))
    public = all((path, m) in PUBLIC_ROUTES for m in methods)
    if public:
        tier = "public"
    elif realm:
        tier = "realm"
    elif not has_user:
        tier = "NO_AUTH"
    elif perm_codes or module_guard or dep_guard:
        tier = "permission_dep"
    elif own:
        tier = "body_check"
    elif helper:
        tier = "helper_check"
    else:
        tier = "login_only"
    return {"path": path, "methods": methods, "tier": tier, "permissions": sorted(set(perm_codes)), "deps": sorted(
        {n.split(".")[0] for n in names if n not in ("get_db", "get_auth_db")})[:12], "helper_check": helper,
            "body_check": own, "endpoint": f"{route.endpoint.__module__}.{route.endpoint.__qualname__}", "src": src}


def build_inventory() -> list[dict]:
    api = APIRouter()
    register_endpoint_routes(api, environment="development")
    register_module_routes(api, environment="development")
    owned = _company_models()
    COMPANY_OWNED.update(owned)
    rows = []
    for path, route, inherited in _walk(api, "", []):
        r = _classify(path, route, inherited)
        src, flags = r.pop("src"), []
        m = set(r["methods"])
        codes = r["permissions"]
        if r["tier"] == "NO_AUTH":
            flags.append("no_auth_not_public")
        if r["tier"] == "login_only":
            flags.append("login_only_unchecked")
        if m & MUTATING and codes and all(c.endswith(".view") or c.endswith(".read") for c in codes):
            flags.append("mutating_view_only_checked_in_body" if BODY_ANY_CHECK.search(src) else "mutating_view_only")
        if EXPORT_PATH.search(path) and r["tier"] != "public" and not any("export" in c for c in codes):
            flags.append("export_without_export_permission")
        if r["tier"] in ("body_check", "helper_check") and not codes:
            flags.append("helper_level_check_only")
        if IMPERSONATION.search(path) or IMPERSONATION.search(src):
            flags.append("impersonation")
        if r["tier"] == "public" and CALLBACK_PATH.search(path):
            flags.append("signed_callback" if SIGNATURE_CHECK.search(_endpoint_and_service(route)) else "callback_no_signature_seen")
        if MOBILE_PATH.search(path):
            flags.append("mobile_field")
        used = {mn for mn in owned if re.search(rf"\b{mn}\b", src)}
        r["company_models_in_handler"] = sorted(used)
        if used and "company_id" not in src and r["tier"] not in ("public",) and not (m == {"GET"} and False):
            flags.append("company_scope_not_visible_in_handler")
        r["flags"] = flags
        rows.append(r)
    return rows


def _endpoint_and_service(route) -> str:
    try:
        return inspect.getsource(inspect.getmodule(route.endpoint))
    except (OSError, TypeError):
        return ""


def summarize(rows: list[dict]) -> str:
    tiers = Counter(r["tier"] for r in rows)
    flags = Counter(f for r in rows for f in r["flags"])
    lines = ["# M52.S01.T006 authorization route inventory", "", f"Routes (path, method sets): {len(rows)}",
             f"Methods total: {sum(len(r['methods']) for r in rows)}", "", "## Tiers"]
    lines += [f"- {k}: {v}" for k, v in sorted(tiers.items())]
    lines += ["", "## Flags (candidates, each manually reviewed; see authz_review.md)"]
    lines += [f"- {k}: {v}" for k, v in sorted(flags.items())]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(BACKEND.parent / "coordination" / "milestones" / "M52" / "authz"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = build_inventory()
    (out / "route_inventory.json").write_text(json.dumps(rows, indent=1, sort_keys=True), encoding="utf-8")
    (out / "route_inventory_summary.md").write_text(summarize(rows), encoding="utf-8")
    print(summarize(rows))


if __name__ == "__main__":
    main()
