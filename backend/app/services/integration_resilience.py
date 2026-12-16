"""Shared retry policy and per-company circuit breaker for connectors (M60 INT-052 / INT-055).

Retry: exponential backoff with full jitter; a provider's Retry-After always wins (bounded); only errors that are safe to try
again are retried (connection never established, 429, 5xx) -- never a request whose outcome is unknown.
Circuit breaker: kept per company + connector in `integration_circuit_state`. After FAILURE_THRESHOLD consecutive failures it
OPENS and refuses calls until a cooldown that doubles on every consecutive trip (1 min .. 1 h); then ONE probe call is allowed
(HALF_OPEN): success CLOSES it, failure re-opens it. Opening raises one outage alert to the people who hold integrations.edit.
SLA: each connector has a target (minutes without a success); `check_sla` alerts once a day per connector that misses it.
"""
from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional, TypeVar

import httpx
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secret_masking import mask_text
from app.models.integrations import IntegrationCircuit

log = logging.getLogger(__name__)
T = TypeVar("T")

FAILURE_THRESHOLD = 5
COOLDOWN_BASE_SECONDS = 60
COOLDOWN_MAX_SECONDS = 3600
RETRY_AFTER_MAX_SECONDS = 300.0
CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"


# ── retry ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3             # total tries, first one included
    base: float = 0.5             # seconds; the ceiling of try n is base * 2**(n-1)
    cap: float = 30.0
    jitter: bool = True           # full jitter: uniform(0, ceiling)


class TransientError(Exception):
    """Raise from a call to ask for a retry. retry_after: the provider's Retry-After in seconds, when it sent one."""
    def __init__(self, message: str = "", retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


SAFE_TO_RETRY = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, TransientError)   # the request never reached the provider


def parse_retry_after(value: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    """Retry-After as seconds (integer or HTTP-date); None when absent or unreadable."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        when = parsedate_to_datetime(value)
        return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())
    except (TypeError, ValueError):
        return None


def retry_delay(attempt: int, policy: RetryPolicy = RetryPolicy(), retry_after: Optional[float] = None,
                rng: Callable[[], float] = random.random) -> float:
    """Seconds to wait after failed try number `attempt` (1-based). A provider's Retry-After wins (bounded)."""
    if retry_after is not None:
        return min(float(retry_after), RETRY_AFTER_MAX_SECONDS)
    ceiling = min(policy.cap, policy.base * 2 ** (attempt - 1))
    return rng() * ceiling if policy.jitter else ceiling


def raise_for_transient(resp: httpx.Response) -> httpx.Response:
    """429 and 5xx -> TransientError carrying Retry-After; anything else is returned unchanged."""
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientError(str(resp.status_code), parse_retry_after(resp.headers.get("Retry-After")))
    return resp


async def call_with_retry(fn: Callable[[], Awaitable[T]], policy: RetryPolicy = RetryPolicy(),
                          sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                          rng: Callable[[], float] = random.random) -> T:
    """Run `fn`; retry only errors that are safe to repeat. The last error is re-raised after policy.attempts tries."""
    for attempt in range(1, policy.attempts + 1):
        try:
            return await fn()
        except SAFE_TO_RETRY as e:
            if attempt == policy.attempts:
                raise
            await sleep(retry_delay(attempt, policy, getattr(e, "retry_after", None), rng))
    raise RuntimeError("unreachable")


# ── circuit breaker ──────────────────────────────────────────────────────────

# the active company's rows only, even for a role that is not subject to row-level security (tests, maintenance scripts)
_MINE = text("company_id = app_default_company_id()")


def cooldown_seconds(trip_count: int) -> int:
    return min(COOLDOWN_BASE_SECONDS * 2 ** max(0, trip_count - 1), COOLDOWN_MAX_SECONDS)


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _row(db: AsyncSession, connector: str) -> IntegrationCircuit:
    await db.execute(insert(IntegrationCircuit).values(connector=connector, state=CLOSED, consecutive_failures=0, trip_count=0)
                     .on_conflict_do_nothing(index_elements=["company_id", "connector"]))
    return (await db.execute(select(IntegrationCircuit).where(IntegrationCircuit.connector == connector, _MINE)
                             .with_for_update())).scalar_one()


async def before_call(db: AsyncSession, connector: str, now: Optional[datetime] = None) -> tuple[bool, Optional[datetime]]:
    """(allowed, retry_at). OPEN refuses until its cooldown ends, then lets ONE probe through (HALF_OPEN)."""
    now = now or datetime.now(timezone.utc)
    row = await _row(db, connector)
    if row.state == CLOSED:
        return True, None
    due = _utc(row.next_attempt_at)
    if due and now < due:
        return False, due
    row.state, row.next_attempt_at = HALF_OPEN, now + timedelta(seconds=COOLDOWN_BASE_SECONDS)   # other callers wait for the probe
    await db.flush()
    return True, None


async def record_success(db: AsyncSession, connector: str, now: Optional[datetime] = None) -> None:
    row = await _row(db, connector)
    row.state, row.consecutive_failures, row.trip_count = CLOSED, 0, 0
    row.opened_at = row.next_attempt_at = row.last_error = None
    row.last_success_at = now or datetime.now(timezone.utc)
    await db.flush()


async def record_failure(db: AsyncSession, connector: str, error: Optional[str], now: Optional[datetime] = None) -> bool:
    """Count a failed call. Returns True when this failure OPENED a closed breaker (the moment to alert)."""
    now = now or datetime.now(timezone.utc)
    row = await _row(db, connector)
    was_closed = row.state == CLOSED
    row.consecutive_failures += 1
    row.last_error = mask_text(error, 300) if error else None
    if row.state == HALF_OPEN or row.consecutive_failures >= FAILURE_THRESHOLD:
        row.trip_count += 1
        row.state, row.opened_at = OPEN, now
        row.next_attempt_at = now + timedelta(seconds=cooldown_seconds(row.trip_count))
    await db.flush()
    return was_closed and row.state == OPEN


async def circuit_view(db: AsyncSession) -> dict[str, dict]:
    rows = (await db.execute(select(IntegrationCircuit).where(_MINE))).scalars().all()
    return {r.connector: {"state": r.state, "consecutive_failures": r.consecutive_failures,
                          "next_attempt_at": _utc(r.next_attempt_at), "last_error": r.last_error} for r in rows}


# ── alerts ───────────────────────────────────────────────────────────────────

async def alert_integration_admins(db: AsyncSession, title: str, message: str, connector: str) -> int:
    """In-app notice (and push through the normal Notification path) to everyone who holds integrations.edit."""
    from app.services.notifications_service import notify_permission_holders
    try:
        return await notify_permission_holders(db, "integrations.edit", title, message, reference_type="integration",
                                               reference_id=connector, module="integrations")
    except Exception:   # an alert problem must never break the connector run
        log.exception("could not send the outage alert for %s", connector)
        await db.rollback()
        return 0


async def alert_outage(db: AsyncSession, connector: str, label: str, error: Optional[str]) -> int:
    return await alert_integration_admins(
        db, f"{label}: connector paused after repeated failures",
        f"{label} failed {FAILURE_THRESHOLD} times in a row and is paused; it is tried again automatically. "
        f"Last error: {mask_text(error, 200) or 'unknown'}", connector)


def sla_missed(last_success: Optional[datetime], sla_minutes: int, now: Optional[datetime] = None) -> bool:
    """True when the connector has succeeded before but not within its SLA target."""
    if last_success is None:
        return False
    return (now or datetime.now(timezone.utc)) - _utc(last_success) > timedelta(minutes=sla_minutes)


async def check_sla(db: AsyncSession, now: Optional[datetime] = None) -> list[str]:
    """Hub job: alert (once a day each) for every connected connector that missed its SLA target. Returns their keys."""
    from app.services import integration_console_service as console
    now = now or datetime.now(timezone.utc)
    alerted: list[str] = []
    for row in (await console.overview(db))["connectors"]:
        if row["health"] in ("NOT_CONNECTED", "DISABLED", "STUB_ONLY", "SIMULATED") or not row["can_sync"]:
            continue
        if not (row["health"] == "FAILING" or sla_missed(row["last_success_at"], row["sla_minutes"], now)):
            continue
        circ = await _row(db, row["provider"])
        last = _utc(circ.sla_alerted_at)
        if last and now - last < timedelta(hours=24):
            continue
        circ.sla_alerted_at = now
        await db.commit()
        await alert_integration_admins(
            db, f"{row['label']}: SLA missed",
            f"{row['label']} has had no successful run within {row['sla_minutes']} minutes (health: {row['health']}).", row["provider"])
        alerted.append(row["provider"])
    return alerted
