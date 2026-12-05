"""M56.S06.T001 internal API of the voice-agent worker (`voice-agent/`, LiveKit Agents). Not for browsers or users.

Service token: `Authorization: Bearer <VOICE_AI_TOKEN>` (constant-time compare); no token configured, a missing or a wrong token
all answer 404. The company comes from the dialled number at call start and from the session id afterwards (public resolver);
every answer is produced by app.services.voice_ai_service (grounded service agent, CallLog, queue)."""
from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db
from app.services import voice_ai_service as va
from app.services.contact_center_service import CCError

router = APIRouter()


def _auth(request: Request) -> None:
    token = settings.VOICE_AI_TOKEN
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(404, "Not Found")


class StartIn(BaseModel):
    room: str = Field(..., max_length=120)
    did: str = Field(..., max_length=30)
    caller: str = Field("", max_length=30)


class TurnIn(BaseModel):
    text: str = Field(..., max_length=1000)


class CallbackIn(BaseModel):
    phone: str = Field(..., max_length=20)


class ResultIn(BaseModel):
    status: str = Field(..., max_length=12)          # ANSWERED | NO_ANSWER | BUSY | VOICEMAIL | FAILED


class OpenIn(BaseModel):
    room: str = Field(..., max_length=120)


class EndIn(BaseModel):
    recording_url: Optional[str] = Field(None, max_length=500)


async def _run(db: AsyncSession, coro):
    try:
        out = await coro
    except CCError as e:
        await db.rollback()
        raise HTTPException(e.status_code, str(e))
    await db.commit()
    return out


@router.post("/sessions", dependencies=[Depends(_auth)])
async def start_session(body: StartIn, db: AsyncSession = Depends(get_db)):
    s, greeting = await _run(db, va.start(db, body.room, body.did, body.caller))
    return {"session_id": str(s.id), "language": s.language, "status": s.status, "text": greeting}


@router.post("/sessions/{sid}/turn", dependencies=[Depends(_auth)])
async def caller_turn(sid: str, body: TurnIn, db: AsyncSession = Depends(get_db)):
    return await _run(db, va.turn(db, sid, body.text))


@router.post("/sessions/{sid}/transfer", dependencies=[Depends(_auth)])
async def transfer(sid: str, db: AsyncSession = Depends(get_db)):
    return await _run(db, va.transfer(db, sid))


@router.post("/sessions/{sid}/callback", dependencies=[Depends(_auth)])
async def callback(sid: str, body: CallbackIn, db: AsyncSession = Depends(get_db)):
    return await _run(db, va.callback(db, sid, body.phone))


@router.post("/sessions/{sid}/end", dependencies=[Depends(_auth)])
async def end(sid: str, body: EndIn, db: AsyncSession = Depends(get_db)):
    return await _run(db, va.end(db, sid, body.recording_url))


# ── M56.S06.T002 outbound campaign calls (company from the attempt id) ───────

@router.post("/attempts/{aid}/result", dependencies=[Depends(_auth)])
async def attempt_result(aid: str, body: ResultIn, db: AsyncSession = Depends(get_db)):
    from app.services import voice_campaign_service as vcs
    a = await _run(db, vcs.report(db, aid, body.status))
    return {"attempt_id": str(a.id), "status": a.status}


@router.post("/attempts/{aid}/session", dependencies=[Depends(_auth)])
async def attempt_session(aid: str, body: OpenIn, db: AsyncSession = Depends(get_db)):
    from app.services import voice_campaign_service as vcs
    s, opening = await _run(db, vcs.open_call(db, aid, body.room))
    return {"session_id": str(s.id), "language": s.language, "status": s.status, "text": opening}
