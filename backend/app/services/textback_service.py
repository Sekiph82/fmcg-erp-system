"""M56.S04.T002 missed-call text-back: a caller whose inbound call nobody answered gets ONE short transactional SMS per window.

Behaviour only (clean-room): missed-call-textback (no licence) and auto-reply-calls (Android) gave the idea, no code is taken.
- queue(): called from contact_center_service.request_callback(missed=True), i.e. the existing NO_ANSWER / overflow -> callback
  path. One row per phone per TEXTBACK_WINDOW_MINUTES (advisory lock per phone); a second miss inside the window only counts up.
  An opted-out phone (sms_consent register: STOP) gets a SKIPPED_OPTED_OUT row and no provider call. Answered calls never get here.
- The wording follows the queue's language (en/sw/tr) and the team's availability preset (IN_MEETING / DRIVING / AT_LUNCH /
  CUSTOM; AVAILABLE when someone is free or on a call) and carries the queue's public booking link. No marketing content.
- process_due(): hub_tick sends due rows through sms_sender.send_text (provider_client). A carrier failure keeps the callback as it
  is and retries after 1, 5, 15 minutes (3 attempts, then FAILED). A sent SMS is also a crm_channel_messages row (channel SMS),
  so it shows in the unified inbox, and the customer timeline lists it with the carrier's cost.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.m49_voice import VoicePresence, VoiceQueue, VoiceTextback

PRESETS = ("AVAILABLE", "IN_MEETING", "DRIVING", "AT_LUNCH", "CUSTOM")
LANGS = ("en", "sw", "tr")
BACKOFF_MIN = (1, 5, 15)
SMS_ACCOUNT = "sms"     # crm_channel_messages.account_id of the company's SMS line

TEMPLATES = {
    "en": {"AVAILABLE": "{company}: sorry we missed your call. We will call you back soon.{link}",
           "IN_MEETING": "{company}: sorry we missed your call, we are in a meeting. We will call you back after it.{link}",
           "DRIVING": "{company}: sorry we missed your call, we are on the road. We will call you back when we stop.{link}",
           "AT_LUNCH": "{company}: sorry we missed your call, we are at lunch. We will call you back within the hour.{link}",
           "CUSTOM": "{company}: sorry we missed your call. {note}{link}"},
    "sw": {"AVAILABLE": "{company}: samahani hatukupokea simu yako. Tutakupigia tena hivi karibuni.{link}",
           "IN_MEETING": "{company}: samahani hatukupokea simu yako, tuko kwenye mkutano. Tutakupigia baada yake.{link}",
           "DRIVING": "{company}: samahani hatukupokea simu yako, tuko safarini. Tutakupigia tukisimama.{link}",
           "AT_LUNCH": "{company}: samahani hatukupokea simu yako, tuko kwenye chakula cha mchana. Tutakupigia ndani ya saa moja.{link}",
           "CUSTOM": "{company}: samahani hatukupokea simu yako. {note}{link}"},
    "tr": {"AVAILABLE": "{company}: aramanızı kaçırdık, özür dileriz. Sizi en kısa sürede geri arayacağız.{link}",
           "IN_MEETING": "{company}: aramanızı kaçırdık, toplantıdayız. Toplantıdan sonra sizi arayacağız.{link}",
           "DRIVING": "{company}: aramanızı kaçırdık, yoldayız. Durduğumuzda sizi arayacağız.{link}",
           "AT_LUNCH": "{company}: aramanızı kaçırdık, öğle yemeğindeyiz. Bir saat içinde sizi arayacağız.{link}",
           "CUSTOM": "{company}: aramanızı kaçırdık, özür dileriz. {note}{link}"},
}
LINK = {"en": " Or book a time: {url}", "sw": " Au chagua muda: {url}", "tr": " Ya da randevu alın: {url}"}


def now() -> datetime:
    return datetime.now(timezone.utc)


async def _preset(db: AsyncSession, queue: Optional[VoiceQueue]) -> tuple[str, Optional[str]]:
    """The team's state: AVAILABLE when a member is free or on a call; else the newest preset among the members who set one."""
    ids = [uuid.UUID(str(m)) for m in (queue.member_user_ids or [])] if queue is not None else []
    if not ids:
        return "AVAILABLE", None
    rows = (await db.execute(select(VoicePresence).where(VoicePresence.user_id.in_(ids))
                             .order_by(VoicePresence.status_since.desc()))).scalars().all()
    if any(p.status in ("AVAILABLE", "BUSY") for p in rows):
        return "AVAILABLE", None
    for p in rows:
        if p.preset and p.preset != "AVAILABLE" and (p.preset != "CUSTOM" or p.custom_text):
            return p.preset, p.custom_text
    return "AVAILABLE", None


async def render(db: AsyncSession, queue: Optional[VoiceQueue], preset: str, note: Optional[str]) -> tuple[str, str]:
    from app.core.tenant_context import current_company_id
    from app.models.company import Company
    from app.models.meetings import BookingPage
    lang = queue.language if queue is not None and queue.language in LANGS else "en"
    cid = current_company_id.get()
    company = (await db.execute(select(Company.name).where(Company.id == cid))).scalar_one_or_none() if cid else None
    link = ""
    if queue is not None and queue.booking_page_id:
        slug = (await db.execute(select(BookingPage.slug).where(BookingPage.id == queue.booking_page_id))).scalar_one_or_none()
        if slug:
            link = LINK[lang].format(url=f"{settings.PUBLIC_APP_URL.rstrip('/')}/book/{slug}")
    tpl = ((queue.textback_templates or {}).get(preset) if queue is not None else None) or TEMPLATES[lang][preset]
    vals = {"company": company or settings.PROJECT_NAME, "link": link, "note": (note or "").strip()}
    body = tpl.replace("{company}", vals["company"]).replace("{note}", vals["note"]).replace("{link}", vals["link"])
    return lang, " ".join(body.split())[:480]


async def queue(db: AsyncSession, phone: str, queue_id: Optional[uuid.UUID], call_id: Optional[uuid.UUID],
                callback_id: Optional[uuid.UUID]) -> Optional[VoiceTextback]:
    """At most one text-back per phone per window; a repeat miss counts up. Caller commits."""
    from app.models.sales import Customer
    from app.models.voip import CallLog
    from app.services import sms_consent
    if not settings.TEXTBACK_ENABLED or not phone:
        return None
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("textback:" + phone))))
    since = now() - timedelta(minutes=max(1, settings.TEXTBACK_WINDOW_MINUTES))
    tb = (await db.execute(select(VoiceTextback).where(VoiceTextback.phone_number == phone, VoiceTextback.created_at >= since)
                           .order_by(VoiceTextback.created_at.desc()).limit(1).with_for_update())).scalar_one_or_none()
    if tb is not None:
        if call_id is None or tb.call_id != call_id:      # the same missed call re-sent does not count twice
            tb.missed_count += 1
            tb.call_id = call_id or tb.call_id
        return tb
    q = await db.get(VoiceQueue, queue_id) if queue_id else None
    preset, note = await _preset(db, q)
    lang, body = await render(db, q, preset, note)
    call = await db.get(CallLog, call_id) if call_id else None
    customer_id = call.customer_id if call is not None else None
    if customer_id is None:
        bare = phone.lstrip("+")
        customer_id = (await db.execute(select(Customer.id).where(or_(Customer.phone == phone, Customer.phone == bare,
                                                                      Customer.phone == "+" + bare)).limit(1))).scalar_one_or_none()
    out = await sms_consent.is_opted_out(db, phone)
    tb = VoiceTextback(phone_number=phone, callback_id=callback_id, call_id=call_id, queue_id=q.id if q else None,
                       customer_id=customer_id, language=lang, preset=preset, body=body,
                       status="SKIPPED_OPTED_OUT" if out else "PENDING", next_attempt_at=None if out else now())
    db.add(tb)
    await db.flush()
    return tb


async def send_one(db: AsyncSession, tb: VoiceTextback) -> str:
    from app.models.crm import CRMChannelMessage
    from app.services import sms_consent, sms_sender
    if await sms_consent.is_opted_out(db, tb.phone_number):          # a STOP that arrived after the miss
        tb.status, tb.next_attempt_at = "SKIPPED_OPTED_OUT", None
        return tb.status
    if not sms_sender.configured():
        tb.status, tb.next_attempt_at, tb.error = "NOT_CONFIGURED", None, "SMS is not set up"
        return tb.status
    tb.attempts += 1
    try:
        res = await sms_sender.send_text(sms_consent.norm_phone(tb.phone_number), tb.body)
    except sms_sender.SmsError as e:
        tb.error = str(e)[:300]
        if e.retry and tb.attempts < len(BACKOFF_MIN):
            tb.next_attempt_at = now() + timedelta(minutes=BACKOFF_MIN[tb.attempts - 1])
        else:
            tb.status, tb.next_attempt_at = "FAILED", None
        return tb.status
    tb.status, tb.next_attempt_at, tb.sent_at, tb.error = "SENT", None, now(), None
    tb.provider, tb.provider_message_id, tb.cost = res["provider"], res["message_id"], res["cost"]
    db.add(CRMChannelMessage(channel="SMS", account_id=SMS_ACCOUNT, thread_id=sms_consent.norm_phone(tb.phone_number)[:120],
                             external_id=f"{res['provider']}:{res['message_id']}" if res["message_id"] else None,
                             direction="OUT", sender=None, body=tb.body, status="SENT"))
    return tb.status


async def process_due(db: AsyncSession, at: Optional[datetime] = None, limit: int = 50) -> dict:
    """Send the due text-backs of the current company, one row per transaction (skip-locked: two workers never double-send)."""
    counts: dict = {}
    for _ in range(limit):
        tb = (await db.execute(select(VoiceTextback).where(VoiceTextback.status == "PENDING",
                               VoiceTextback.next_attempt_at <= (at or now())).order_by(VoiceTextback.next_attempt_at)
                               .limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
        if tb is None:
            break
        st = await send_one(db, tb)
        await db.commit()
        key = "RETRY" if st == "PENDING" else st
        counts[key] = counts.get(key, 0) + 1
    return counts


async def inbound(db: AsyncSession, phone: str, body: str, message_id: Optional[str], provider: str) -> dict:
    """An SMS the caller sent back: into the unified inbox (once per carrier id) and STOP/START onto the opt-out register."""
    from sqlalchemy.dialects.postgresql import insert

    from app.models.crm import CRMChannelMessage
    from app.services import sms_consent
    p = sms_consent.norm_phone(phone)
    if not p:
        return {"stored": False}
    ext = f"{provider}:{message_id}"[:120] if message_id else None
    res = await db.execute(insert(CRMChannelMessage).values(id=uuid.uuid4(), channel="SMS", account_id=SMS_ACCOUNT,
                                                            thread_id=p[:120], external_id=ext, direction="IN", sender=p,
                                                            body=(body or "")[:2000], status="RECEIVED")
                           .on_conflict_do_nothing(constraint="uq_crm_channel_message_ext"))
    stored = res.rowcount == 1
    consent = await sms_consent.handle_inbound(db, p, body) if stored else None
    return {"stored": stored, "consent": consent}
