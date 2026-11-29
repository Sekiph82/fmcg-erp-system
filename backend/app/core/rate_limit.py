"""M52.S01.T002 shared, atomic rate limiter.

One sliding-window limiter for every worker/host: a Redis Lua script (ZSET of hit timestamps, Redis TIME as the single
clock) so check-and-count is one atomic step. Keys are HMAC-hashed (no IP / e-mail / token ever reaches Redis or the
in-process store in clear), namespaced per limiter ``name`` and scope (ip, user, tenant, token ...).

Outage behaviour (RATE_LIMIT_FAIL_CLOSED, default: on in production only):
- critical=True  (login, OTP, payment callbacks, visitor verification) and fail-closed → 503 + Retry-After, never "allow".
- everything else → degraded mode: a per-process sliding window (each worker then has its own budget; documented ceiling).
Client address: the socket peer, or the right-most untrusted X-Forwarded-For hop when the peer is in TRUSTED_PROXIES.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import math
import time
import uuid
from collections import defaultdict, deque
from typing import Optional

from fastapi import HTTPException, Request

from app.core.config import settings

log = logging.getLogger(__name__)

_LUA = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local win, limit = tonumber(ARGV[1]), tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - win)
local n = redis.call('ZCARD', KEYS[1])
if n >= limit then
  local o = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return {0, tonumber(o[2]) + win - now}
end
redis.call('ZADD', KEYS[1], now, now .. ':' .. ARGV[3])
redis.call('PEXPIRE', KEYS[1], win)
return {1, 0}
"""

MEM: dict[str, deque] = defaultdict(deque)     # degraded-mode store (also what tests clear)
_clients: dict[int, object] = {}               # one redis client per event loop
_down_until = 0.0                              # short circuit while Redis is unreachable
_last_sweep = 0.0                              # amortises the degraded-store sweep (once per SWEEP_EVERY seconds, never per request)
SWEEP_EVERY = 30.0


def hashed(value: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), str(value).encode(), hashlib.sha256).hexdigest()[:32]


def fail_closed() -> bool:
    v = getattr(settings, "RATE_LIMIT_FAIL_CLOSED", None)
    return settings.ENVIRONMENT == "production" if v is None else bool(v)


def get_redis():
    """Redis client for the running loop, or None when redis is not importable / circuit open."""
    if time.monotonic() < _down_until:
        return None
    try:
        import redis.asyncio as aioredis
        loop = id(asyncio.get_running_loop())
        if loop not in _clients:
            kw = {"decode_responses": True, "socket_connect_timeout": 0.5, "socket_timeout": 1.0}
            if settings.REDIS_PASSWORD and "@" not in settings.REDIS_URL:
                kw["password"] = settings.REDIS_PASSWORD
            _clients[loop] = aioredis.from_url(settings.REDIS_URL, **kw)
        return _clients[loop]
    except Exception:
        return None


def mark_down(seconds: float = 2.0) -> None:
    global _down_until
    _down_until = time.monotonic() + seconds


def reset() -> None:
    """Forget clients and the in-process store (tests, restart simulation)."""
    global _down_until, _last_sweep
    _last_sweep = 0.0
    _clients.clear()
    MEM.clear()
    _down_until = 0.0


async def redis_hit(r, key: str, limit: int, window_s: float) -> tuple[bool, int]:
    """Atomic check+count against Redis. → (allowed, retry_after_seconds)."""
    if limit <= 0:
        return False, max(1, math.ceil(window_s))
    ok, wait_ms = await r.eval(_LUA, 1, key, int(window_s * 1000), int(limit), uuid.uuid4().hex)
    return bool(int(ok)), max(1, math.ceil(int(wait_ms) / 1000)) if not int(ok) else 0


def _mem_hit(key: str, limit: int, window_s: float) -> tuple[bool, int]:
    now, q = time.monotonic(), MEM[key]
    while q and now - q[0] > window_s:
        q.popleft()
    if len(q) >= limit:
        return False, max(1, math.ceil((q[0] if q else now) + window_s - now))
    q.append(now)
    global _last_sweep
    if len(MEM) > 50_000 and now - _last_sweep > SWEEP_EVERY:   # bounded: drop only stale scopes, never live ones; O(n) at most every 30 s
        _last_sweep = now
        for k in [k for k, d in MEM.items() if not d or now - d[-1] > 3600]:
            del MEM[k]
    return True, 0


def too_many(retry_after: int, message: str = "Too many requests. Please try again later.",
             headers: Optional[dict] = None) -> HTTPException:
    return HTTPException(429, message, headers={**(headers or {}), "Retry-After": str(retry_after)})


async def check(name: str, scope: str, limit: int, window_s: float, *, critical: bool = False) -> tuple[bool, int]:
    """→ (allowed, retry_after). Raises HTTP 503 when the backend is down for a critical limiter and fail-closed is on."""
    if limit <= 0 or window_s <= 0:           # a zero limit means "nothing allowed" (the Lua script cannot answer it: no oldest hit to wait for)
        return False, max(1, math.ceil(window_s)) if window_s > 0 else 1
    key = f"rl:{name}:{hashed(scope)}"
    r = get_redis()
    if r is not None:
        try:
            return await redis_hit(r, key, limit, window_s)
        except Exception as e:
            mark_down()
            log.warning("rate limiter backend unavailable (%s)", type(e).__name__)
    if critical and fail_closed():
        raise HTTPException(503, "Service temporarily unavailable. Please try again shortly.", headers={"Retry-After": "5"})
    return _mem_hit(f"{name}:{hashed(scope)}", limit, window_s)


async def hit(name: str, scope: str, limit: int, window_s: float = 60.0, *, critical: bool = False,
              message: str = "Too many requests. Please try again later.", headers: Optional[dict] = None) -> None:
    """Count one call for ``scope`` (a raw IP / user id / tenant id / token id; hashed here) or raise 429 + Retry-After."""
    ok, retry = await check(name, scope, limit, window_s, critical=critical)
    if not ok:
        raise too_many(retry, message, headers)


def _trusted() -> list:
    nets = []
    for part in (getattr(settings, "TRUSTED_PROXIES", "") or "").split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                log.warning("ignoring invalid TRUSTED_PROXIES entry")
    return nets


def client_ip(request: Request) -> str:
    """Real client address. X-Forwarded-For is honoured only when the direct peer is a configured trusted proxy; the
    chain is walked from the right and the first hop that is NOT a trusted proxy wins (a spoofed left side is ignored)."""
    peer = request.client.host if request.client else "?"
    nets = _trusted()
    if not nets:
        return peer

    def trusted(h: str) -> bool:
        try:
            return any(ipaddress.ip_address(h) in n for n in nets)
        except ValueError:
            return False
    if not trusted(peer):
        return peer
    hops = [h.strip() for h in (request.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    for h in reversed(hops):
        if not trusted(h):
            try:
                ipaddress.ip_address(h)
            except ValueError:
                return peer
            return h
    return peer


def limit_dep(name: str, limit: int, window_s: float = 60.0, *, critical: bool = False, tenant_header: Optional[str] = None):
    """FastAPI dependency: ``Depends(limit_dep("payment_cb", 300, critical=True))`` limits per client address."""
    async def dep(request: Request) -> None:
        await hit(name, client_ip(request), limit, window_s, critical=critical)
    dep.limit = limit   # introspection (tests pick the route's own quota among router-level ones)
    return dep
