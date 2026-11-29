"""M52 review finding SE-2: public-route rate-limit sweep.

Static part (no DB, no Redis): enumerate the PUBLIC_ROUTES allow-list, resolve every entry to the registered APIRoute and detect
whether the route is rate-limited, either by a rate_limit.limit_dep dependency or by a limiter call in the handler.
  * every allow-list entry must resolve to a real route (a stale entry is a hole in the inventory);
  * sign-in, second factor, sign-up, form submit and public booking are detected as limited (proves the detector);
  * the strict sweep: every public route carries a limiter (the registry puts the shared limit_dep on every public router,
    see module_registry._public_limiter_deps) or is in EXEMPT below with the reason.
Redis part (needs M52_REDIS_URL, a disposable Redis, never the dev one): the dependency taken from the REAL
/auth/2fa/login-verify route answers 429 + Retry-After once its quota is used, through a shared Redis.
Synthetic data only.
"""
import inspect
import os
import re

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core import rate_limit as rl
from app.core.config import settings

REDIS = os.environ.get("M52_REDIS_URL", "")
needs_redis = pytest.mark.skipif(not REDIS, reason="needs a disposable Redis in M52_REDIS_URL")

HANDLER_LIMITER = re.compile(r"\brl\.(hit|check|limit_dep)\b|rate_limit|limiter|too_many|check_login_allowed")

# Routes that must be limited in the handler or in a dependency (already limited in the code today).
KNOWN_LIMITED = [
    ("/auth/login", "POST"),
    ("/auth/2fa/login-verify", "POST"),
    ("/auth/2fa/use-recovery-code", "POST"),
    ("/auth/2fa/resend-otp", "POST"),
    ("/portal-self/auth/signup-request", "POST"),
    ("/public/lead-forms/{slug}/submit", "POST"),
    ("/public/book/{slug}", "POST"),
    ("/public/chat/sessions", "POST"),
]


# Documented exemptions: the only place a limiter is genuinely wrong. Signed provider callbacks are NOT exempt: they carry the
# generous per-address registry limiter (a flood is what it must stop).
EXEMPT = {
    ("/health", "GET"): "liveness probe polled from one monitor address every few seconds; touches no data",
}


def _all_routes():
    """Every registered route, also with FastAPI >= 0.13x where include_router keeps an _IncludedRouter (contexts expose path/methods/dependant/endpoint)."""
    from fastapi import routing as fr
    from app.main import app
    for route in app.routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(fr, "_IncludedRouter") and isinstance(route, fr._IncludedRouter):
            yield from route.effective_route_contexts()


def _public_api_routes():
    """{(path, method): APIRoute} for every PUBLIC_ROUTES entry that is registered under the API prefix."""
    from app.core.module_registry import PUBLIC_ROUTES
    prefix = settings.API_V1_STR
    registered = {}
    for route in _all_routes():
        for m in route.methods or ():
            registered[(route.path, m)] = route
    found = {k: registered.get((prefix + k[0], k[1])) for k in PUBLIC_ROUTES}
    return found


def _limited(route) -> bool:
    def walk(dep):
        for d in dep.dependencies:
            if getattr(d.call, "__module__", "") == "app.core.rate_limit":
                return True
            if walk(d):
                return True
        return False
    if walk(route.dependant):
        return True
    try:
        return bool(HANDLER_LIMITER.search(inspect.getsource(route.endpoint)))
    except (OSError, TypeError):
        return False


def test_every_public_allow_list_entry_is_a_registered_route():
    missing = sorted(k for k, r in _public_api_routes().items() if r is None)
    assert missing == [], f"PUBLIC_ROUTES entries with no registered route: {missing}"


def test_detector_sees_the_known_limited_public_routes():
    found = _public_api_routes()
    not_seen = [k for k in KNOWN_LIMITED if found.get(k) is None or not _limited(found[k])]
    assert not_seen == []


def test_strict_sweep_every_public_route_is_limited():
    unlimited = sorted(f"{m} {p}" for (p, m), r in _public_api_routes().items()
                       if r is not None and (p, m) not in EXEMPT and not _limited(r))
    assert unlimited == [], f"{len(unlimited)} public routes without a visible limiter: {unlimited}"


def test_exemptions_are_real_public_routes():
    assert [k for k in EXEMPT if k not in _public_api_routes()] == []


# ── Redis: the real route's limiter answers 429 + Retry-After ────────────────

async def _flush():
    import redis.asyncio as aioredis
    r = aioredis.from_url(REDIS)
    await r.flushdb()
    await r.aclose()


@needs_redis
@pytest.mark.rl_redis
@pytest.mark.asyncio
async def test_real_route_limiter_returns_429_with_retry_after_through_redis(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", REDIS)
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    rl.reset()
    await _flush()
    route = _public_api_routes()[("/auth/2fa/login-verify", "POST")]
    limiter = min((d.call for d in route.dependant.dependencies if getattr(d.call, "__module__", "") == "app.core.rate_limit"),
                  key=lambda f: getattr(f, "limit", 10**9))   # the route's own 60/min, not the router-wide 600/min
    mini = FastAPI()

    @mini.post("/probe", dependencies=[Depends(limiter)])        # the very dependency object the public route carries
    async def probe():
        return {"ok": True}

    import asyncio
    import httpx

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mini), base_url="http://erp.test") as c:
        codes = [(await c.post("/probe")).status_code for _ in range(61)]
        blocked = await c.post("/probe")
    assert codes[:60] == [200] * 60 and codes[60] == 429          # 60 per minute is the route's quota
    assert blocked.status_code == 429 and 1 <= int(blocked.headers["Retry-After"]) <= 60
    await _flush()
    rl.reset()
    await asyncio.sleep(0)
