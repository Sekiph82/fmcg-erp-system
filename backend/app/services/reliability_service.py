"""M52.S01.T004 dead letters, safe replay and unknown-outcome reconciliation.

State machine (every transition is a locked, audited step; nothing here can send twice):
  record(FAILED)             -> OPEN
  record(UNKNOWN_OUTCOME)    -> NEEDS_RECONCILIATION        (a mutating call whose answer never arrived: NEVER auto-replayed)
  OPEN --replay--> REPLAYING (claim committed first) -> REPLAYED | OPEN (failed again) | NEEDS_RECONCILIATION (answer lost again)
  NEEDS_RECONCILIATION --reconcile(DELIVERED)--> RECONCILED_DELIVERED (closed, nothing is sent)
  NEEDS_RECONCILIATION --reconcile(NOT_DELIVERED)--> OPEN (a human confirmed the provider never got it; replay allowed)
  OPEN | NEEDS_RECONCILIATION --discard--> DISCARDED
A REPLAYING row older than REPLAY_STALE_MIN (worker crashed mid-replay) becomes NEEDS_RECONCILIATION: the outcome is unknown.
Replayers are registered per ``source``; a source without one can only be reconciled or discarded by a person.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import correlation
from app.core.provider_http import egress_mode
from app.core.safe_log import redact, redact_text, safe_exc
from app.models.m52_reliability import M52DeadLetter, M52DeadLetterEvent

log = logging.getLogger(__name__)
REPLAY_STALE_MIN = 15
MODE_LABEL = {"local": "LOCAL_SIMULATED", "live": "REAL", "off": "OFF"}
Replayer = Callable[[AsyncSession, M52DeadLetter], Awaitable[str]]     # -> "OK" | "FAILED:<why>" | "UNKNOWN:<why>"
REPLAYERS: dict[str, Replayer] = {}


class ReliabilityError(Exception):
    def __init__(self, detail: str, status: int = 409):
        super().__init__(detail)
        self.detail, self.status = detail, status


def register_replayer(source: str, fn: Replayer) -> None:
    REPLAYERS[source] = fn


def current_mode() -> str:
    return MODE_LABEL.get(egress_mode(), "REAL")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _event(db: AsyncSession, dl_id, action: str, actor: Optional[str], detail: Optional[str] = None) -> None:
    db.add(M52DeadLetterEvent(dead_letter_id=dl_id, action=action, actor=actor, correlation_id=correlation.get_id(),
                              detail=redact_text(detail, 500) if detail else None))


async def record(db: AsyncSession, source: str, key: str, *, kind: str = "FAILED", provider: Optional[str] = None,
                 reference_type: Optional[str] = None, reference_id: Optional[str] = None, payload: Optional[dict] = None,
                 error: Optional[BaseException | str] = None, error_code: Optional[str] = None, mode: Optional[str] = None) -> M52DeadLetter:
    """Idempotent on ``key`` (one row per failing unit of work; a repeat bumps attempts). Payload and message are redacted
    before they are stored. Flushes; the caller commits."""
    if kind not in ("FAILED", "UNKNOWN_OUTCOME"):
        raise ValueError("kind")
    msg = safe_exc(error) if isinstance(error, BaseException) else redact_text(error or "", 500) or None
    status = "OPEN" if kind == "FAILED" else "NEEDS_RECONCILIATION"
    stmt = insert(M52DeadLetter).values(
        source=source[:60], kind=kind, status=status, provider=(provider or None) and provider[:60], mode=mode or current_mode(),
        reference_type=reference_type, reference_id=reference_id and str(reference_id)[:80], idempotency_key=key[:200],
        correlation_id=correlation.get_id(), error_code=(error_code or None) and error_code[:60], error_message=msg,
        payload=redact(payload) if payload is not None else None, attempts=1, replay_count=0)
    stmt = stmt.on_conflict_do_update(
        index_elements=[M52DeadLetter.idempotency_key],
        set_={"attempts": M52DeadLetter.attempts + 1, "last_failed_at": func.now(), "error_message": msg,
              "correlation_id": correlation.get_id(),
              # a closed item that fails again re-opens; an unknown outcome stays unknown until a person decides
              "status": case((M52DeadLetter.status.in_(("REPLAYED", "REPLAYING")), status), else_=M52DeadLetter.status)}
    ).returning(M52DeadLetter.id)
    dl_id = (await db.execute(stmt)).scalar_one()
    row = await db.get(M52DeadLetter, dl_id, populate_existing=True)
    _event(db, dl_id, "RECORDED", None, f"{kind}: {msg or ''}")
    await db.flush()
    return row


async def record_isolated(source: str, key: str, **kw) -> None:
    """Record from its OWN session and transaction, so the dead letter survives the caller's rollback. Never raises."""
    try:
        from app.db.session import AsyncSessionLocal
        async with AsyncSessionLocal() as s:
            await record(s, source, key, **kw)
            await s.commit()
    except Exception:
        log.warning("could not record dead letter %s", source, exc_info=True)


async def recover_stuck(db: AsyncSession) -> int:
    cut = _now() - timedelta(minutes=REPLAY_STALE_MIN)
    rows = (await db.execute(select(M52DeadLetter).where(M52DeadLetter.status == "REPLAYING", M52DeadLetter.last_failed_at < cut)
                             .with_for_update(skip_locked=True))).scalars().all()
    for r in rows:
        r.status = "NEEDS_RECONCILIATION"
        r.kind = "UNKNOWN_OUTCOME"
        _event(db, r.id, "REPLAY_UNKNOWN", None, "Replay interrupted; the provider may have received it.")
    return len(rows)


async def _locked(db: AsyncSession, dl_id) -> M52DeadLetter:
    row = (await db.execute(select(M52DeadLetter).where(M52DeadLetter.id == dl_id).with_for_update()
                            .execution_options(populate_existing=True))).scalar_one_or_none()
    if row is None:
        raise ReliabilityError("Dead letter not found.", 404)
    return row


async def replay(db: AsyncSession, dl_id, actor: str) -> M52DeadLetter:
    """Replay one OPEN item. The claim (status REPLAYING) is committed BEFORE the replayer runs, so a second click, a second
    worker or a crash can never run it twice; an UNKNOWN outcome is never replayed (reconcile it first)."""
    row = await _locked(db, dl_id)
    if row.status == "NEEDS_RECONCILIATION":
        raise ReliabilityError("The outcome of this item is unknown: confirm on the provider whether it arrived, then reconcile it.")
    if row.status != "OPEN":
        raise ReliabilityError(f"Only an OPEN item can be replayed (this one is {row.status}).")
    fn = REPLAYERS.get(row.source)
    if fn is None:
        raise ReliabilityError("This source has no automatic replay; reconcile or discard it.")
    row.status, row.last_failed_at = "REPLAYING", _now()
    row.replay_count += 1
    _event(db, row.id, "REPLAY_STARTED", actor)
    await db.commit()
    try:
        result = await fn(db, row)
    except ReliabilityError:
        await db.rollback()
        row = await _locked(db, dl_id)
        row.status = "OPEN"
        _event(db, row.id, "REPLAY_FAILED", actor, "Replay refused.")
        await db.commit()
        raise
    except Exception as e:                                   # the call itself blew up: we cannot tell whether it went out
        await db.rollback()
        row = await _locked(db, dl_id)
        row.status, row.kind, row.error_message = "NEEDS_RECONCILIATION", "UNKNOWN_OUTCOME", safe_exc(e)
        _event(db, row.id, "REPLAY_UNKNOWN", actor, safe_exc(e))
        await db.commit()
        return row
    row = await _locked(db, dl_id)
    if result == "OK":
        row.status, row.resolved_by, row.resolved_at = "REPLAYED", actor, _now()
        _event(db, row.id, "REPLAY_OK", actor)
    elif result.startswith("UNKNOWN"):
        row.status, row.kind, row.error_message = "NEEDS_RECONCILIATION", "UNKNOWN_OUTCOME", redact_text(result, 500)
        _event(db, row.id, "REPLAY_UNKNOWN", actor, result)
    else:
        row.status, row.attempts, row.error_message = "OPEN", row.attempts + 1, redact_text(result, 500)
        _event(db, row.id, "REPLAY_FAILED", actor, result)
    await db.commit()
    return row


async def reconcile(db: AsyncSession, dl_id, actor: str, delivered: bool, note: str) -> M52DeadLetter:
    if not (note or "").strip():
        raise ReliabilityError("A reconciliation note (what you checked at the provider) is required.", 422)
    row = await _locked(db, dl_id)
    if row.status != "NEEDS_RECONCILIATION":
        raise ReliabilityError(f"Only an item needing reconciliation can be reconciled (this one is {row.status}).")
    if delivered:
        row.status, row.resolved_by, row.resolved_at = "RECONCILED_DELIVERED", actor, _now()
    else:
        row.status, row.kind = "OPEN", "FAILED"
    row.resolution_note = redact_text(note, 500)
    _event(db, row.id, "RECONCILED", actor, ("delivered: " if delivered else "not delivered: ") + note)
    await db.commit()
    return row


async def discard(db: AsyncSession, dl_id, actor: str, note: str) -> M52DeadLetter:
    if not (note or "").strip():
        raise ReliabilityError("A reason is required to discard an item.", 422)
    row = await _locked(db, dl_id)
    if row.status not in ("OPEN", "NEEDS_RECONCILIATION"):
        raise ReliabilityError(f"This item is {row.status} and cannot be discarded.")
    row.status, row.resolved_by, row.resolved_at, row.resolution_note = "DISCARDED", actor, _now(), redact_text(note, 500)
    _event(db, row.id, "DISCARDED", actor, note)
    await db.commit()
    return row


def out(r: M52DeadLetter, with_payload: bool = False) -> dict:
    d = {"id": str(r.id), "source": r.source, "kind": r.kind, "status": r.status, "provider": r.provider, "mode": r.mode,
         "simulated": r.mode != "REAL", "reference_type": r.reference_type, "reference_id": r.reference_id,
         "correlation_id": r.correlation_id, "error_code": r.error_code, "error_message": r.error_message,
         "attempts": r.attempts, "replay_count": r.replay_count, "first_failed_at": r.first_failed_at.isoformat() if r.first_failed_at else None,
         "last_failed_at": r.last_failed_at.isoformat() if r.last_failed_at else None, "resolved_by": r.resolved_by,
         "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None, "resolution_note": r.resolution_note,
         "can_replay": r.status == "OPEN" and r.source in REPLAYERS}
    if with_payload:
        d["payload"] = r.payload
    return d


async def summary(db: AsyncSession) -> dict:
    await recover_stuck(db)
    await db.commit()
    rows = (await db.execute(select(M52DeadLetter.status, M52DeadLetter.mode, func.count()).group_by(M52DeadLetter.status, M52DeadLetter.mode))).all()
    return {"egress_mode": egress_mode(), "mode_label": current_mode(), "replayable_sources": sorted(REPLAYERS),
            "counts": [{"status": s, "mode": m, "count": n} for s, m, n in rows]}


# ── built-in replayer: outbound webhook deliveries (lineage guard in manual_retry_delivery prevents a second replay) ──
async def _replay_webhook(db: AsyncSession, row: M52DeadLetter) -> str:
    import uuid
    from app.models.webhook import DeliveryStatus
    from app.services import webhook_service as ws
    new = await ws.manual_retry_delivery(db, uuid.UUID(row.reference_id))
    if new is None:
        raise ReliabilityError("The delivery was already replayed, or its subscription is inactive.")
    return "OK" if new.status == DeliveryStatus.SENT else f"FAILED: delivery ended {new.status.value}"


register_replayer("webhook_delivery", _replay_webhook)
