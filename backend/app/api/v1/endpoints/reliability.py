"""M52.S01.T004 admin diagnostics: dead letters, safe replay, unknown-outcome reconciliation (prefix /api/v1/reliability).

Read: audit.view. Replay / reconcile / discard: integrations.edit (and every decision is written to the audit log).
Payloads and messages are stored redacted; local-simulated work is flagged ``simulated`` so it is never mistaken for real traffic."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import require_any_permission
from app.core.deps import get_current_user, get_db, require_permission
from app.models.audit_log import AuditLog
from app.models.m52_reliability import M52DeadLetter, M52DeadLetterEvent
from app.services import m52_reconcile  # noqa: F401  (registers the status-query / reconcile replayers)
from app.services import reliability_service as rel

router = APIRouter()
READ = Depends(require_permission("audit", "view"))

# M52.S01.T016: replay / reconcile / discard are authorised per SOURCE, never wider than the action they stand in for: replaying a webhook
# delivery is a superuser action (as its own retry endpoint); the others need the write right of the module the work belongs to.
SOURCE_PERMISSION = {"social_post": "marketing.edit", "mpesa_status_query": "finance.create", "mpesa_callback": "finance.create",
                     "mpesa_stk_push": "finance.create", "mpesa_so_status_query": "finance.create", "esign_reconcile": "sales.edit", "agent_job": "ai.edit"}
DEFAULT_PERMISSION = "integrations.edit"
# coarse gate (any write right a source may need; superusers pass): the exact per-source right is checked in the handler
ACT_ANY = Depends(require_any_permission(("integrations.edit", "marketing.edit", "finance.create", "sales.edit", "ai.edit")))


def authorize(user, source: str) -> None:
    from app.core.access_control import has_permission
    if source == "webhook_delivery":
        ok = bool(getattr(user, "is_superuser", False))
    else:
        ok = has_permission(user, SOURCE_PERMISSION.get(source, DEFAULT_PERMISSION))
    if not ok:
        raise HTTPException(403, "You may not act on dead letters of this source.")


async def _row_for(db: AsyncSession, dl_id: uuid.UUID, user) -> M52DeadLetter:
    row = await db.get(M52DeadLetter, dl_id)
    if row is None:
        raise HTTPException(404, "Dead letter not found.")
    authorize(user, row.source)
    return row


class ReconcileIn(BaseModel):
    delivered: bool
    note: str = Field(min_length=3, max_length=500)


class DiscardIn(BaseModel):
    note: str = Field(min_length=3, max_length=500)


def _fail(e: rel.ReliabilityError):
    raise HTTPException(e.status, e.detail) from None


def _audit(db: AsyncSession, user, event: str, row: M52DeadLetter) -> None:
    db.add(AuditLog(actor_id=user.id, event_type=event, module="reliability", target_type="dead_letter", target_id=str(row.id),
                    target_name=f"{row.source}:{row.reference_id or ''}"[:200], details={"status": row.status, "mode": row.mode}))


@router.get("/summary", dependencies=[READ])
async def summary(db: AsyncSession = Depends(get_db)):
    return await rel.summary(db)


@router.get("/dead-letters", dependencies=[READ])
async def list_dead_letters(status: Optional[str] = None, source: Optional[str] = None, mode: Optional[str] = None,
                            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: AsyncSession = Depends(get_db)):
    q = select(M52DeadLetter).order_by(M52DeadLetter.last_failed_at.desc()).limit(limit).offset(offset)
    for col, v in ((M52DeadLetter.status, status), (M52DeadLetter.source, source), (M52DeadLetter.mode, mode)):
        if v:
            q = q.where(col == v)
    return {"items": [rel.out(r) for r in (await db.execute(q)).scalars()]}


@router.get("/dead-letters/{dl_id}", dependencies=[READ])
async def get_dead_letter(dl_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    row = await db.get(M52DeadLetter, dl_id)
    if row is None:
        raise HTTPException(404, "Dead letter not found.")
    events = (await db.execute(select(M52DeadLetterEvent).where(M52DeadLetterEvent.dead_letter_id == dl_id)
                               .order_by(M52DeadLetterEvent.created_at))).scalars().all()
    return {**rel.out(row, with_payload=True),
            "events": [{"action": e.action, "actor": e.actor, "correlation_id": e.correlation_id, "detail": e.detail,
                        "at": e.created_at.isoformat()} for e in events]}


@router.post("/dead-letters/{dl_id}/replay", dependencies=[READ, ACT_ANY])
async def replay(dl_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    await _row_for(db, dl_id, user)
    try:
        row = await rel.replay(db, dl_id, user.username)
    except rel.ReliabilityError as e:
        _fail(e)
    _audit(db, user, "DEAD_LETTER_REPLAYED", row)
    await db.commit()
    return rel.out(row)


@router.post("/dead-letters/{dl_id}/reconcile", dependencies=[READ, ACT_ANY])
async def reconcile(dl_id: uuid.UUID, b: ReconcileIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    await _row_for(db, dl_id, user)
    try:
        row = await rel.reconcile(db, dl_id, user.username, b.delivered, b.note)
    except rel.ReliabilityError as e:
        _fail(e)
    _audit(db, user, "DEAD_LETTER_RECONCILED", row)
    await db.commit()
    return rel.out(row)


@router.post("/dead-letters/{dl_id}/discard", dependencies=[READ, ACT_ANY])
async def discard(dl_id: uuid.UUID, b: DiscardIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    await _row_for(db, dl_id, user)
    try:
        row = await rel.discard(db, dl_id, user.username, b.note)
    except rel.ReliabilityError as e:
        _fail(e)
    _audit(db, user, "DEAD_LETTER_DISCARDED", row)
    await db.commit()
    return rel.out(row)
