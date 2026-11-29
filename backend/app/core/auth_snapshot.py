"""Short-lived, per-process cache of an authenticated user's loaded authorization data (roles, permissions, scopes, company).

Why: every request loaded the user with all roles and several hundred permission rows (about ten queries and a few hundred ORM
objects). That in-process work, not the database, capped one worker at about 12 requests/s (M52 perf run, finding 2).

What is still checked on EVERY request, cache or not (see core/deps.py): the token signature and expiry, the logout blocklist, the
refresh-token family (revoked / idle / expired sessions), and one small query for `is_active` and `auth_session_version`, so a
deactivated user or a "log out everywhere" takes effect at once.

What can be stale for at most AUTH_SNAPSHOT_TTL_S seconds: a change of the user's roles, permissions, access scopes or company
access. Only safe requests (GET/HEAD) use the cache; writes always load fresh. 0 disables it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional

MAX_ENTRIES = 5000


@dataclass
class Snapshot:
    expires: float
    session_version: int
    user: Any
    company_id: Any


_cache: dict[tuple[str, str], Snapshot] = {}


def get(user_id: str, company_choice: str, now: Optional[float] = None) -> Optional[Snapshot]:
    key = (user_id, company_choice)
    snap = _cache.get(key)
    if snap is None:
        return None
    if snap.expires <= (now if now is not None else time.monotonic()):
        _cache.pop(key, None)
        return None
    return snap


def put(user_id: str, company_choice: str, session_version: int, user: Any, company_id: Any, ttl: float, now: Optional[float] = None) -> None:
    if ttl <= 0:
        return
    if len(_cache) >= MAX_ENTRIES:   # ponytail: drop everything when full; an LRU is not worth it at a few seconds of TTL
        _cache.clear()
    _cache[(user_id, company_choice)] = Snapshot((now if now is not None else time.monotonic()) + ttl, session_version, user, company_id)


def drop(user_id: str) -> None:
    for key in [k for k in _cache if k[0] == user_id]:
        _cache.pop(key, None)


def clear() -> None:
    _cache.clear()
