"""M56.S04.T001 Instagram comment-to-DM automations, mounted under /social (RBAC READ from the parent router; every change
needs a marketing editor and writes an audit row). Going LIVE needs a second editor's approval of the exact content."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.access_control import has_any_permission
from app.core.deps import get_current_user, get_db
from app.models.audit_log import AuditLog
from app.models.crm import SocialChannel
from app.models.social_automation import SocialAutomation, SocialDMLog
from app.services import marketing_send_guard as mg
from app.services import social_automation_service as sas

router = APIRouter()
WRITE = ("marketing.edit", "social_media.edit", "crm.edit_all")


def _w(u) -> None:
    if not (u.is_superuser or has_any_permission(u, WRITE)):
        raise HTTPException(403, "Marketing editors only.")


def _audit(db, u, event: str, a: SocialAutomation, details: Optional[dict] = None) -> None:
    db.add(AuditLog(actor_id=getattr(u, "id", None), actor_email=getattr(u, "email", None), actor_name=getattr(u, "full_name", None),
                    event_type=f"SOCIAL_DM_AUTOMATION_{event}", module="marketing", target_type="social_automation",
                    target_id=str(a.id), details={"status": a.status, **(details or {})}))


class AutomationIn(BaseModel):
    channel_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)
    media_ids: list[str] = Field(default_factory=list, max_length=50)
    keywords: list[str] = Field(min_length=1, max_length=20)
    whole_word: bool = True
    message: str = Field(min_length=1, max_length=1000)
    link_url: Optional[str] = Field(None, max_length=500, pattern=r"^https://\S+$")
    daily_cap: int = Field(200, ge=1, le=5000)

    @field_validator("keywords")
    @classmethod
    def _kw(cls, v: list[str]) -> list[str]:
        out = [k.strip()[:60] for k in v if sas.fold(k)]
        if not out:
            raise ValueError("At least one keyword with letters or digits is needed.")
        return out

    @field_validator("media_ids")
    @classmethod
    def _media(cls, v: list[str]) -> list[str]:
        return [m.strip()[:120] for m in v if m.strip()]


def _out(a: SocialAutomation, stats: Optional[dict] = None) -> dict:
    return {"id": str(a.id), "channel_id": str(a.channel_id), "name": a.name, "media_ids": a.media_ids or [], "keywords": a.keywords or [],
            "whole_word": a.whole_word, "message": a.message, "link_url": a.link_url, "daily_cap": a.daily_cap, "status": a.status,
            "approval_id": str(a.approval_id) if a.approval_id else None, "created_by": a.created_by, "approved_by": a.approved_by,
            "clicks": a.clicks, **({"stats": stats} if stats is not None else {})}


async def _get(db: AsyncSession, aid: uuid.UUID) -> SocialAutomation:
    a = await db.get(SocialAutomation, aid, with_for_update=True)   # M56 gate: an edit and an approval never interleave
    if a is None:
        raise HTTPException(404, "Automation not found")
    return a


async def _channel(db: AsyncSession, cid: uuid.UUID) -> SocialChannel:
    ch = await db.get(SocialChannel, cid)
    if ch is None or ch.network != "instagram":
        raise HTTPException(422, "Comment-to-DM works on an Instagram channel of this company.")
    return ch


@router.get("/automations")
async def list_automations(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(SocialAutomation).order_by(SocialAutomation.created_at.desc()))).scalars().all()
    return {"enabled": sas.settings.SOCIAL_DM_AUTOMATION_ENABLED, "hourly_cap": sas.settings.SOCIAL_DM_HOURLY_CAP,
            "automations": [_out(a, await sas.stats(db, a)) for a in rows]}


@router.post("/automations", status_code=201)
async def create_automation(body: AutomationIn, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    _w(current_user)
    await _channel(db, body.channel_id)
    a = SocialAutomation(**body.model_dump(), link_slug=sas.new_slug(), status="DRAFT", created_by=current_user.username)
    db.add(a)
    await db.flush()
    _audit(db, current_user, "CREATED", a)
    await db.commit()
    return _out(a)


@router.put("/automations/{aid}")
async def update_automation(aid: uuid.UUID, body: AutomationIn, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    _w(current_user)
    a = await _get(db, aid)
    await _channel(db, body.channel_id)
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    a.status, a.approval_id, a.approved_by, a.approved_at = "DRAFT", None, None, None   # an edit voids the approval
    _audit(db, current_user, "EDITED", a)
    await db.commit()
    return _out(a)


@router.post("/automations/{aid}/submit")
async def submit_automation(aid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """Brand-claim check, then a second-editor approval request for exactly this content."""
    _w(current_user)
    a = await _get(db, aid)
    if a.status != "DRAFT":
        raise HTTPException(409, "Only a draft can be sent for approval.")
    from app.services import m51_image_gen as ig
    errors = ig.claim_check(await ig.brand_profile(db, None), a.message, None)
    if errors:
        raise HTTPException(422, "; ".join(e["message"] for e in errors)[:500])
    row = await mg.request(db, sas.KIND, a.id, sas.content(a), current_user, company_id=None)
    a.status, a.approval_id = "PENDING_APPROVAL", row.id
    _audit(db, current_user, "SUBMITTED", a)
    await db.commit()
    return _out(a)


class Decision(BaseModel):
    approve: bool


@router.post("/automations/{aid}/decide")
async def decide_automation(aid: uuid.UUID, body: Decision, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    _w(current_user)
    a = await _get(db, aid)
    if a.status != "PENDING_APPROVAL" or a.approval_id is None:
        raise HTTPException(409, "Nothing waiting for approval.")
    try:
        row = await mg.decide(db, a.approval_id, sas.KIND, current_user, body.approve)
    except mg.GuardError as e:
        raise HTTPException(e.status, e.detail) from None
    if body.approve and row.content_hash == mg.content_hash(sas.content(a)):
        a.status, a.approved_by, a.approved_at = "LIVE", current_user.username, datetime.now(timezone.utc)
    else:
        a.status, a.approval_id = "DRAFT", None
    _audit(db, current_user, "APPROVED" if a.status == "LIVE" else "REJECTED", a)
    await db.commit()
    return _out(a)


@router.post("/automations/{aid}/pause")
async def pause_automation(aid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    _w(current_user)
    a = await _get(db, aid)
    if a.status != "LIVE":
        raise HTTPException(409, "Only a live automation can be paused.")
    a.status = "PAUSED"
    _audit(db, current_user, "PAUSED", a)
    await db.commit()
    return _out(a)


@router.post("/automations/{aid}/resume")
async def resume_automation(aid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    _w(current_user)
    a = await _get(db, aid)
    if a.status != "PAUSED" or not a.approved_by:
        raise HTTPException(409, "Only a paused, approved automation can be resumed.")
    a.status = "LIVE"
    _audit(db, current_user, "RESUMED", a)
    await db.commit()
    return _out(a)


@router.post("/automations/kill-switch")
async def kill_switch(db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """Pause every live automation of this company at once."""
    _w(current_user)
    n = await sas.pause_all(db)
    db.add(AuditLog(actor_id=current_user.id, actor_email=getattr(current_user, "email", None), event_type="SOCIAL_DM_KILL_SWITCH",
                    module="marketing", target_type="social_automation", target_id="*", details={"paused": n}))
    await db.commit()
    return {"paused": n}


@router.get("/automations/{aid}/log")
async def automation_log(aid: uuid.UUID, limit: int = Query(100, le=500), db: AsyncSession = Depends(get_db)):
    await _get(db, aid)
    rows = (await db.execute(select(SocialDMLog).where(SocialDMLog.automation_id == aid)
                             .order_by(SocialDMLog.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "comment_id": r.comment_id, "commenter_name": r.commenter_name, "comment_text": r.comment_text,
             "matched_keyword": r.matched_keyword, "status": r.status, "error": r.error, "requeues": r.requeues, "clicks": r.clicks,
             "lead_id": str(r.lead_id) if r.lead_id else None, "sent_at": r.sent_at.isoformat() if r.sent_at else None,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]


@router.post("/channels/{cid}/dm-reauthorized")
async def dm_reauthorized(cid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """After the Instagram token is renewed: held replies are sent on the next tick."""
    _w(current_user)
    ch = await db.get(SocialChannel, cid)
    if ch is None:
        raise HTTPException(404, "Channel not found")
    ch.options = {k: v for k, v in (ch.options or {}).items() if k != "reauth_required"} or None
    flag_modified(ch, "options")
    db.add(AuditLog(actor_id=current_user.id, actor_email=getattr(current_user, "email", None), event_type="SOCIAL_DM_REAUTHORIZED",
                    module="marketing", target_type="social_channel", target_id=str(ch.id), details={}))
    await db.commit()
    return {"ok": True}
