"""M57.S03.T001 change feed and snapshots for the FormuLab/PackLab servers (contract change_feed_page / snapshot_manifest).

External realm like /ecosystem: no staff session; a service account with feed.read, scoped to its own company.
GET /api/v1/sync/feed?cursor=&limit= | POST /api/v1/sync/snapshots | GET /api/v1/sync/snapshots/{snapshot_id}/{entity}?page=
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Body, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.ecosystem_identity import require_service_scope

public = APIRouter()   # no public routes (the external-realm registration includes one)
router = APIRouter()


async def _feed_call(fn, *args):
    """Contract error envelope for feed errors (cursor_expired, validation_failed, not_found)."""
    from fastapi.responses import JSONResponse

    from app.core import correlation
    from app.services.ecosystem_feed import FeedError
    try:
        return await fn(*args)
    except FeedError as exc:
        return JSONResponse(status_code=exc.status_code, content={
            "error": exc.detail, "code": exc.code, "detail": exc.detail, "retryable": False,
            "correlation_id": correlation.get_id() or str(uuid.uuid4())})


@router.post("/commands")
async def submit_command(response: Response, doc: dict = Body(...), db: AsyncSession = Depends(get_db),
                         p=Depends(require_service_scope("commands.write"))):
    """M57.S03.T002 contract command -> command_result (200 applied / pending_approval / rejected, stored and replayed per
    idempotency key). Refusals before acceptance answer the contract error envelope: 422 validation_failed, 403 forbidden,
    409 idempotency_conflict, 409 version_conflict (with current_version)."""
    from fastapi.responses import JSONResponse

    from app.core import correlation
    from app.services.ecosystem_commands import CommandError, handle
    try:
        result, replayed = await handle(db, doc, p.service)
    except CommandError as exc:
        await db.rollback()
        return JSONResponse(status_code=exc.status, content=exc.envelope(correlation.get_id() or str(uuid.uuid4())))
    await db.commit()
    response.headers["Idempotent-Replay"] = "true" if replayed else "false"
    return result


@router.get("/feed")
async def change_feed(cursor: str = "", limit: int = 500, db: AsyncSession = Depends(get_db),
                      p=Depends(require_service_scope("feed.read"))):
    """M57.S03.T001 contract change_feed_page: committed changes after the cursor, in commit order (410 cursor_expired: snapshot)."""
    from sqlalchemy import func, update

    from app.models.ecosystem_identity import ServiceAccount
    from app.services.ecosystem_feed import decode_cursor, feed_page
    out = await _feed_call(feed_page, db, p.service.company_id, cursor, limit)
    if not isinstance(out, dict):   # contract error envelope (cursor_expired, validation_failed): position unchanged
        await db.commit()
        return out
    # M57.S03.T009 sync health: how far this service account has read its company's feed
    # own audit A08: a re-read of an older page (a client retry) never moves the read position back
    await db.execute(update(ServiceAccount).where(ServiceAccount.id == p.service.id).values(
        last_feed_sequence=func.greatest(func.coalesce(ServiceAccount.last_feed_sequence, 0),
                                         decode_cursor(p.service.company_id, out["next_cursor"])), last_feed_at=func.now()))
    await db.commit()
    return out


class AckIn(BaseModel):
    sequence: int = Field(ge=0)
    cursor: Optional[str] = Field(None, max_length=200)    # M60 INT-R008 (optional): the next_cursor the client applied up to


@router.post("/feed/ack")
async def ack_feed(body: AckIn, db: AsyncSession = Depends(get_db), p=Depends(require_service_scope("feed.read"))):
    """M60 INT-023: the client confirms it APPLIED every change up to `sequence` (reading is not applying). Sync health measures
    the lag from this acknowledgement. Never moves backwards; a sequence beyond the feed's head, or beyond what this account was
    handed (feed or snapshot), is refused; with `cursor`, an ack from before a restore (other epoch) is 410 cursor_expired."""
    from app.services.ecosystem_feed import ack
    out = await _feed_call(ack, db, p.service.company_id, p.service.id, body.sequence, body.cursor)
    await db.commit()
    return out


@router.post("/load-plans/solve")
async def solve_load_plan(doc: dict = Body(...), p=Depends(require_service_scope("load_plan.solve"))):
    """M57.S03.T008: PackLab asks the shared load optimizer for a pallet/container/vehicle load proposal (the ERP keeps the
    decision). Same request/answer as the staff endpoint POST /api/v1/logistics/load-plans/solve."""
    from app.services import load_optimizer
    return await load_optimizer.solve(doc)


@router.post("/snapshots", status_code=201)
async def create_snapshot(db: AsyncSession = Depends(get_db), p=Depends(require_service_scope("feed.read"))):
    """M57.S03.T001 contract snapshot_manifest: a consistent snapshot at one sequence; follow the feed from resume_cursor."""
    from sqlalchemy import func, update

    from app.models.ecosystem_identity import ServiceAccount
    from app.services.ecosystem_feed import create_snapshot as make
    out = await make(db, p.service.company_id, p.service.id)
    # INT-R008: the snapshot hands this account everything up to as_of; it may acknowledge up to there once it applied it.
    # INT-N010: a strict client (contract 1.9.0) is handed the snapshot only when it confirms it complete (POST .../complete)
    await db.execute(update(ServiceAccount).where(ServiceAccount.id == p.service.id, ServiceAccount.ack_strict.is_(False)).values(
        last_feed_sequence=func.greatest(func.coalesce(ServiceAccount.last_feed_sequence, 0), out["as_of_sequence"])))
    await db.commit()
    return out


@router.post("/snapshots/{snapshot_id}/complete")
async def complete_snapshot(snapshot_id: uuid.UUID, db: AsyncSession = Depends(get_db), p=Depends(require_service_scope("feed.read"))):
    """INT-N010, contract 1.9.0: the client loaded every page of the snapshot. Hands it everything up to as_of_sequence (it may
    acknowledge up to there) and makes the account strict: acknowledgements need a cursor from now on. 410 for an expired snapshot."""
    from app.services.ecosystem_feed import complete_snapshot as done
    out = await _feed_call(done, db, p.service.company_id, p.service.id, snapshot_id)
    await db.commit()
    return out


@router.get("/snapshots/{snapshot_id}/{entity}")
async def snapshot_page(snapshot_id: uuid.UUID, entity: str, page: int = 1, db: AsyncSession = Depends(get_db),
                        p=Depends(require_service_scope("feed.read"))):
    """M57.S03.T001: one page (500 records) of an entity as of the snapshot's sequence, as contract change_event upserts."""
    from app.services.ecosystem_feed import snapshot_page as read
    return await _feed_call(read, db, p.service.company_id, snapshot_id, entity, page, p.service.id)
