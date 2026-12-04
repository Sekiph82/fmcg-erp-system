"""M36.S03.T005 website live chat with a help-article bot, hand-off to people and CRM lead creation.

- Visitor: starts a chat on the embeddable page (/chat); gets a random token (stored as SHA-256) that is the
  only way to read or write that chat. No login, no cookies.
- Spam controls: honeypot field, message length limits, per keyed-IP-hash limits on new chats and messages.
- Bot: answers from PUBLISHED PUBLIC help articles only (the knowledge base); otherwise, or when the visitor
  asks for a person, the chat is handed off (status WAITING) and appears in the CRM inbox for staff.
- Lead: created only when the visitor gives an e-mail address and ticks consent; deduplicated against open
  leads of the same e-mail (no lead is ever matched across companies).
- Retention: closed chats older than CHAT_RETENTION_DAYS are deleted with their messages.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.crm import CRMChatMessage, CRMChatSession

NEW_CHATS_PER_HOUR = 5          # per connection (keyed IP hash)
ALL_NEW_CHATS_PER_HOUR = 300    # whole site: stops floods from rotating addresses
MESSAGES_PER_MINUTE = 12
MAX_MESSAGES_PER_CHAT = 300     # per visitor chat, ever
RETENTION_DAYS = 365
BOT_IDLE_DAYS = 7               # chats that never reached a person are removed after a week of silence
HANDOFF_WORDS = re.compile(r"\b(human|person|agent|someone|representative|call me|speak to)\b", re.I)


class ChatRefused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def start(db: AsyncSession, *, ip: Optional[str], name: Optional[str], email: Optional[str], consent: bool,
                page_url: Optional[str], honeypot: Optional[str], portal_user=None) -> tuple[CRMChatSession, str]:
    from app.services.crm_lead_capture_service import ip_hash

    if honeypot:
        raise ChatRefused(400, "Chat could not be started.")
    hashed = ip_hash(ip)
    site = (await db.execute(select(func.count()).select_from(CRMChatSession).where(
        CRMChatSession.created_at >= _now() - timedelta(hours=1)))).scalar_one()
    if site >= ALL_NEW_CHATS_PER_HOUR:
        raise ChatRefused(429, "Chat is busy right now; please try again later or e-mail us.")
    if hashed:
        recent = (await db.execute(select(func.count()).select_from(CRMChatSession).where(
            CRMChatSession.ip_hash == hashed, CRMChatSession.created_at >= _now() - timedelta(hours=1)))).scalar_one()
        if recent >= NEW_CHATS_PER_HOUR:
            raise ChatRefused(429, "Too many chats from your connection; please try again later.")
    token = secrets.token_urlsafe(32)
    now = _now()
    if portal_user is not None:   # signed-in portal visitor: identity from the portal session, not from typed fields
        name, email = portal_user.full_name, portal_user.email      # consent stays what the visitor ticked
    sess = CRMChatSession(token_hash=_digest(token), visitor_name=(name or None), visitor_email=(email or "").lower() or None,
                          consent_given=bool(consent and email), status="BOT", ip_hash=hashed, page_url=page_url,
                          portal_account_id=portal_user.portal_account_id if portal_user is not None else None,
                          created_at=now, last_message_at=now)
    db.add(sess)
    await db.flush()
    db.add(CRMChatMessage(session_id=sess.id, sender="BOT", created_at=now,
                          body="Hello! I am the POVU assistant. Ask about our products, orders or deliveries, "
                               "or type 'person' to talk to our team."))
    if sess.consent_given:
        await _ensure_lead(db, sess)
    await db.flush()
    return sess, token


async def by_token(db: AsyncSession, session_id, token: str, lock: bool = False) -> CRMChatSession:
    q = select(CRMChatSession).where(CRMChatSession.id == session_id, CRMChatSession.token_hash == _digest(token))
    sess = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if sess is None:
        raise ChatRefused(404, "Chat not found.")
    return sess


async def visitor_says(db: AsyncSession, sess: CRMChatSession, body: str, *, email: Optional[str] = None,
                       consent: bool = False, photo: Optional[dict] = None) -> list[CRMChatMessage]:
    """photo (POVU CONNECT): {} for a picture that could not be taken, else the stored file; body is its caption."""
    if sess.status == "CLOSED":
        raise ChatRefused(409, "This chat is closed. Start a new one if you need help.")
    recent = (await db.execute(select(func.count()).select_from(CRMChatMessage).where(
        CRMChatMessage.session_id == sess.id, CRMChatMessage.sender == "VISITOR",
        CRMChatMessage.created_at >= _now() - timedelta(minutes=1)))).scalar_one()
    if recent >= MESSAGES_PER_MINUTE:
        raise ChatRefused(429, "You are sending messages too fast.")
    total = (await db.execute(select(func.count()).select_from(CRMChatMessage).where(
        CRMChatMessage.session_id == sess.id, CRMChatMessage.sender == "VISITOR"))).scalar_one()
    if total >= MAX_MESSAGES_PER_CHAT:
        raise ChatRefused(429, "This chat is very long; please start a new one or e-mail us.")
    now = _now()
    out = [CRMChatMessage(session_id=sess.id, sender="VISITOR", body=body, created_at=now)]
    if email and consent and not sess.consent_given:
        sess.visitor_email, sess.consent_given = email.lower(), True
        await _ensure_lead(db, sess)
    if photo is not None:      # M54.S01.T003: to the chat's ticket or a ticket proposal, whoever is answering the chat
        from app.services import service_agent
        out[0].body = f"[photo] {body}".strip()
        reply = await service_agent.photo_received(db, sess, photo, body)
        out.append(CRMChatMessage(session_id=sess.id, sender="BOT", body=reply.text, created_at=now + timedelta(milliseconds=1)))
    elif sess.status == "BOT":   # M45.S01.T007 grounded service agent (help articles + own orders/tickets), else a person
        from app.services import service_agent
        reply = await service_agent.respond(db, sess, body, HANDOFF_WORDS)
        answer = reply.text
        if reply.handoff:
            sess.status = "WAITING"
            await _route_to_rep(db, sess, body)
            if not sess.consent_given:
                answer += " Leave your e-mail if you would like a reply by e-mail too."
        out.append(CRMChatMessage(session_id=sess.id, sender="BOT", body=answer, created_at=now + timedelta(milliseconds=1)))
    sess.last_message_at = now
    db.add_all(out)
    await db.flush()
    return out


async def _route_to_rep(db: AsyncSession, sess: CRMChatSession, body: str) -> None:
    """M54.S01.T003: a signed-in partner's chat handed to a person goes to the sales rep of the customer's route (if that rep
    has an active ERP login), who is told in the ERP (and so in POVU CONNECT); otherwise it waits in the CRM inbox for anyone."""
    from app.models.field_sales import SalesRep, SalesRoute
    from app.models.notifications import Notification, NotificationChannel, NotificationStatus, NotificationType
    from app.models.sales import Customer
    from app.models.user import User
    from app.services.notification_policy_service import should_notify
    if sess.assignee_id or not sess.portal_account_id:
        return
    from app.services.service_agent import _portal_customer
    cid = await _portal_customer(db, sess)
    cust = await db.get(Customer, cid) if cid else None
    rep = (await db.execute(select(User.id).join(SalesRep, SalesRep.user_id == User.id).join(SalesRoute, SalesRoute.assigned_rep_id == SalesRep.id)
                            .where(SalesRoute.id == cust.route_id, User.is_active.is_(True)))).scalar_one_or_none() if cust and cust.route_id else None
    if rep is None:
        return
    sess.assignee_id = rep
    if await should_notify(db, str(rep), NotificationType.TASK_ASSIGNED, NotificationChannel.IN_APP):
        db.add(Notification(user_id=str(rep), title=f"Chat from {cust.name} needs you",
                            message=f"{cust.name} asked for a person in the POVU Assistant chat: \"{body[:200]}\". Reply from the CRM inbox.",
                            notification_type=NotificationType.TASK_ASSIGNED, reference_type="crm_chat", reference_id=str(sess.id),
                            module="crm", status=NotificationStatus.SENT, sent_at=_now().replace(tzinfo=None)))


async def agent_says(db: AsyncSession, sess: CRMChatSession, body: str, agent_id) -> CRMChatMessage:
    if sess.status == "CLOSED":
        raise ChatRefused(409, "This chat is closed.")
    now = _now()
    msg = CRMChatMessage(session_id=sess.id, sender="AGENT", body=body, agent_id=agent_id, created_at=now)
    sess.status, sess.last_message_at = "WAITING", now
    sess.assignee_id = sess.assignee_id or agent_id
    db.add(msg)
    await db.flush()
    return msg


async def messages(db: AsyncSession, sess: CRMChatSession, after: Optional[datetime] = None) -> list[dict]:
    q = select(CRMChatMessage).where(CRMChatMessage.session_id == sess.id)
    if after:  # only what is new since the caller's last message
        rows = (await db.execute(q.where(CRMChatMessage.created_at > after)
                                 .order_by(CRMChatMessage.created_at).limit(200))).scalars().all()
    else:      # the newest 200, oldest first
        rows = list(reversed((await db.execute(q.order_by(CRMChatMessage.created_at.desc()).limit(200))).scalars().all()))
    return [{"id": str(m.id), "from": m.sender.lower(), "body": m.body, "at": m.created_at.isoformat()} for m in rows]


async def _ensure_lead(db: AsyncSession, sess: CRMChatSession) -> None:
    """Consent given with an e-mail: link to the open lead of that address in no company, or create one."""
    from app.models.crm import CRMRecord, CRMRecordType, CRMSourceType, CRMStatus
    from app.services.crm_outbound_service import request_confirmation
    from app.services.crm_pipeline_service import _next_lead_code

    if sess.crm_record_id or not sess.visitor_email:
        return
    await request_confirmation(db, sess.visitor_email, "website chat",   # M48.S01.T022 double opt-in (PENDING)
                               "I agree that POVU may contact me about my question and its products.")
    existing = (await db.execute(select(CRMRecord).where(
        CRMRecord.record_type == CRMRecordType.LEAD, CRMRecord.status == CRMStatus.OPEN,
        func.lower(CRMRecord.contact_email) == sess.visitor_email)   # M52.S01.T017: row level security keeps this to the session's company
        .order_by(CRMRecord.created_at).limit(1))).scalar_one_or_none()
    if existing is None:
        existing = CRMRecord(record_type=CRMRecordType.LEAD, lead_code=await _next_lead_code(db),
                             company_name=sess.visitor_name or sess.visitor_email, contact_person_name=sess.visitor_name,
                             contact_email=sess.visitor_email, source_type=CRMSourceType.WEBSITE, source_detail="live chat",
                             created_by="website-chat", activities=[], interest_lines=[])
        db.add(existing)
        await db.flush()
        from app.services import crm_intelligence_service as intel, crm_routing_service
        await crm_routing_service.route(db, existing)   # M47.S01.T002: routed and scored like form leads
        await intel.rescore(db, existing, await intel.active_rules(db), "website-chat", has_history=False)
    sess.crm_record_id = existing.id


async def purge_old(db: AsyncSession, days: int = RETENTION_DAYS) -> int:
    """Delete closed chats (and their messages) older than the retention period. Caller commits."""
    cutoff = _now() - timedelta(days=days)
    ended = func.coalesce(CRMChatSession.closed_at, CRMChatSession.last_message_at)
    res = await db.execute(delete(CRMChatSession).where(or_(
        ended < cutoff,  # any chat silent or closed for the retention period
        (CRMChatSession.status == "BOT") & (CRMChatSession.last_message_at < _now() - timedelta(days=BOT_IDLE_DAYS)))))
    return res.rowcount or 0


async def run_purge(interval: float = 24 * 3600) -> None:
    """Lifespan task, once a day: expired chats, call recordings, website events and CRM events (retention)."""
    from app.core.tenant_context import each_company
    import asyncio
    import logging

    from app.db.session import AsyncSessionLocal

    from app.api.v1.endpoints.voip import purge_expired_recordings
    from app.services.conversation_intel_service import purge_orphaned as purge_insights
    from app.services.crm_lead_capture_service import purge_retention as purge_crm_events
    from app.services.web_analytics_service import purge_expired as purge_web_events

    while True:
        async for _company in each_company():   # M52.S01.T017: one pass per active company
            # each purge in its own transaction: one failing never blocks the other
            for name, job in (("chat", purge_old), ("call recording", purge_expired_recordings),
                              ("web analytics", purge_web_events), ("CRM event", purge_crm_events),
                              ("conversation insights", purge_insights)):
                try:
                    async with AsyncSessionLocal() as db:
                        await job(db)
                        await db.commit()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logging.getLogger(__name__).exception("%s retention purge failed", name)
        await asyncio.sleep(interval)
