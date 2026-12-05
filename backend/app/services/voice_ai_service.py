"""Voice AI agent sessions (M56.S06.T001): the ERP half of the voice-agent worker (`voice-agent/`, LiveKit Agents).

The worker is a thin voice shell. It never decides anything: each caller turn (speech already turned into text) is sent here and
answered by the grounded website-chat agent (`service_agent.respond`: approved knowledge with citations, the caller's own orders
and invoices only, refund/cancel/price requests refused and handed to a person, safety words escalated into a lot-linked consumer
complaint). Every call has a CallLog (transcript, consent, retention: the existing contact-centre rules) and a chat session that
holds the turns, so supervisors, retention and transcripts are shared with the contact centre and the CRM inbox.

* Company: from the dialled number (voice_queues.did, ai_agent on) at call start, from the session id afterwards.
* Caller: identified by caller id against an active POVU CONNECT / portal user's phone; no match = anonymous (no order data).
  ponytail: caller id can be spoofed; order data still needs the order reference. Add an OTP step before invoice data if needed.
* Consent: the greeting asks; "yes"/1 records consent, anything else means no recording (a recording link is then ignored).
* Hand-off: a refused or handed-off turn puts the call in the queue's waiting list (VoiceQueueEntry); the worker transfers.
* Restart: start() with the same room returns the same session; sessions with no turn for VOICE_AI_STALE_MINUTES are closed by
  the hub job, so a crashed worker leaves no open CallLog.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.m49_voice import VoiceAiSession, VoiceQueue, VoiceQueueEntry
from app.models.voip import CallLog
from app.services.contact_center_service import CCError, digits, keep_recording, record_consent, request_callback

E164 = re.compile(r"\+[1-9]\d{7,14}")
YES = re.compile(r"^\W*(yes|yeah|ok(ay)?|sure|i agree|1|ndiyo|ndio|sawa|evet|tamam|kabul)\W*$", re.I)
NO = re.compile(r"^\W*(no|nope|don'?t|do not|2|hapana|hayır|hayir|istemiyorum)\W*$", re.I)

VOICE = {
    "en": {"greet": "Hello, this is the POVU assistant. This call may be recorded to improve our service. Say yes or press 1 to agree, "
                    "or say no or press 2. Then tell me how I can help: order status, invoices, products or a person.",
           "consent_yes": "Thank you. How can I help you today?",
           "consent_no": "Understood, this call will not be recorded. How can I help you today?",
           "transfer": "I am connecting you to a member of our team now. Please stay on the line.",
           "callback": "Thank you. We will call you back on that number.",
           "bye": "Thank you for calling POVU. Goodbye."},
    "sw": {"greet": "Habari, huyu ni msaidizi wa POVU. Simu hii inaweza kurekodiwa ili kuboresha huduma. Sema ndiyo au bonyeza 1 "
                    "kukubali, au sema hapana au bonyeza 2. Kisha niambie nikusaidie vipi: hali ya oda, ankara, bidhaa au mtu.",
           "consent_yes": "Asante. Nikusaidie vipi leo?",
           "consent_no": "Sawa, simu hii haitarekodiwa. Nikusaidie vipi leo?",
           "transfer": "Ninakuunganisha na mtu kutoka timu yetu sasa. Tafadhali subiri kwenye simu.",
           "callback": "Asante. Tutakupigia tena kwa nambari hiyo.",
           "bye": "Asante kwa kupiga simu POVU. Kwaheri."},
    "tr": {"greet": "Merhaba, POVU asistanı. Hizmetimizi geliştirmek için bu görüşme kaydedilebilir. Kabul için evet deyin veya 1'e "
                    "basın, istemiyorsanız hayır deyin veya 2'ye basın. Sonra nasıl yardımcı olabileceğimi söyleyin: sipariş durumu, "
                    "faturalar, ürünler veya bir temsilci.",
           "consent_yes": "Teşekkürler. Size nasıl yardımcı olabilirim?",
           "consent_no": "Anlaşıldı, bu görüşme kaydedilmeyecek. Size nasıl yardımcı olabilirim?",
           "transfer": "Sizi şimdi ekibimizden birine bağlıyorum. Lütfen hatta kalın.",
           "callback": "Teşekkürler. Sizi bu numaradan geri arayacağız.",
           "bye": "POVU'yu aradığınız için teşekkürler. İyi günler."},
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _say(s: VoiceAiSession, key: str) -> str:
    return VOICE.get(s.language, VOICE["en"])[key]


async def _portal_account(db: AsyncSession, e164: str) -> Optional[uuid.UUID]:
    """The one active portal / CONNECT account whose user has this phone; several accounts on one number = anonymous."""
    from app.models.portal import PortalUser, phone_e164
    num = phone_e164(e164)
    if not num:
        return None
    rows = set((await db.execute(select(PortalUser.portal_account_id).where(
        PortalUser.phone_e164 == num, PortalUser.is_active.is_(True), PortalUser.connect_deprovisioned_at.is_(None)))).scalars().all())
    return rows.pop() if len(rows) == 1 else None


async def start(db: AsyncSession, room: str, did: str, caller: str) -> tuple[VoiceAiSession, str]:
    room = (room or "").strip()[:120]
    if not room:
        raise CCError("A room is required.", 422)
    s = (await db.execute(select(VoiceAiSession).where(VoiceAiSession.room == room))).scalar_one_or_none()
    if s is not None:                                    # a restarted worker picks the same call up again
        return s, _say(s, "greet") if s.consent is None else _say(s, "consent_yes" if s.consent else "consent_no")
    queue = (await db.execute(select(VoiceQueue).where(VoiceQueue.did == digits(did).lstrip("+"), VoiceQueue.ai_agent.is_(True),
                                                       VoiceQueue.is_active.is_(True)))).scalar_one_or_none()
    if queue is None:
        raise CCError("No voice agent answers this number.", 404)
    from app.models.crm import CRMChatMessage, CRMChatSession
    from app.services.service_agent import _portal_customer
    e164 = digits(caller)[:20] or "unknown"
    t = _now()
    acct = await _portal_account(db, e164)
    chat = CRMChatSession(token_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest(), visitor_name=f"Phone caller {e164}",
                          status="BOT", portal_account_id=acct, ip_hash=hashlib.sha256(f"voice:{e164}".encode()).hexdigest(),
                          page_url="voice-ai", created_at=t, last_message_at=t)
    db.add(chat)
    await db.flush()
    cust = await _portal_customer(db, chat)
    call = CallLog(call_ref=f"AI-{uuid.uuid4().hex[:12].upper()}", direction="INBOUND", phone_number=e164, customer_id=cust,
                   started_at=t.replace(tzinfo=None), provider="livekit-agent", provider_session_id=room, status="ANSWERED",
                   transcript="", transcript_language=queue.language)
    db.add(call)
    await db.flush()
    s = VoiceAiSession(room=room, queue_id=queue.id, call_id=call.id, chat_session_id=chat.id, caller=e164, language=queue.language,
                       started_at=t, last_turn_at=t)
    db.add(s)
    db.add(CRMChatMessage(session_id=chat.id, sender="BOT", body=_say(s, "greet"), created_at=t))
    await db.flush()
    return s, _say(s, "greet")


async def _get(db: AsyncSession, sid: str, active: bool = True) -> VoiceAiSession:
    try:
        s = await db.get(VoiceAiSession, uuid.UUID(str(sid)), with_for_update=True)
    except ValueError:
        s = None
    if s is None:
        raise CCError("Voice session not found.", 404)
    if active and s.status != "ACTIVE":
        raise CCError("This call has ended.", 409)
    return s


def _log(call: Optional[CallLog], who: str, text: str) -> None:
    if call is not None:
        call.transcript = ((call.transcript or "") + f"{who}: {text}\n")[-60000:]


async def turn(db: AsyncSession, sid: str, text: str) -> dict:
    """One caller turn. Returns {text, action}; action is "transfer" (the call is in the queue now) or None."""
    from app.models.crm import CRMChatMessage, CRMChatSession
    from app.services import service_agent
    from app.services.crm_chat_service import HANDOFF_WORDS
    s = await _get(db, sid)
    text = (text or "").strip()[:1000]
    if not text:
        raise CCError("Nothing was said.", 422)
    call = await db.get(CallLog, s.call_id) if s.call_id else None
    t = _now()
    s.turns, s.last_turn_at = s.turns + 1, t
    _log(call, "Caller", service_agent.redact(text))
    if s.flow_state is not None:                                     # M56.S06.T002 campaign call: the approved flow speaks
        from app.services import voice_campaign_service
        r = await voice_campaign_service.flow_turn(db, s, call, text)
        _log(call, "Agent", r["text"])
        await db.flush()
        if r["action"] == "end":
            await end(db, str(s.id))
        return r
    chat = await db.get(CRMChatSession, s.chat_session_id)
    if s.consent is None and (YES.match(text) or NO.match(text)):    # the answer to the greeting's consent question
        s.consent = bool(YES.match(text))
        if call is not None:
            record_consent(call, s.consent, "voice agent greeting: " + text[:40])
        answer, action = _say(s, "consent_yes" if s.consent else "consent_no"), None
    else:
        r = await service_agent.respond(db, chat, text, HANDOFF_WORDS)
        answer, action = r.text, None
        if r.handoff:
            answer = (_say(s, "transfer") if r.kind == "handoff" else f"{r.text} {_say(s, 'transfer')}")
            await _enqueue(db, s, call)
            action = "transfer"
    db.add_all([CRMChatMessage(session_id=chat.id, sender="VISITOR", body=text, created_at=t),
                CRMChatMessage(session_id=chat.id, sender="BOT", body=answer, created_at=t + timedelta(milliseconds=1))])
    chat.last_message_at = t
    _log(call, "Agent", answer)
    await db.flush()
    return {"text": answer, "action": action}


async def _enqueue(db: AsyncSession, s: VoiceAiSession, call: Optional[CallLog]) -> None:
    chat_id = s.chat_session_id
    if s.queue_id is not None:
        db.add(VoiceQueueEntry(queue_id=s.queue_id, call_id=s.call_id, phone_number=s.caller, state="WAITING", enqueued_at=_now()))
    s.status = "TRANSFERRED"
    if call is not None:
        call.follow_up_required = True
    from app.models.crm import CRMChatSession
    chat = await db.get(CRMChatSession, chat_id) if chat_id else None
    if chat is not None:
        chat.status = "WAITING"


async def transfer(db: AsyncSession, sid: str) -> dict:
    s = await _get(db, sid)
    call = await db.get(CallLog, s.call_id) if s.call_id else None
    await _enqueue(db, s, call)
    _log(call, "Agent", _say(s, "transfer"))
    await db.flush()
    return {"text": _say(s, "transfer"), "action": "transfer"}


async def callback(db: AsyncSession, sid: str, phone: str) -> dict:
    """A callback to a number the caller keyed in (DTMF) or said; it must be E.164 (+2547...)."""
    s = await _get(db, sid)
    phone = (phone or "").strip()
    if not E164.fullmatch(phone):
        raise CCError("The phone number must be in international format, e.g. +254712345678.", 422)
    await request_callback(db, phone, s.queue_id, s.call_id)
    call = await db.get(CallLog, s.call_id) if s.call_id else None
    _log(call, "Agent", _say(s, "callback"))
    await db.flush()
    return {"text": _say(s, "callback"), "action": None}


async def end(db: AsyncSession, sid: str, recording_url: Optional[str] = None, status: str = "ENDED") -> dict:
    """Idempotent. A recording link is kept only with consent (https, retention date): contact-centre rule."""
    s = await _get(db, sid, active=False)
    call = await db.get(CallLog, s.call_id) if s.call_id else None
    stored = False
    if call is not None:
        stored = bool(recording_url) and keep_recording(call, recording_url)
    if s.ended_at is None:
        t = _now()
        s.ended_at = t
        if s.status == "ACTIVE":
            s.status = status
        if call is not None and call.ended_at is None:
            call.ended_at = t.replace(tzinfo=None)
            call.duration_seconds = int((t - s.started_at).total_seconds())
            call.status, call.outcome = "COMPLETED", "ANSWERED"
            call.transcription_status = "DONE" if call.transcript else None
    if s.attempt_id is not None:                                      # M56.S06.T002 campaign call: attempt, contact, wrap-up draft
        from app.services import voice_campaign_service
        await voice_campaign_service.finish_attempt(db, s, call)
    await db.flush()
    return {"text": _say(s, "bye"), "status": s.status, "recording_stored": stored}


async def close_stale(db: AsyncSession) -> int:
    """Hub job: calls whose worker went away (no turn for VOICE_AI_STALE_MINUTES) are closed, the CallLog with them."""
    cut = _now() - timedelta(minutes=int(settings.VOICE_AI_STALE_MINUTES))
    ids = (await db.execute(select(VoiceAiSession.id).where(VoiceAiSession.ended_at.is_(None),
                                                            VoiceAiSession.last_turn_at < cut).limit(200))).scalars().all()
    for i in ids:
        await end(db, str(i), status="ABANDONED")
    return len(ids)
