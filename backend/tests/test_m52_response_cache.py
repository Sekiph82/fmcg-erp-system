"""M52: the dashboard/report response cache must be per company, bounded in time, single-flight, and must not bypass per-user permission filtering.
No database needed."""
import asyncio
import inspect
import uuid

import pytest

import app.core.response_cache as rc
from app.core.tenant_context import current_company_id

A, B = uuid.UUID(int=1), uuid.UUID(int=2)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clean():
    rc._store.clear(); rc._locks.clear()
    yield
    rc._store.clear(); rc._locks.clear()
    current_company_id.set(None)


def _builder(counter, value):
    async def b():
        counter.append(1)
        return value
    return b


def test_cache_is_per_company_and_never_leaks():
    calls = []

    async def go():
        current_company_id.set(A)
        a1 = await rc.cached("ns", _builder(calls, "company-A-data"), 30)
        current_company_id.set(B)
        b1 = await rc.cached("ns", _builder(calls, "company-B-data"), 30)   # same namespace and parts, other company: must NOT see A's value
        current_company_id.set(A)
        a2 = await rc.cached("ns", _builder(calls, "SHOULD-NOT-RUN"), 30)
        current_company_id.set(B)
        b2 = await rc.cached("ns", _builder(calls, "SHOULD-NOT-RUN"), 30)
        return a1, b1, a2, b2

    assert run(go()) == ("company-A-data", "company-B-data", "company-A-data", "company-B-data")
    assert len(calls) == 2


def test_no_active_company_bypasses_the_cache():
    calls = []

    async def go():
        current_company_id.set(None)
        await rc.cached("ns", _builder(calls, 1))
        await rc.cached("ns", _builder(calls, 1))
    run(go())
    assert len(calls) == 2 and not rc._store


def test_parts_are_part_of_the_key_and_ttl_expires(monkeypatch):
    calls = []

    async def go():
        current_company_id.set(A)
        await rc.cached("ns", _builder(calls, 1), 7)
        await rc.cached("ns", _builder(calls, 1), 30)          # other parameter: separate entry
        await rc.cached("ns", _builder(calls, 1), 7)           # hit
        assert len(calls) == 2
        await rc.cached("short", _builder(calls, 1), ttl=0.05)
        await asyncio.sleep(0.12)
        await rc.cached("short", _builder(calls, 1), ttl=0.05)  # expired: rebuilt
    run(go())
    assert len(calls) == 4


def test_single_flight_and_invalidate():
    calls = []

    async def slow():
        calls.append(1)
        await asyncio.sleep(0.05)
        return "x"

    async def go():
        current_company_id.set(A)
        res = await asyncio.gather(*(rc.cached("ns", slow) for _ in range(10)))
        assert set(res) == {"x"} and len(calls) == 1          # ten concurrent requests, one build
        rc.invalidate("ns")
        await rc.cached("ns", slow)
        assert len(calls) == 2
    run(go())


def test_ttl_zero_disables(monkeypatch):
    monkeypatch.setenv("DASHBOARD_CACHE_TTL_SECONDS", "0")
    calls = []

    async def go():
        current_company_id.set(A)
        await rc.cached("ns", _builder(calls, 1))
        await rc.cached("ns", _builder(calls, 1))
    run(go())
    assert len(calls) == 2


def test_dashboard_summary_caches_data_but_filters_per_user(monkeypatch):
    from app.api.v1.endpoints import dashboard as d

    alerts = [d.AlertItem(id="a", severity="low", module="production", message="m", timestamp="t", action_url="/p"),
              d.AlertItem(id="b", severity="low", module="sales", message="m", timestamp="t", action_url="/s")]
    built = []

    async def fake_sections(db):
        built.append(1)
        return None, None, None, None, None, alerts

    monkeypatch.setattr(d, "_summary_sections", fake_sections)
    monkeypatch.setattr(d, "has_any_permission", lambda user, codes: codes in user.grants)

    class U:
        def __init__(self, *modules):
            self.grants = [d.SECTION_PERMISSIONS[m] for m in modules]

    async def go():
        current_company_id.set(A)
        prod_only = await d.get_dashboard_summary(db=None, current_user=U("production"))
        sales_only = await d.get_dashboard_summary(db=None, current_user=U("sales"))
        return prod_only, sales_only

    prod_only, sales_only = run(go())
    assert len(built) == 1                                     # queries ran once
    assert [a.module for a in prod_only.alerts] == ["production"]
    assert [a.module for a in sales_only.alerts] == ["sales"]  # a cached result never widens another user's view


def test_customers_list_is_paged_and_data_sync_mutations_bust_the_overview():
    from app.api.v1.endpoints import data_sync, sales
    params = inspect.signature(sales.list_customers).parameters
    assert "limit" in params and "skip" in params
    for r in data_sync.router.routes:
        if getattr(r, "methods", None) and r.methods & {"POST", "PUT", "PATCH", "DELETE"} and r.path != "/parquet/preview":
            assert any(getattr(dep.call, "__name__", "") == "_bust_overview" for dep in r.dependant.dependencies), r.path
