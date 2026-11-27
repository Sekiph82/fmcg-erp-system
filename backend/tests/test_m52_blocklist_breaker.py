"""M52: a dead Redis must cost one failed call per breaker window, not one per blocklist operation."""
import time

import pytest

from app.core import token_blocklist as tb

REAL_GET_REDIS = tb._get_redis  # captured before conftest's autouse patch replaces it


class _DeadRedis:
    def __init__(self):
        self.calls = 0

    async def setex(self, *a):
        self.calls += 1
        raise ConnectionError("down")


@pytest.mark.asyncio
async def test_breaker_skips_redis_after_failure(monkeypatch):
    dead = _DeadRedis()
    monkeypatch.setattr(tb, "_redis", dead)
    monkeypatch.setattr(tb, "_down_until", 0.0)
    monkeypatch.setattr(tb, "_get_redis", REAL_GET_REDIS)
    tb._store.clear()
    for i in range(50):
        await tb.add(f"t{i}", time.time() + 60)
    assert dead.calls == 1
    assert await tb.is_blocked("t49")
