"""M56.S06.T002 outbound AI voice campaigns (staff API, mounted at /voice-campaigns).

Viewing needs CRM/sales view-all rights; flows, campaigns, contacts, the DNC list and wrap-up confirmation need edit-all rights.
A flow goes live only after a second person approves it; dialling is done by the hub job (app.services.voice_campaign_service.tick).
"""
from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.voice_cc import _audit, _manager, _viewer
from app.core.deps import get_current_user, get_db
from app.models.m49_voice import VoiceAiFlow, VoiceCampaign, VoiceCampaignAttempt, VoiceDnc
from app.services import voice_campaign_service as vcs
from app.services.contact_center_service import CCError

router = APIRouter()


def _need(ok: bool) -> None:
    if not ok:
        raise HTTPException(403, "Not enough permissions")


async def _get(db: AsyncSession, model, oid: uuid.UUID):
    o = await db.get(model, oid)
    if o is None:
        raise HTTPException(404, "Not Found")
    return o


async def _done(db: AsyncSession, coro):
    try:
        out = await coro
    except CCError as e:
        await db.rollback()
        raise HTTPException(e.status_code, str(e)) from None
    await db.commit()
    return out


def _flow(f: VoiceAiFlow) -> dict:
    return {"id": str(f.id), "key": f.key, "version": f.version, "purpose": f.purpose, "status": f.status,
            "created_by": str(f.created_by) if f.created_by else None, "approved_by": str(f.approved_by) if f.approved_by else None}


def _camp(c: VoiceCampaign) -> dict:
    return {"id": str(c.id), "name": c.name, "flow_id": str(c.flow_id), "language": c.language, "status": c.status,
            "window_start": c.window_start, "window_end": c.window_end, "days": c.days, "max_attempts": c.max_attempts,
            "max_concurrent": c.max_concurrent}


# ── flows ────────────────────────────────────────────────────────────────────

class FlowIn(BaseModel):
    spec: dict


@router.get("/flows")
async def list_flows(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_viewer(user))
    return [_flow(f) for f in (await db.execute(select(VoiceAiFlow).order_by(VoiceAiFlow.key, VoiceAiFlow.version))).scalars()]


@router.post("/flows")
async def create_flow(body: FlowIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    f = await _done(db, vcs.save_flow(db, body.spec, user.id))
    return _flow(f)


@router.post("/flows/{fid}/approve")
async def approve_flow(fid: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    f = await _get(db, VoiceAiFlow, fid)
    _audit(db, user, "FLOW_APPROVED", "voice_ai_flow", f.id, f.key)
    return _flow(await _done(db, vcs.approve_flow(db, f, user.id)))


# ── campaigns ────────────────────────────────────────────────────────────────

class CampaignIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    flow_id: uuid.UUID
    language: Literal["en", "sw", "tr"] = "en"
    consent_basis: str = Field(..., min_length=3, max_length=300)
    window_start: int = Field(8, ge=0, le=23)
    window_end: int = Field(19, ge=1, le=24)
    days: str = Field("012345", pattern=r"^[0-6]{1,7}$")
    holidays: list[str] = Field(default_factory=list, max_length=60)
    max_attempts: int = Field(3, ge=1, le=10)
    retry_minutes: int = Field(120, ge=15, le=10080)
    max_concurrent: int = Field(2, ge=1, le=50)


class ContactIn(BaseModel):
    phone: str = Field(..., max_length=30)
    customer_id: Optional[uuid.UUID] = None
    crm_record_id: Optional[uuid.UUID] = None
    dunning_case_id: Optional[uuid.UUID] = None


class ContactsIn(BaseModel):
    contacts: list[ContactIn] = Field(..., min_length=1, max_length=5000)


@router.get("")
async def list_campaigns(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_viewer(user))
    return [_camp(c) for c in (await db.execute(select(VoiceCampaign).order_by(VoiceCampaign.created_at.desc()))).scalars()]


@router.post("")
async def create_campaign(body: CampaignIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    await _get(db, VoiceAiFlow, body.flow_id)
    c = VoiceCampaign(**body.model_dump(), status="DRAFT", created_by=user.id)
    db.add(c)
    await db.commit()
    return _camp(c)


@router.post("/{cid}/contacts")
async def add_contacts(cid: uuid.UUID, body: ContactsIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    c = await _get(db, VoiceCampaign, cid)
    return await _done(db, vcs.add_contacts(db, c, [x.model_dump() for x in body.contacts]))


@router.post("/{cid}/{action}")
async def campaign_action(cid: uuid.UUID, action: Literal["start", "pause", "resume", "finish"], db: AsyncSession = Depends(get_db),
                          user=Depends(get_current_user)):
    _need(_manager(user))
    c = await _get(db, VoiceCampaign, cid)
    _audit(db, user, f"CAMPAIGN_{action.upper()}", "voice_campaign", c.id, c.name)
    return _camp(await _done(db, vcs.set_status(db, c, action)))


@router.get("/{cid}/attempts")
async def list_attempts(cid: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_viewer(user))
    rows = (await db.execute(select(VoiceCampaignAttempt).where(VoiceCampaignAttempt.campaign_id == cid)
                             .order_by(VoiceCampaignAttempt.created_at))).scalars()
    return [{"id": str(a.id), "contact_id": str(a.contact_id), "status": a.status, "error": a.error,
             "wrapup_draft": a.wrapup_draft, "wrapup_confirmed": a.wrapup_confirmed_at is not None} for a in rows]


class WrapupIn(BaseModel):
    text: Optional[str] = Field(None, max_length=4000)


@router.post("/attempts/{aid}/wrapup")
async def confirm_wrapup(aid: uuid.UUID, body: WrapupIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    a = await _get(db, VoiceCampaignAttempt, aid)
    a = await _done(db, vcs.confirm_wrapup(db, a, user.id, body.text))
    return {"id": str(a.id), "status": a.status, "wrapup_confirmed": True}


# ── do-not-call list ─────────────────────────────────────────────────────────

class DncIn(BaseModel):
    phone: str = Field(..., max_length=30)
    reason: Optional[str] = Field(None, max_length=200)


@router.get("/dnc")
async def list_dnc(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_viewer(user))
    return [{"id": str(d.id), "phone": d.phone, "reason": d.reason} for d in (await db.execute(select(VoiceDnc))).scalars()]


@router.post("/dnc")
async def add_dnc(body: DncIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    try:
        phone = vcs.e164(body.phone)
    except CCError as e:
        raise HTTPException(e.status_code, str(e)) from None
    d = (await db.execute(select(VoiceDnc).where(VoiceDnc.phone == phone))).scalar_one_or_none()
    if d is None:
        d = VoiceDnc(phone=phone, reason=body.reason, added_by=user.id)
        db.add(d)
        await db.commit()
    return {"id": str(d.id), "phone": d.phone}


@router.delete("/dnc/{did}")
async def delete_dnc(did: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(_manager(user))
    d = await _get(db, VoiceDnc, did)
    _audit(db, user, "DNC_REMOVED", "voice_dnc", d.id, d.phone)
    await db.delete(d)
    await db.commit()
    return {"ok": True}
