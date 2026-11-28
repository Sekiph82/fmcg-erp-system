"""M52.S01.T001 short-TTL cache for heavy, user-independent dashboard/report aggregates.

Safety rules (the reason this is not a generic memoiser):
- The key ALWAYS contains the active company id (`current_company_id`, set by `activate_company` for every authenticated request).
  With no active company the cache is bypassed, never shared. Row-level security keeps each company's rows apart in the database;
  this keeps each company's *results* apart in memory.
- Only wrap builders whose result does not depend on the caller (permission filtering must happen after the cached part).
- Process-local and short: DASHBOARD_CACHE_TTL_SECONDS (default 15; 0 turns the cache off). Another worker may therefore show data up to one TTL
  older than a write made on a different worker; mutations on the same worker call `invalidate()`.
- Single-flight per key, so 25 users opening the same dashboard run the queries once, not 25 times.
- Bounded: at most MAX_ENTRIES keys (oldest dropped).
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Awaitable, Callable, Optional

from app.core.tenant_context import current_company_id

MAX_ENTRIES = 512
_store: dict[tuple, tuple[float, Any]] = {}
_locks: dict[tuple, asyncio.Lock] = {}


def ttl_seconds() -> float:
    try:
        return float(os.environ.get("DASHBOARD_CACHE_TTL_SECONDS", "15"))
    except ValueError:
        return 15.0


def _key(namespace: str, parts: tuple) -> Optional[tuple]:
    cid = current_company_id.get()
    if cid is None:                      # no explicit company: never cache
        return None
    return (namespace, str(cid), parts)


async def cached(namespace: str, builder: Callable[[], Awaitable[Any]], *parts: Any, ttl: Optional[float] = None) -> Any:
    """Return the cached result for (namespace, active company, parts) or build it once and keep it for `ttl` seconds."""
    t = ttl_seconds() if ttl is None else ttl
    key = _key(namespace, parts)
    if t <= 0 or key is None:
        return await builder()
    now = time.monotonic()
    hit = _store.get(key)
    if hit and hit[0] > now:
        return hit[1]
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _store.get(key)                      # another request may have filled it while we waited
        if hit and hit[0] > time.monotonic():
            return hit[1]
        value = await builder()
        _store[key] = (time.monotonic() + t, value)
        if len(_store) > MAX_ENTRIES:
            for k in sorted(_store, key=lambda k: _store[k][0])[: len(_store) - MAX_ENTRIES]:
                _store.pop(k, None)
                _locks.pop(k, None)
        return value


def invalidate(namespace: Optional[str] = None) -> None:
    """Drop cached results of a namespace (all companies) or everything. Call after a write that the cached screen must show at once."""
    for k in [k for k in _store if namespace is None or k[0] == namespace]:
        _store.pop(k, None)
