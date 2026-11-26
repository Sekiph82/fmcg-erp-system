"""
Login rate limiter + account lockout.

Per-identifier (username/IP) brute-force protection:
  - After MAX_ATTEMPTS failures within WINDOW_SECONDS → lockout for LOCKOUT_SECONDS
  - M52.S01.T002: atomic Lua in Redis (shared by all workers, keys HMAC-hashed). Redis down: production fails closed
    (503), other environments use the in-memory fallback.

Usage in auth endpoint:
    await check_login_allowed(identifier, db)
    # on success:
    clear_login_failures(identifier)
    # on failure:
    record_login_failure(identifier)
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import HTTPException

log = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────────────────────

MAX_ATTEMPTS = 5
WINDOW_SECONDS = 600
LOCKOUT_SECONDS = 1800

# ── In-memory fallback state ───────────────────────────────────────────────────
_failures: dict[str, list[float]] = defaultdict(list)
_lockouts: dict[str, float] = {}
_mem_lock = asyncio.Lock()

# ── Redis client: the shared limiter's per-loop client (tests patch this to None) ─────────────────────────────
def _get_redis():
    from app.core import rate_limit
    return rate_limit.get_redis()


def _rk(kind: str, identifier: str) -> str:
    """Redis key: the identifier (user name, e-mail, IP) is HMAC-hashed so no personal data is stored in Redis."""
    from app.core import rate_limit
    return f"ll:{kind}:{rate_limit.hashed(identifier)}"


def _fail_closed_now() -> bool:
    from app.core import rate_limit
    return rate_limit.fail_closed()


def _unavailable() -> HTTPException:
    return HTTPException(503, "Sign-in is temporarily unavailable. Please try again shortly.", headers={"Retry-After": "5"})


# Atomic: record one failure, trim the window, lock the identifier when the threshold is reached (one round trip, any worker).
_FAIL_LUA = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
redis.call('ZADD', KEYS[1], now, now .. ':' .. ARGV[4])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - tonumber(ARGV[1]) * 1000)
redis.call('EXPIRE', KEYS[1], ARGV[1])
local n = redis.call('ZCARD', KEYS[1])
if n >= tonumber(ARGV[2]) then redis.call('SETEX', KEYS[2], ARGV[3], '1') end
return n
"""


def _now() -> float:
    return datetime.now(timezone.utc).timestamp()


async def check_login_allowed(identifier: str) -> None:
    """Raise HTTP 429 if the identifier is locked out."""
    r = _get_redis()
    if r is not None:
        try:
            ttl = await r.ttl(_rk("lock", identifier))
            if ttl > 0:
                log.warning("Login blocked (lockout): %s — retry in %ds", _rk("id", identifier)[6:], ttl)
                raise HTTPException(
                    status_code=429,
                    detail={
                        "detail": "Account temporarily locked due to too many failed login attempts.",
                        "retry_after_seconds": ttl,
                    },
                    headers={"Retry-After": str(ttl)},
                )
            return
        except HTTPException:
            raise
        except Exception:
            log.warning("Redis unavailable in check_login_allowed")
            from app.core import rate_limit
            rate_limit.mark_down()
            if rate_limit.fail_closed():
                raise _unavailable() from None      # critical endpoint: never "allow" without the shared state
    elif _fail_closed_now():
        raise _unavailable()

    async with _mem_lock:
        now = _now()
        lockout_exp = _lockouts.get(identifier)
        if lockout_exp and now < lockout_exp:
            retry_after = int(lockout_exp - now)
            log.warning("Login blocked (lockout): %s — retry in %ds", _rk("id", identifier)[6:], retry_after)
            raise HTTPException(
                status_code=429,
                detail={
                    "detail": "Account temporarily locked due to too many failed login attempts.",
                    "retry_after_seconds": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )
        if lockout_exp:
            del _lockouts[identifier]


async def record_login_failure(identifier: str) -> int:
    """Record a failed login. Returns total failure count in the window. Locks account if threshold reached."""
    r = _get_redis()
    if r is not None:
        try:
            import uuid
            now = _now()
            cutoff = now - WINDOW_SECONDS
            count = int(await r.eval(_FAIL_LUA, 2, _rk("fail", identifier), _rk("lock", identifier),
                                     WINDOW_SECONDS, MAX_ATTEMPTS, LOCKOUT_SECONDS, uuid.uuid4().hex))
            # Dual-write in-memory so sync is_locked() / get_failure_count() stay accurate
            # in single-worker deployments (and in unit tests).
            async with _mem_lock:
                _failures[identifier] = [t for t in _failures[identifier] if t > cutoff]
                _failures[identifier].append(now)
                if count >= MAX_ATTEMPTS:
                    _lockouts[identifier] = now + LOCKOUT_SECONDS
            if count >= MAX_ATTEMPTS:
                log.warning("Account locked (Redis): %s — %d failures", _rk("id", identifier)[6:], count)
            return count
        except Exception:
            from app.core import rate_limit
            rate_limit.mark_down()
            log.warning("Redis unavailable in record_login_failure; using the per-process counter")

    async with _mem_lock:
        now = _now()
        cutoff = now - WINDOW_SECONDS
        _failures[identifier] = [t for t in _failures[identifier] if t > cutoff]
        _failures[identifier].append(now)
        count = len(_failures[identifier])
        if count >= MAX_ATTEMPTS:
            _lockouts[identifier] = now + LOCKOUT_SECONDS
            log.warning(
                "Account locked (mem): %s — %d failures in %ds window",
                _rk("id", identifier)[6:], count, WINDOW_SECONDS,
            )
        return count


def clear_login_failures(identifier: str) -> None:
    """Clear failure history on successful login."""
    _failures.pop(identifier, None)
    _lockouts.pop(identifier, None)
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(_redis_clear_failures(identifier))
    except RuntimeError:
        pass


async def _redis_clear_failures(identifier: str) -> None:
    r = _get_redis()
    if r:
        try:
            await r.delete(_rk("fail", identifier), _rk("lock", identifier))
        except Exception:
            pass


def get_failure_count(identifier: str) -> int:
    """Return current failure count within the window (in-memory; for diagnostics)."""
    now = _now()
    cutoff = now - WINDOW_SECONDS
    return sum(1 for t in _failures.get(identifier, []) if t > cutoff)


def is_locked(identifier: str) -> bool:
    exp = _lockouts.get(identifier)
    return bool(exp and _now() < exp)
