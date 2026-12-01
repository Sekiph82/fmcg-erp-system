"""M52.S01.T003/T004 scheduled reconcile ticks (run from hub_tick, every worker, claim-per-row so workers share the work):

- M-Pesa: STK pushes still PENDING after a grace period are queried at Daraja (the local simulator unless PROVIDER_EGRESS=live) and
  settled through the same payment-link path as a callback (a late SUCCESS is honoured: the money moved).
- e-Sign: envelopes stuck in an open state are reconciled with the provider (read-only status/find calls).
- Media: stale RUNNING jobs fail, QUEUED jobs are rescheduled after a restart.
Failures land in the dead-letter console. Replayers are registered only where a replay is a READ (status query / reconcile);
a failed STK push or an unknown callback is reconcile-only because repeating it could prompt or charge the customer twice.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import reliability_service as rel

log = logging.getLogger(__name__)
MPESA_GRACE = timedelta(minutes=2)
MPESA_WINDOW = timedelta(hours=24)
ESIGN_RECHECK = timedelta(minutes=5)


async def _mpesa_one(db: AsyncSession, tx_id) -> str:
    from app.services import mpesa_daraja_service as mp
    from app.services import payment_link_service
    tx = await mp.check_transaction_status(db, tx_id)
    await payment_link_service.on_mpesa_callback(db, tx)
    return tx.status.value if hasattr(tx.status, "value") else str(tx.status)


async def mpesa_pending_tick(db: AsyncSession, limit: int = 20, now: datetime | None = None) -> int:
    """Every pending STK push: the integrations ledger (any related_entity_type) and the sales-order pushes (field app, portal,
    /sales/orders/{id}/mpesa). Sales-order pushes are queried only when Daraja credentials exist (an unconfigured push is a simulation
    with nothing to ask)."""
    from app.core.config import settings
    n = await _integration_pending(db, limit, now)
    if settings.MPESA_CONFIGURED:
        n += await _sales_pending(db, limit, now)
    return n


async def _sales_pending(db: AsyncSession, limit: int, now: datetime | None) -> int:
    from app.models.sales import MpesaTransaction, MpesaTxStatus
    from app.services import mpesa_service as ms
    now = now or datetime.now(timezone.utc)
    seen, done = [], 0
    for _ in range(limit):
        tx = (await db.execute(select(MpesaTransaction).where(
            MpesaTransaction.status == MpesaTxStatus.PENDING, MpesaTransaction.mpesa_request_id.isnot(None),
            MpesaTransaction.created_at < now - MPESA_GRACE, MpesaTransaction.created_at > now - MPESA_WINDOW,
            MpesaTransaction.id.notin_(seen)).order_by(MpesaTransaction.created_at).limit(1).with_for_update(skip_locked=True))).scalars().first()
        if tx is None:
            break
        tx_id = tx.id
        seen.append(tx_id)
        try:
            await ms.query_status(db, tx_id)
            await db.commit()
        except Exception as e:
            await db.rollback()
            await rel.record_isolated("mpesa_so_status_query", f"mpesa-so-q:{tx_id}", provider="mpesa", reference_type="so_mpesa_tx",
                                      reference_id=str(tx_id), error=e, error_code="status_query_failed")
        done += 1
    return done


async def _integration_pending(db: AsyncSession, limit: int, now: datetime | None) -> int:
    from app.models.integrations import IntegrationMpesaTransaction, MpesaTxStatus
    now = now or datetime.now(timezone.utc)
    seen, done = [], 0
    for _ in range(limit):
        tx = (await db.execute(select(IntegrationMpesaTransaction).where(
            IntegrationMpesaTransaction.status == MpesaTxStatus.PENDING, IntegrationMpesaTransaction.checkout_request_id.isnot(None),
            IntegrationMpesaTransaction.channel == "integration",
            IntegrationMpesaTransaction.created_at < now - MPESA_GRACE, IntegrationMpesaTransaction.created_at > now - MPESA_WINDOW,
            IntegrationMpesaTransaction.id.notin_(seen)).order_by(IntegrationMpesaTransaction.created_at).limit(1)
            .with_for_update(skip_locked=True))).scalars().first()
        if tx is None:
            break
        tx_id = tx.id
        seen.append(tx_id)
        try:
            await _mpesa_one(db, tx_id)
            await db.commit()
        except Exception as e:
            await db.rollback()
            await rel.record_isolated("mpesa_status_query", f"mpesa-q:{tx_id}", provider="mpesa", reference_type="mpesa_tx",
                                      reference_id=str(tx_id), error=e, error_code="status_query_failed")
        done += 1
    return done


async def esign_open_tick(db: AsyncSession, limit: int = 20, now: datetime | None = None) -> int:
    from app.models.m48_esign import ESignEnvelope
    from app.services import esign_provider_service as esp
    now = now or datetime.now(timezone.utc)
    seen, done = [], 0
    for _ in range(limit):
        env = (await db.execute(select(ESignEnvelope).where(
            ESignEnvelope.status.in_(esp.OPEN), ESignEnvelope.id.notin_(seen),
            or_(ESignEnvelope.last_checked_at.is_(None), ESignEnvelope.last_checked_at < now - ESIGN_RECHECK))
            .order_by(ESignEnvelope.last_checked_at.asc().nullsfirst()).limit(1).with_for_update(skip_locked=True))).scalars().first()
        if env is None:
            break
        env_id = env.id
        seen.append(env_id)
        try:
            await esp.reconcile(db, env_id, "tick")
            await db.commit()
        except Exception as e:
            await db.rollback()
            await rel.record_isolated("esign_reconcile", f"esign-r:{env_id}", provider="esign", reference_type="esign_envelope",
                                      reference_id=str(env_id), error=e, error_code="reconcile_failed")
        done += 1
    return done


async def dead_letter_recovery_tick(db: AsyncSession) -> int:
    """A REPLAYING item whose worker died becomes NEEDS_RECONCILIATION (was done as a side effect of GET /summary)."""
    n = await rel.recover_stuck(db)
    await db.commit()
    return n


async def media_recovery_tick(db: AsyncSession) -> int:
    from app.services import m51_media_tools as mt
    n = await mt.recover_stale(db)
    await db.commit()
    return n + await mt.run_pending(db)


# ── replayers (reads only) ───────────────────────────────────────────────────

async def _replay_mpesa_query(db: AsyncSession, row) -> str:
    import uuid
    return "OK" if await _mpesa_one(db, uuid.UUID(row.reference_id)) else "FAILED: no status"


async def _replay_mpesa_so_query(db: AsyncSession, row) -> str:
    import uuid
    from app.services import mpesa_service as ms
    tx = await ms.query_status(db, uuid.UUID(row.reference_id))
    return "OK" if tx.status.value != "pending" else "FAILED: still pending at Daraja"


async def _replay_esign_reconcile(db: AsyncSession, row) -> str:
    import uuid
    from app.services import esign_provider_service as esp
    await esp.reconcile(db, uuid.UUID(row.reference_id), "replay")
    return "OK"


rel.register_replayer("mpesa_status_query", _replay_mpesa_query)
rel.register_replayer("esign_reconcile", _replay_esign_reconcile)
rel.register_replayer("mpesa_so_status_query", _replay_mpesa_so_query)
