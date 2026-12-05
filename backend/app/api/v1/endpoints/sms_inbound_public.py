"""M56.S04.T002 inbound SMS: POST /public/sms/inbound/{token}, the reply URL set at Twilio (From, Body, MessageSid) or Africa's
Talking (from, text, id). The secret path token (SMS_INBOUND_TOKEN, constant-time compare; blank = off, 404) authenticates the
carrier. The company comes from the sender's phone (public resolver: voice_textbacks.phone_number). The text goes to the unified
inbox as an SMS conversation; STOP / START words update the SMS opt-out register."""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit as rl
from app.core.config import settings
from app.db.session import get_db
from app.services import textback_service

router = APIRouter(dependencies=[Depends(rl.limit_dep("sms_inbound", 120))])


@router.post("/{token}")
async def inbound(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    if not settings.SMS_INBOUND_TOKEN or not hmac.compare_digest(token.encode(), settings.SMS_INBOUND_TOKEN.encode()):
        raise HTTPException(404, "Not found")
    form = {k: str(v)[:2000] for k, v in (await request.form()).items()}
    twilio = "MessageSid" in form
    phone = form.get("From") or form.get("from") or ""
    body = form.get("Body") if twilio else form.get("text")
    mid = form.get("MessageSid") if twilio else form.get("id")
    res = await textback_service.inbound(db, phone, body or "", mid, "twilio" if twilio else "africastalking")
    await db.commit()
    if twilio:
        return Response("<Response/>", media_type="application/xml")
    return res
