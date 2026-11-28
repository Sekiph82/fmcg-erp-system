"""M52 MK-2: SMS opt-out register and the one gate every MARKETING / campaign SMS goes through.

Transactional SMS (OTP, order and delivery notices: sms_sender.send_otp_sms, customer_messaging.notify_customer) does NOT use this
gate and keeps working for an opted-out phone: a STOP to marketing is not a STOP to "your order is on the way".
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.m52_sms import SmsOptOut

log = logging.getLogger(__name__)

STOP_WORDS = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "ACHA", "DUR"}     # exact keywords, case-insensitive
START_WORDS = {"START", "UNSTOP", "ANZA", "BASLA", "BAŞLA"}
FOOTER = " Reply STOP to opt out."


def norm_phone(phone: Optional[str]) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return f"+{digits}" if digits else ""


async def set_status(db: AsyncSession, phone: str, status: str, source: str) -> Optional[str]:
    """Record the latest event for a phone; returns the previous status (None if new). Caller commits."""
    p, now = norm_phone(phone), datetime.now(timezone.utc)
    if not p:
        raise ValueError("phone is empty")
    inserted = (await db.execute(insert(SmsOptOut).values(id=uuid.uuid4(), phone=p, status=status, source=source[:100], updated_at=now)
                                 .on_conflict_do_nothing(index_elements=["company_id", "phone"]))).rowcount == 1
    if inserted:
        return None
    row = (await db.execute(select(SmsOptOut).where(SmsOptOut.phone == p).with_for_update())).scalar_one()
    prev = row.status
    row.status, row.source, row.updated_at = status, source[:100], now
    await db.flush()
    return prev


async def is_opted_out(db: AsyncSession, phone: str) -> bool:
    p = norm_phone(phone)
    return bool(p) and (await db.execute(select(SmsOptOut.id).where(SmsOptOut.phone == p, SmsOptOut.status == "OPTED_OUT"))).first() is not None


async def handle_inbound(db: AsyncSession, phone: str, body: Optional[str]) -> Optional[str]:
    """Call this from the SMS provider's inbound webhook: STOP words opt the phone out, START words opt it back in.
    Returns OPTED_OUT / OPTED_IN, or None for any other text. Caller commits."""
    word = (body or "").strip().upper()
    if word in STOP_WORDS:
        await set_status(db, phone, "OPTED_OUT", f"inbound:{word}")
        return "OPTED_OUT"
    if word in START_WORDS:
        await set_status(db, phone, "OPTED_IN", f"inbound:{word}")
        return "OPTED_IN"
    return None


async def send_marketing_sms(db: AsyncSession, phone: Optional[str], body: str) -> str:
    """Marketing / campaign SMS. Returns: opted-out / no-phone / not-configured / failed / sent. Never raises.
    The consent check happens first, so an opted-out phone costs no provider call; the opt-out footer is appended."""
    from app.services import customer_messaging as cm
    p = norm_phone(phone)
    if len(p) < 10:
        return "no-phone"
    if await is_opted_out(db, p):
        return "opted-out"
    if not (settings.SMS_PROVIDER in ("africastalking", "twilio") and settings.SMS_ACCOUNT_SID and settings.SMS_AUTH_TOKEN):
        return "not-configured"
    text = body if "STOP" in body.upper() else body.rstrip() + FOOTER
    try:
        await cm.send_sms(p, text)
        return "sent"
    except Exception as exc:
        log.warning("marketing SMS to %s failed: %s", p, exc)
        return "failed"
