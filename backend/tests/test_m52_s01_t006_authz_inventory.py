"""M52.S01.T006 static authorization checks over the real route table (no database).

The inventory (backend/scripts/authz_inventory.py) enumerates every APIRoute with its guards. These tests pin the result of the
manual review: nothing is reachable without a session unless allow-listed, nothing that changes data hangs on a view-only right
unless it was reviewed, and routes that only ask for a login are exactly the reviewed set (a new one needs a review first).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REVIEWED = BACKEND / "tests" / "fixtures" / "m52_t006_reviewed_login_only.json"

# Mutating routes whose router-level right is only "view", reviewed 2026-11-27: the handler checks the real right
# (cms/cms_layout `_need(EDIT|APPROVE)`), or the POST only computes/decodes and stores nothing.
VIEW_ONLY_MUTATING_REVIEWED = {
    "/cms/pages/{page_id}/submit", "/cms/pages/{page_id}/approve", "/cms/pages/{page_id}/publish",
    "/cms/pages/{page_id}/rollback", "/cms/pages/{page_id}/unpublish",
    "/cms-layout/components/{cid}/submit", "/cms-layout/components/{cid}/approve", "/cms-layout/components/{cid}/publish",
    "/cms-layout/components/{cid}/rollback", "/cms-layout/preview",
    "/bom/{bom_id}/scale", "/bom/conversion-profiles/{profile_id}/calculate",
    "/logistics/load-plans/solve",   # M57.S03.T008: computes a load proposal, stores nothing
    "/gs1/scan/decode", "/gs1/scan/dispatch-validate",
    "/companies/{company_id}/set-default",          # own default only, and the user must have access to that company
}


@pytest.fixture(scope="module")
def inventory():
    spec = importlib.util.spec_from_file_location("authz_inventory", BACKEND / "scripts" / "authz_inventory.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["authz_inventory"] = mod
    spec.loader.exec_module(mod)
    rows = mod.build_inventory()
    assert len(rows) > 3000
    return rows


def _key(r):
    return [f"{m} {r['path']}" for m in r["methods"]]


def test_no_route_without_a_session_unless_public(inventory):
    assert [r["path"] for r in inventory if r["tier"] == "NO_AUTH"] == []


def test_every_public_route_is_allow_listed_and_exists(inventory):
    from app.core.module_registry import PUBLIC_ROUTES
    seen = {(r["path"], m) for r in inventory for m in r["methods"]}
    assert set(PUBLIC_ROUTES) <= seen
    assert {(r["path"], m) for r in inventory if r["tier"] == "public" for m in r["methods"]} == set(PUBLIC_ROUTES)


def test_no_unreviewed_mutating_route_on_a_view_only_right(inventory):
    bad = sorted(r["path"] for r in inventory if "mutating_view_only" in r["flags"] and r["path"] not in VIEW_ONLY_MUTATING_REVIEWED)
    assert bad == []


def test_login_only_routes_are_the_reviewed_set(inventory):
    reviewed = set(json.loads(REVIEWED.read_text(encoding="utf-8")))
    now = {k for r in inventory if r["tier"] == "login_only" for k in _key(r)}
    assert sorted(now - reviewed) == [], "new login-only route: review it, then add it to the fixture"


def _perms(inventory, method, path):
    row = next(r for r in inventory if r["path"] == path and method in r["methods"])
    return set(row["permissions"])


def test_fixed_routes_need_the_right_permission(inventory):
    assert "payroll_ke.create" in _perms(inventory, "POST", "/payroll-ke/shif-tiers")
    assert "payroll_ke.create" in _perms(inventory, "POST", "/payroll-ke/shif-tiers/seed-defaults")
    assert "payroll_ke.create" in _perms(inventory, "POST", "/payroll-ke/etims/submit")
    assert "integrations.edit" in _perms(inventory, "POST", "/integrations/marketplace/{connector_code}/test")
    assert "reports.edit" in _perms(inventory, "PATCH", "/reports-builder/ai/recommendations/{rec_id}")
    assert "utilities.manage" in _perms(inventory, "POST", "/utilities/number-series/next/{module}")
    assert {"audit.export", "auditor.export"} <= _perms(inventory, "GET", "/audit/export")


def test_van_sales_routes_all_know_the_caller(inventory):
    """Every van-sales route except the module-guarded legacy none resolves the user (per-van check or manager check)."""
    import inspect
    from app.api.v1.endpoints import van_sales
    for name, fn in inspect.getmembers(van_sales, inspect.iscoroutinefunction):
        if getattr(fn, "__module__", "") != van_sales.__name__ or name.startswith("_"):
            continue
        assert "user" in inspect.signature(fn).parameters, f"van_sales.{name} does not receive the caller"


def test_no_agent_tool_runs_unchecked_except_public_catalog_reads():
    from app.services import agent_service as ags
    import inspect
    unchecked = [k for k, v in ags.TOOLS.items() if v.get("fn") and "_need(" not in inspect.getsource(v["fn"])]
    assert sorted(unchecked) == ["brand_context", "kb_search"]   # approved brand/KB text only; writes go through approvals
    assert all(v["write"] is False or "fn" not in v for v in ags.TOOLS.values())
