"""M52.S01.T004 one retry/backoff helper for connectors and jobs: exponential backoff with full jitter, a cap, a
Retry-After override, and an explicit "is this retryable" predicate. Writes that are NOT idempotent must pass
``retry_if`` that only accepts failures where nothing was sent (refused connection, 429) - an ambiguous timeout after a
non-idempotent write is an UNKNOWN outcome for the dead-letter reconciliation flow, not a retry."""
from __future__ import annotations

import asyncio
import random
from typing import Awaitable, Callable, Optional, TypeVar

import httpx

T = TypeVar("T")
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 30.0, jitter: bool = True, retry_after: Optional[float] = None) -> float:
    """attempt is 1-based (the delay BEFORE attempt+1)."""
    if retry_after is not None and retry_after > 0:
        return min(cap, retry_after)
    d = min(cap, base * (2 ** (attempt - 1)))
    return random.uniform(0, d) if jitter else d


def retry_after_of(exc: BaseException) -> Optional[float]:
    r = getattr(exc, "response", None)
    try:
        return float(r.headers.get("Retry-After")) if r is not None and r.headers.get("Retry-After") else None
    except (TypeError, ValueError):
        return None


def default_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRY_STATUS
    return isinstance(exc, (httpx.TransportError, asyncio.TimeoutError, ConnectionError))


async def retry_async(fn: Callable[[], Awaitable[T]], *, attempts: int = 3, base: float = 0.5, cap: float = 30.0, jitter: bool = True,
                      retry_if: Callable[[BaseException], bool] = default_retryable,
                      sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> T:
    last: Optional[BaseException] = None
    for n in range(1, attempts + 1):
        try:
            return await fn()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            last = e
            if n >= attempts or not retry_if(e):
                raise
            await sleep(backoff_delay(n, base, cap, jitter, retry_after_of(e)))
    raise last  # pragma: no cover
