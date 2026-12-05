"""M56.S05.T001 job heartbeats for the external monitor (Uptime Kuma sidecar, pull-only).

beat(job, ok) records the last success / failure time of a background job: every CRM-loop stage (outbound mail = the outbox,
social posts, Slack, sequences, campaigns, workflows, automation) and every hub_tick job (M-Pesa / e-sign reconcile, payment
attempts, SLAs, POS holds, comment-to-DM, text-backs ...). It never raises: monitoring must not break a job.
snapshot() is what GET /api/v1/ops/job-heartbeats returns: job names, timestamps and a stale flag only.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.ops_heartbeat import OpsJobHeartbeat

log = logging.getLogger(__name__)
STALE_AFTER = timedelta(minutes=15)      # the CRM loop and hub_tick run every 15 s; 15 min without success = stuck


async def beat(job: str, ok: bool = True, at: Optional[datetime] = None) -> None:
    from app.db.session import AsyncSessionLocal
    now = at or datetime.now(timezone.utc)
    col = "last_success_at" if ok else "last_failure_at"
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(insert(OpsJobHeartbeat).values(job=job[:80], **{col: now})
                             .on_conflict_do_update(index_elements=["job"], set_={col: now}))
            await db.commit()
    except Exception:   # noqa: BLE001
        log.warning("job heartbeat %s not recorded", job, exc_info=True)


async def snapshot(db, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    jobs = []
    for h in (await db.execute(select(OpsJobHeartbeat).order_by(OpsJobHeartbeat.job))).scalars():
        stale = h.last_success_at is None or now - h.last_success_at > STALE_AFTER
        jobs.append({"job": h.job, "last_success_at": h.last_success_at.isoformat() if h.last_success_at else None,
                     "last_failure_at": h.last_failure_at.isoformat() if h.last_failure_at else None, "stale": stale})
    stale = [j["job"] for j in jobs if j["stale"]]
    return {"checked_at": now.isoformat(), "stale_count": len(stale), "stale": stale, "jobs": jobs}
