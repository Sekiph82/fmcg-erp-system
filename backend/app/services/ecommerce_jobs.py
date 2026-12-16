"""M60 periodic web-shop reconcile (hub tick): orders each connected store changed recently, behind the webhooks (which can be missed).
Runs for the company the tick acts for; a store that is not configured is skipped; one store failing never stops the others."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)
LOOKBACK = timedelta(days=3)
EVERY = timedelta(minutes=10)      # the hub ticks faster; the platforms need no more than this
_last: dict = {"at": None}


async def hub_job(db: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    if _last["at"] is not None and now - _last["at"] < EVERY:
        return
    _last["at"] = now
    await tick(db, now)


async def tick(db: AsyncSession, now: datetime | None = None) -> dict:
    since = (now or datetime.now(timezone.utc)) - LOOKBACK
    out: dict = {}
    from app.services import ecommerce_platforms
    for plat in ecommerce_platforms.configured_platforms():
        client = None
        try:
            client = plat.client()
            r = await plat.module.reconcile_recent(db, client, since)
            out[plat.code] = {"checked": r.checked, "cancelled": r.cancelled, "exceptions": r.exceptions, "failed": r.failed}
        except Exception:   # noqa: BLE001
            await db.rollback()
            log.exception("%s reconcile failed", plat.code)
            out[plat.code] = {"error": True}
        finally:
            if client is not None:
                await client.aclose()
    return out
