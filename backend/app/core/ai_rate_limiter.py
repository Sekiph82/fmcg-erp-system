"""
Per-user AI rate limiter.

Uses Redis when available (REDIS_URL env var); falls back to in-memory for single-worker setups.
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import HTTPException

log = logging.getLogger(__name__)

# ── In-memory fallback ─────────────────────────────────────────────────────────
_store: dict[tuple[str, str], list[float]] = defaultdict(list)
_mem_lock = asyncio.Lock()

# ── Redis client: the shared limiter's per-loop client (tests patch this to None) ─────────────────────────────
def _get_redis():
    from app.core import rate_limit
    return rate_limit.get_redis()


def _too_many(limit: int, window_seconds: int, retry: int) -> HTTPException:
    reset_at = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() + retry, tz=timezone.utc)
    return HTTPException(
        status_code=429,
        detail={
            "detail": "AI rate limit exceeded. Please try again later.",
            "limit": limit,
            "window_hours": round(window_seconds / 3600, 1),
            "reset_at": reset_at.isoformat(),
        },
        headers={"Retry-After": str(retry)},
    )


async def check_rate_limit(
    user_id: str,
    endpoint: str,
    limit: int,
    window_seconds: int = 3600,
) -> None:
    """
    Raise HTTP 429 if user has exceeded `limit` calls to `endpoint` within the rolling `window_seconds` window.
    M52.S01.T002: atomic Redis Lua window shared by all workers; per-process fallback when Redis is down (LLM spend
    is not a security-critical path, so it degrades instead of failing closed).
    """
    r = _get_redis()
    from app.core import rate_limit
    if r is not None:
        try:
            ok, retry = await rate_limit.redis_hit(r, f"ai:rl:{rate_limit.hashed(str(user_id))}:{endpoint}", limit, window_seconds)
            if not ok:
                raise _too_many(limit, window_seconds, retry)
            return
        except HTTPException:
            raise
        except Exception:
            rate_limit.mark_down()
            log.debug("Redis unavailable in check_rate_limit, falling back to in-memory")

    key = (str(user_id), endpoint)
    now = datetime.now(timezone.utc).timestamp()
    cutoff = now - window_seconds

    async with _mem_lock:
        _store[key] = [t for t in _store[key] if t > cutoff]

        if len(_store[key]) >= limit:
            retry = max(1, int(_store[key][0] + window_seconds - now) + 1)
            raise _too_many(limit, window_seconds, retry)

        _store[key].append(now)


def get_usage_count(user_id: str, endpoint: str, window_seconds: int = 3600) -> int:
    """Return current call count for user+endpoint within the rolling window (in-memory only)."""
    key = (str(user_id), endpoint)
    now = datetime.now(timezone.utc).timestamp()
    cutoff = now - window_seconds
    return sum(1 for t in _store.get(key, []) if t > cutoff)
