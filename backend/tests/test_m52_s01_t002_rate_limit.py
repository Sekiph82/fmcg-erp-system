"""M52.S01.T002 shared rate limiter.

No-DB, no-Redis part: key hashing, trusted-proxy client address, 429/Retry-After, fail-closed vs degraded behaviour.
Redis part (marker rl_redis) needs a disposable Redis: set M52_REDIS_URL=redis://127.0.0.1:46379/0 (never the dev Redis).
It proves atomicity, a quota shared by several OS processes, and survival of a worker restart.
Synthetic data only (documentation-range addresses, example.com)."""
import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core import login_limiter, rate_limit as rl
from app.core.config import settings

REDIS = os.environ.get("M52_REDIS_URL", "")
needs_redis = pytest.mark.skipif(not REDIS, reason="needs a disposable Redis in M52_REDIS_URL")
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _req(peer, xff=None):
    h = {"x-forwarded-for": xff} if xff else {}
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=h)


# ── unit: client address ─────────────────────────────────────────────────────

def test_forwarded_for_ignored_without_trusted_proxy(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", "")
    assert rl.client_ip(_req("198.51.100.9", "203.0.113.5")) == "198.51.100.9"


def test_forwarded_for_walks_from_the_right_through_trusted_hops(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", "10.0.0.0/8, 192.0.2.0/24")
    # spoofed left entry is ignored; the first untrusted hop from the right is the client
    assert rl.client_ip(_req("10.1.1.1", "6.6.6.6, 203.0.113.5, 10.2.2.2")) == "203.0.113.5"
    assert rl.client_ip(_req("10.1.1.1", "not-an-ip")) == "10.1.1.1"
    assert rl.client_ip(_req("198.51.100.9", "203.0.113.5")) == "198.51.100.9"      # peer itself not trusted: header unusable


# ── unit: degraded mode, 429, privacy ────────────────────────────────────────

@pytest.mark.asyncio
async def test_degraded_mode_limits_returns_retry_after_and_never_stores_raw_values():
    for _ in range(3):
        await rl.hit("t", "amina@example.com|203.0.113.5", 3, 60)
    with pytest.raises(HTTPException) as e:
        await rl.hit("t", "amina@example.com|203.0.113.5", 3, 60)
    assert e.value.status_code == 429 and 1 <= int(e.value.headers["Retry-After"]) <= 60
    assert all("amina" not in k and "203.0.113" not in k for k in rl.MEM)
    await rl.hit("t", "someone-else@example.com", 3, 60)          # other scope: own budget


@pytest.mark.asyncio
async def test_critical_limiter_fails_closed_when_the_backend_is_down(monkeypatch):
    class Dead:
        async def eval(self, *a, **k):
            raise ConnectionError("down")
    monkeypatch.setattr(rl, "get_redis", lambda: Dead())
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    with pytest.raises(HTTPException) as e:
        await rl.hit("pay", "203.0.113.5", 5, 60, critical=True)
    assert e.value.status_code == 503 and e.value.headers["Retry-After"] == "5"
    await rl.hit("form", "203.0.113.5", 5, 60)                     # non-critical: degrades to the per-process window
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", False)
    await rl.hit("pay", "203.0.113.6", 5, 60, critical=True)       # development default: fallback, not closed


def test_production_default_is_fail_closed(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", None)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert rl.fail_closed() is True
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    assert rl.fail_closed() is False


def test_dependency_answers_429_through_the_app():
    app = FastAPI()

    @app.get("/x", dependencies=[Depends(rl.limit_dep("unit_dep", 2, 60))])
    async def x():
        return {"ok": True}
    c = TestClient(app)
    assert [c.get("/x").status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/x").headers["Retry-After"]


@pytest.mark.asyncio
async def test_login_lockout_fails_closed_in_production_without_redis(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    with pytest.raises(HTTPException) as e:
        await login_limiter.check_login_allowed("amina@example.com")     # conftest: no Redis available
    assert e.value.status_code == 503
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", False)
    await login_limiter.check_login_allowed("amina@example.com")


def test_inventory_has_no_process_only_public_limiter_left():
    """Every public endpoint module that used its own deque/dict window now goes through app.core.rate_limit."""
    import pathlib
    root = pathlib.Path(BACKEND) / "app"
    offenders = []
    for p in list((root / "api").rglob("*.py")) + list((root / "services").rglob("*.py")):
        t = p.read_text(encoding="utf-8")
        if "time.monotonic()" in t and ("deque" in t or "_hits" in t) and "rate_limit" not in t:
            offenders.append(p.name)
    assert offenders == []


# ── Redis: atomic, shared between processes, survives restarts ───────────────

@pytest.fixture
def redis_url(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", REDIS)
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    return REDIS


async def _flush():
    import redis.asyncio as aioredis
    r = aioredis.from_url(REDIS)
    await r.flushdb()
    await r.aclose()


@needs_redis
@pytest.mark.rl_redis
@pytest.mark.asyncio
async def test_concurrent_hits_are_atomic(redis_url):
    await _flush()
    res = await asyncio.gather(*[rl.check("atomic", "203.0.113.5", 10, 30) for _ in range(60)])
    assert sum(1 for ok, _ in res if ok) == 10
    assert all(1 <= wait <= 30 for ok, wait in res if not ok)


@needs_redis
@pytest.mark.rl_redis
@pytest.mark.asyncio
async def test_quota_is_shared_by_separate_worker_processes_and_survives_restart(redis_url):
    await _flush()
    code = ("import asyncio,sys\n"
            "from app.core import rate_limit as rl\n"
            "async def main():\n"
            "    ok=0\n"
            "    for _ in range(12):\n"
            "        a,_w=await rl.check('multi','203.0.113.77',20,60,critical=True); ok+=a\n"
            "    print(ok)\n"
            "asyncio.run(main())\n")
    env = {**os.environ, "REDIS_URL": REDIS, "RATE_LIMIT_FAIL_CLOSED": "true"}
    procs = [subprocess.Popen([sys.executable, "-c", code], cwd=BACKEND, env=env, stdout=subprocess.PIPE, text=True) for _ in range(3)]
    allowed = sum(int(p.communicate(timeout=60)[0].strip().splitlines()[-1]) for p in procs)
    assert allowed == 20                                        # 3 workers x 12 attempts, one shared budget of 20
    # "restart": a fresh worker process (and a fresh client in this one) still sees the exhausted window
    rl.reset()
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip().splitlines()[-1] == "0"
    ok, wait = await rl.check("multi", "203.0.113.77", 20, 60)
    assert not ok and wait >= 1


@needs_redis
@pytest.mark.rl_redis
@pytest.mark.asyncio
async def test_login_lockout_is_shared_across_clients_and_keys_are_hashed(redis_url, monkeypatch):
    await _flush()
    monkeypatch.setattr(login_limiter, "_get_redis", rl.get_redis)      # conftest forces in-memory; this test wants Redis
    ident = "amina@example.com"
    for _ in range(login_limiter.MAX_ATTEMPTS):
        await login_limiter.record_login_failure(ident)
    login_limiter._failures.clear()
    login_limiter._lockouts.clear()                                      # another worker has no local memory of it
    with pytest.raises(HTTPException) as e:
        await login_limiter.check_login_allowed(ident)
    assert e.value.status_code == 429 and int(e.value.headers["Retry-After"]) > 0
    import redis.asyncio as aioredis
    r = aioredis.from_url(REDIS, decode_responses=True)
    keys = await r.keys("*")
    await r.aclose()
    assert keys and all("amina" not in k for k in keys)


@needs_redis
@pytest.mark.rl_redis
@pytest.mark.asyncio
async def test_unreachable_redis_fails_closed_for_critical_and_degrades_for_the_rest(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_CLOSED", True)
    rl.reset()
    with pytest.raises(HTTPException) as e:
        await rl.hit("otp", "203.0.113.5", 5, 60, critical=True)
    assert e.value.status_code == 503
    await rl.hit("booking", "203.0.113.5", 5, 60)
