"""M52: the included-router match memo must not change routing results (status/body), only their cost."""
import asyncio
import uuid

import httpx

import app.core.route_cache as rc


def _run(coro):
    return asyncio.run(coro)


async def _responses(paths):
    from app.main import app
    out = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        for method, p in paths:
            r = await c.request(method, p)
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
            if isinstance(body, dict):
                body.pop("correlation_id", None)
            out.append((r.status_code, body))
    return out


def test_cached_routing_equals_uncached_and_is_installed():
    assert rc.install() or rc.installed
    uid = uuid.uuid4()
    paths = [("GET", "/health"), ("POST", "/health"), ("GET", "/nope"), ("GET", "/api/v1/nope"), ("GET", "/api/v1/crm-contacts"),
             ("GET", f"/api/v1/crm-contacts/{uid}"), ("GET", f"/api/v1/crm-contacts/{uuid.uuid4()}"), ("DELETE", "/api/v1/crm-contacts"),
             ("GET", "/api/v1/sales/orders/"), ("GET", "/api/v1/sales/orders")]
    rc.clear()
    cold = _run(_responses(paths))
    warm = _run(_responses(paths))          # served from the memo
    assert rc._cache, "memo should have entries after requests"
    assert cold == warm
    # the two different ids must not share path params (both unauthenticated here, but routed independently)
    assert cold[5][0] == cold[6][0]


def test_cache_is_bounded():
    rc.clear()
    old = rc.MAXSIZE
    rc.MAXSIZE = 5
    try:
        _run(_responses([("GET", f"/api/v1/crm-contacts/{uuid.uuid4()}") for _ in range(12)]))
        assert len(rc._cache) <= 5
    finally:
        rc.MAXSIZE = old
        rc.clear()
