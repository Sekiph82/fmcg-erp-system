"""M36.S01.T003 unified conversations inbox.

One index row per customer conversation over the channels that already store messages:
e-mail threads (personal mailboxes), WhatsApp numbers (the company's shared number) and helpdesk
tickets. Messages stay in their source tables; `sync()` upserts the index from them (idempotent:
one row per (channel, source_ref), so replayed or duplicate events never add rows).

Who sees a conversation (besides superusers and the assignee):
  EMAIL    - the mailbox owner (mailboxes are personal, as on the customer timeline)
  WHATSAPP - broad CRM viewers (crm.view / crm.view_all)
  TICKET   - quality viewers (the helpdesk screens are gated on quality.view)
and never a conversation of another company's customer unless the user has crm.view_all.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import String, and_, case, cast, delete, false, func, or_, select, text, true, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.models.crm import CRMConversation, CRMConversationRead
from app.models.email_integration import EmailAccount, EmailMessage, EmailThread
from app.models.helpdesk import HelpdeskTicket, TicketComment, TicketStatus
from app.models.sales import Customer
from app.models.whatsapp import WAMessageDirection, WhatsAppMessage

DEFAULT_REPLY_HOURS = 24  # reply due for an unanswered e-mail / WhatsApp message
CHANNELS = ("EMAIL", "WHATSAPP", "TICKET", "CHAT", "MESSENGER", "INSTAGRAM", "CUSTOM")
STATUSES = ("OPEN", "PENDING", "CLOSED")
SYNC_LOCK = 3600_1003  # pg advisory lock key for sync()
_CLOSED_TICKET = (TicketStatus.RESOLVED, TicketStatus.CLOSED)


def _sla(last_in: Optional[datetime], last_out: Optional[datetime], hours: int) -> Optional[datetime]:
    if last_in is None or (last_out is not None and last_out >= last_in):
        return None
    return last_in + timedelta(hours=hours)


async def _upsert(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Insert new conversations; refresh activity fields of existing ones. Inbox-owned state
    (assignee, status) is kept, except a closed e-mail/WhatsApp conversation reopens on a new
    customer message, and ticket status/assignee follow the ticket.
    Rows go in batches (one statement per batch, not per row: a per-row upsert made every inbox load
    take seconds once there were hundreds of conversations), and a row whose fields did not change is
    not rewritten."""
    with_co = [r for r in rows if r.get("company_id") is not None]
    # M52.S01.T017: no explicit NULL: such a row belongs to the active company (the column default)
    without_co = [{k: v for k, v in r.items() if k != "company_id"} for r in rows if r.get("company_id") is None]
    for group in (with_co, without_co):
        for i in range(0, len(group), 500):
            stmt = pg_insert(CRMConversation).values(group[i:i + 500])
            ex = stmt.excluded
            reopened = and_(CRMConversation.status == "CLOSED", ex.last_inbound_at.is_not(None),
                            or_(CRMConversation.closed_at.is_(None), ex.last_inbound_at > CRMConversation.closed_at))
            is_ticket = ex.channel == "TICKET"
            source_status = ex.channel.in_(("TICKET", "CHAT"))  # open/closed follow the ticket or the chat
            update = {
                "subject": ex.subject, "contact": ex.contact, "customer_id": ex.customer_id,
                "company_id": ex.company_id, "mailbox_owner_id": ex.mailbox_owner_id,
                "last_inbound_at": ex.last_inbound_at, "last_outbound_at": ex.last_outbound_at,
                "last_message_at": ex.last_message_at, "sla_due_at": ex.sla_due_at,
                "status": case((source_status, ex.status), (reopened, "OPEN"), else_=CRMConversation.status),
                "closed_at": case((source_status, ex.closed_at), (reopened, None), else_=CRMConversation.closed_at),
                "assignee_id": case((is_ticket, ex.assignee_id), else_=CRMConversation.assignee_id),
                "updated_at": func.now(),
            }
            changed = or_(*[getattr(CRMConversation, k).is_distinct_from(v) for k, v in update.items() if k != "updated_at"])
            await db.execute(stmt.on_conflict_do_update(constraint="uq_crm_conversation_source", set_=update, where=changed))


async def _customer_company(db: AsyncSession, ids: set) -> dict:
    ids.discard(None)
    if not ids:
        return {}
    return dict((await db.execute(select(Customer.id, Customer.company_id).where(Customer.id.in_(ids)))).all())


# Incremental sync (Kenya load target): each company keeps, per source, [row count, latest change time] of its tables at the
# last sync. A source whose marks did not move is not read at all; one whose tables only grew by rows changed since the last
# sync is read for the touched conversations only; anything else (rows deleted, or rows added with an older time stamp,
# e.g. a late Messenger webhook carrying the provider's time) rebuilds that source in full, as does every load after
# FULL_EVERY. OVERLAP re-reads the last minutes so a transaction that committed after the previous sync is not missed.
FULL_EVERY = timedelta(minutes=10)
OVERLAP = timedelta(minutes=2)


def _sources():
    from app.models.crm import CRMChannelMessage, CRMChatMessage, CRMChatSession
    return {   # source -> tables (model, change-time column) whose marks decide skip / touched-only / full
        "EMAIL": [(EmailThread, EmailThread.updated_at), (EmailMessage, EmailMessage.updated_at)],
        "WHATSAPP": [(WhatsAppMessage, WhatsAppMessage.updated_at)],
        "TICKET": [(HelpdeskTicket, HelpdeskTicket.updated_at), (TicketComment, TicketComment.updated_at)],
        "CHAT": None,   # chat sessions have no change time (status / assignee): handed-over chats are always read
        "CHANNEL": [(CRMChannelMessage, CRMChannelMessage.created_at)],
    }, CRMChatSession, CRMChatMessage, CRMChannelMessage


async def _marks(db: AsyncSession, tables, after: Optional[datetime]) -> list[list]:
    """Per table: [row count, latest change time, rows changed after the previous sync (exactly, without OVERLAP: a row
    that committed late is then counted as unexplained growth and only forces a full read)]."""
    out = []
    for model, ts in tables:
        recent = func.count().filter(ts > after) if after is not None else func.count().filter(false())
        n, latest, k = (await db.execute(select(func.count(), func.max(ts), recent).select_from(model))).one()
        out.append([n, latest.isoformat() if latest else None, k])
    return out


def _mode(prev: Optional[list], cur: list) -> str:
    if prev is None:
        return "full"
    if [c[:2] for c in cur] == [p[:2] for p in prev]:
        return "skip"
    for (pn, _pl), (n, _l, recent) in zip(prev, cur):
        if n < pn or n - pn > recent:   # deleted rows, or new rows stamped before the last sync
            return "full"
    return "touched"


async def _email_rows(db: AsyncSession, since: Optional[datetime]) -> list[dict[str, Any]]:
    """E-mail: one conversation per thread."""
    last_in = func.max(case((EmailMessage.is_inbound.is_(True), EmailMessage.received_at)))
    last_out = func.max(case((EmailMessage.is_inbound.is_(False), EmailMessage.received_at)))
    q = (select(EmailThread, EmailAccount.created_by_id, last_in, last_out)
         .join(EmailAccount, EmailAccount.id == EmailThread.account_id)
         .outerjoin(EmailMessage, EmailMessage.thread_id == EmailThread.id)
         .group_by(EmailThread.id, EmailAccount.created_by_id))
    if since is not None:
        q = q.where(or_(EmailThread.updated_at > since,
                        EmailThread.id.in_(select(EmailMessage.thread_id).where(EmailMessage.updated_at > since))))
    rows = []
    for t, owner, li, lo in (await db.execute(q)).all():
        cust = t.linked_object_id if t.linked_module == "customer" else None
        rows.append(dict(channel="EMAIL", source_ref=str(t.id), subject=t.subject[:500],
                         contact=", ".join((t.participants or [])[:3])[:255] or None, customer_id=cust,
                         mailbox_owner_id=owner, last_inbound_at=li, last_outbound_at=lo,
                         last_message_at=t.last_message_at or li or lo, sla_due_at=_sla(li, lo, DEFAULT_REPLY_HOURS),
                         status="OPEN", assignee_id=None, closed_at=None))
    return rows


async def _whatsapp_rows(db: AsyncSession, since: Optional[datetime]) -> list[dict[str, Any]]:
    """WhatsApp: one conversation per (business number, customer phone)."""
    inbound = WhatsAppMessage.direction == WAMessageDirection.INBOUND
    q = (select(WhatsAppMessage.config_id, WhatsAppMessage.phone,
                func.max(WhatsAppMessage.contact_name),
                func.max(case((inbound, WhatsAppMessage.created_at))),
                func.max(case((~inbound, WhatsAppMessage.created_at))),
                func.max(case((WhatsAppMessage.linked_module == "customer", cast(WhatsAppMessage.linked_object_id, String)))))
         .group_by(WhatsAppMessage.config_id, WhatsAppMessage.phone))
    if since is not None:
        q = q.where(tuple_(WhatsAppMessage.config_id, WhatsAppMessage.phone).in_(
            select(WhatsAppMessage.config_id, WhatsAppMessage.phone).where(WhatsAppMessage.updated_at > since)))
    rows = []
    for cfg, phone, name, li, lo, cust in (await db.execute(q)).all():
        rows.append(dict(channel="WHATSAPP", source_ref=f"{cfg}:{phone}", subject=f"WhatsApp {name or phone}"[:500],
                         contact=(f"{name} {phone}" if name else phone)[:255], customer_id=UUID(cust) if cust else None,
                         mailbox_owner_id=None, last_inbound_at=li, last_outbound_at=lo,
                         last_message_at=max(x for x in (li, lo) if x), sla_due_at=_sla(li, lo, DEFAULT_REPLY_HOURS),
                         status="OPEN", assignee_id=None, closed_at=None))
    return rows


async def _ticket_rows(db: AsyncSession, since: Optional[datetime]) -> list[dict[str, Any]]:
    """Helpdesk tickets: status and assignee follow the ticket.
    Last customer-visible reply per ticket (internal notes and edits such as assignment are not messages).
    Customer replies (portal: no staff author) are inbound; staff replies are outbound (M36.S04.T004)."""
    tickets = select(HelpdeskTicket)
    if since is not None:
        tickets = tickets.where(or_(HelpdeskTicket.updated_at > since,
                                    HelpdeskTicket.id.in_(select(TicketComment.ticket_id).where(TicketComment.updated_at > since))))
    tickets = (await db.execute(tickets)).scalars().all()
    if not tickets:
        return []
    customer_said = TicketComment.created_by_id.is_(None)
    rq = (select(TicketComment.ticket_id,
                 func.max(case((customer_said, TicketComment.created_at))),
                 func.max(case((~customer_said, TicketComment.created_at))))
          .where(TicketComment.is_internal.is_(False)).group_by(TicketComment.ticket_id))
    if since is not None:
        rq = rq.where(TicketComment.ticket_id.in_([t.id for t in tickets]))
    replies = {tid: (cin, cout) for tid, cin, cout in (await db.execute(rq)).all()}
    rows = []
    for t in tickets:
        closed = t.status in _CLOSED_TICKET
        cin, cout = replies.get(t.id, (None, None))
        li = max(x for x in (t.created_at, cin) if x)
        lo = max((x for x in (t.first_response_at, cout) if x), default=None)
        rows.append(dict(channel="TICKET", source_ref=str(t.id), subject=f"{t.ticket_no}: {t.subject}"[:500],
                         contact=None, customer_id=t.customer_id, mailbox_owner_id=None,
                         last_inbound_at=li, last_outbound_at=lo,
                         last_message_at=max(x for x in (li, lo) if x),
                         sla_due_at=None if closed else _sla(li, lo, t.sla_hours or DEFAULT_REPLY_HOURS),
                         status="CLOSED" if closed else "OPEN", assignee_id=t.assigned_to_id,
                         closed_at=(t.closed_at or t.resolved_at) if closed else None))
    return rows


async def _chat_rows(db: AsyncSession, CRMChatSession, CRMChatMessage) -> list[dict[str, Any]]:
    """Website chats handed to people (M36.S03.T005); chats still with the bot are not in the inbox."""
    sessions = (await db.execute(select(CRMChatSession).where(CRMChatSession.status != "BOT"))).scalars().all()
    if not sessions:
        return []
    visitor = CRMChatMessage.sender == "VISITOR"
    chat_times = {sid: (cin, cout) for sid, cin, cout in (await db.execute(
        select(CRMChatMessage.session_id, func.max(case((visitor, CRMChatMessage.created_at))),
               func.max(case((CRMChatMessage.sender == "AGENT", CRMChatMessage.created_at))))
        .where(CRMChatMessage.session_id.in_([c.id for c in sessions]))
        .group_by(CRMChatMessage.session_id))).all()}
    rows = []
    for c in sessions:
        cin, cout = chat_times.get(c.id, (None, None))
        closed = c.status == "CLOSED"
        rows.append(dict(channel="CHAT", source_ref=str(c.id), subject=f"Website chat{' (signed-in portal customer)' if c.portal_account_id else ''}: {c.visitor_name or c.visitor_email or 'visitor'}"[:500],
                         contact=(c.visitor_email or c.visitor_name), customer_id=None, mailbox_owner_id=None,
                         last_inbound_at=cin, last_outbound_at=cout, last_message_at=c.last_message_at,
                         sla_due_at=None if closed else _sla(cin, cout, 1),  # visitors wait: 1 hour reply target
                         status="CLOSED" if closed else "OPEN", assignee_id=c.assignee_id, closed_at=c.closed_at))
    return rows


async def _channel_rows(db: AsyncSession, CRMChannelMessage, since: Optional[datetime]) -> list[dict[str, Any]]:
    """Messenger / Instagram DMs and custom channels (M44.S01.T013): one conversation per (account, thread)."""
    cin_ = CRMChannelMessage.direction == "IN"
    key = (CRMChannelMessage.channel, CRMChannelMessage.account_id, CRMChannelMessage.thread_id)
    q = (select(*key, func.max(case((cin_, CRMChannelMessage.sender))),
                func.max(case((cin_, CRMChannelMessage.created_at))), func.max(case((~cin_, CRMChannelMessage.created_at))))
         .group_by(*key))
    if since is not None:
        q = q.where(tuple_(*key).in_(select(*key).where(CRMChannelMessage.created_at > since)))
    labels = {"MESSENGER": "Messenger", "INSTAGRAM": "Instagram DM", "CUSTOM": "Channel", "SMS": "SMS"}
    rows = []
    for ch, acct, tid, who, li, lo in (await db.execute(q)).all():
        rows.append(dict(channel=ch, source_ref=f"{acct}:{tid}", subject=f"{labels[ch]}: {who or tid}"[:500],
                         contact=(who or tid)[:255], customer_id=None, mailbox_owner_id=None,
                         last_inbound_at=li, last_outbound_at=lo, last_message_at=max(x for x in (li, lo) if x),
                         sla_due_at=_sla(li, lo, DEFAULT_REPLY_HOURS), status="OPEN", assignee_id=None, closed_at=None))
    return rows


async def sync(db: AsyncSession) -> int:
    """Bring the index up to date with the source tables (see FULL_EVERY above). Returns the number of conversations
    read from the sources (0 when nothing changed)."""
    from app.models.crm import CRMInboxSyncState
    await db.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK)))  # one sync at a time; concurrent loads wait
    now = (await db.execute(select(func.now()))).scalar_one()        # transaction time: the next sync starts here
    state = (await db.execute(select(CRMInboxSyncState).where(   # this company's row (also without row level security)
        text("company_id = app_default_company_id()")))).scalar_one_or_none()
    incremental = state is not None and now - state.full_at < FULL_EVERY
    since = state.synced_until - OVERLAP if incremental else None
    sources, CRMChatSession, CRMChatMessage, CRMChannelMessage = _sources()

    marks, modes = {}, {}
    for name, tables in sources.items():
        if tables is None:
            modes[name] = "full"
            continue
        marks[name] = await _marks(db, tables, state.synced_until if incremental else None)
        modes[name] = _mode((state.marks or {}).get(name) if incremental else None, marks[name])

    rows: list[dict[str, Any]] = []
    for name, build in (("EMAIL", _email_rows), ("WHATSAPP", _whatsapp_rows), ("TICKET", _ticket_rows)):
        if modes[name] != "skip":
            rows += await build(db, since if modes[name] == "touched" else None)
    rows += await _chat_rows(db, CRMChatSession, CRMChatMessage)
    if modes["CHANNEL"] != "skip":
        rows += await _channel_rows(db, CRMChannelMessage, since if modes["CHANNEL"] == "touched" else None)

    # Thread/message links have no foreign key: keep a customer only if it exists (a stale or bogus link
    # must neither break the upsert for everyone nor drop the company filter to "visible to all").
    companies = await _customer_company(db, {r["customer_id"] for r in rows})
    for r in rows:
        if r["customer_id"] not in companies:
            r["customer_id"] = None
        r["company_id"] = companies.get(r["customer_id"])
    rows.sort(key=lambda r: (r["channel"], r["source_ref"]))  # fixed lock order
    await _upsert(db, rows)
    # Remove index rows whose source is gone (deleted thread, ticket or WhatsApp history): only a source read in full knows.
    full_channels = {"EMAIL": ("EMAIL",), "WHATSAPP": ("WHATSAPP",), "TICKET": ("TICKET",), "CHAT": ("CHAT",),
                     "CHANNEL": ("MESSENGER", "INSTAGRAM", "CUSTOM")}
    for name, chans in full_channels.items():
        if modes[name] != "full":
            continue
        for ch in chans:
            refs = [r["source_ref"] for r in rows if r["channel"] == ch]
            await db.execute(delete(CRMConversation).where(CRMConversation.channel == ch,
                                                           CRMConversation.source_ref.not_in(refs) if refs else true()))
    marks = {k: [m[:2] for m in v] for k, v in marks.items()}
    if state is None:
        db.add(CRMInboxSyncState(marks=marks, synced_until=now, full_at=now))
    else:
        state.marks, state.synced_until = marks, now
        if not incremental:
            state.full_at = now
    await db.flush()
    return len(rows)


# ── visibility ────────────────────────────────────────────────────────────────

def _any(user: Any, *codes: str) -> bool:
    return any(has_permission(user, c) for c in codes)


def visible_clause(user: Any):
    """SQL filter for the conversations this user may see."""
    if getattr(user, "is_superuser", False):
        return true()
    channel = or_(
        and_(CRMConversation.channel == "EMAIL", CRMConversation.mailbox_owner_id == user.id),
        and_(CRMConversation.channel.in_(("WHATSAPP", "CHAT", "MESSENGER", "INSTAGRAM", "CUSTOM", "SMS")), true() if _any(user, "crm.view", "crm.view_all") else false()),
        and_(CRMConversation.channel == "TICKET", true() if _any(user, "quality.view", "quality.view_all") else false()),
    )
    clause = or_(CRMConversation.assignee_id == user.id, channel)
    company = getattr(user, "company_id", None)
    if company is not None and not _any(user, "crm.view_all"):
        clause = and_(clause, or_(CRMConversation.company_id.is_(None), CRMConversation.company_id == company))
    return clause


def _unread_expr(user_id: UUID):
    read_at = (select(CRMConversationRead.last_read_at)
               .where(CRMConversationRead.conversation_id == CRMConversation.id,
                      CRMConversationRead.user_id == user_id).scalar_subquery())
    return and_(CRMConversation.last_inbound_at.is_not(None),
                or_(read_at.is_(None), CRMConversation.last_inbound_at > read_at))


def _link(c: CRMConversation) -> str:
    if c.channel == "CHAT":
        return f"/dashboard/crm/chats/{c.source_ref}"
    if c.channel == "TICKET":
        return "/dashboard/helpdesk"
    if c.channel in ("MESSENGER", "INSTAGRAM", "CUSTOM", "SMS"):
        return f"/dashboard/crm/messages/{c.id}"
    if c.channel == "WHATSAPP":
        return "/dashboard/whatsapp"
    return "/dashboard/communication"


def to_dict(c: CRMConversation, unread: bool, now: datetime) -> dict:
    return {
        "id": str(c.id), "channel": c.channel, "subject": c.subject, "contact": c.contact,
        "customer_id": str(c.customer_id) if c.customer_id else None,
        "assignee_id": str(c.assignee_id) if c.assignee_id else None, "status": c.status,
        "last_message_at": c.last_message_at, "sla_due_at": c.sla_due_at,
        "sla_overdue": bool(c.sla_due_at and c.status != "CLOSED" and c.sla_due_at < now),
        "unread": bool(unread), "link": _link(c),
    }


async def list_conversations(db: AsyncSession, user: Any, *, view: str = "all", channel: Optional[str] = None,
                             status: Optional[str] = None, limit: int = 100) -> dict:
    await sync(db)
    unread = _unread_expr(user.id).label("unread")
    # populate_existing: the upsert above is plain SQL, so rows already in this session must be refreshed
    q = select(CRMConversation, unread).where(visible_clause(user)).execution_options(populate_existing=True)
    if view == "mine":
        q = q.where(CRMConversation.assignee_id == user.id)
    elif view == "unassigned":
        q = q.where(CRMConversation.assignee_id.is_(None))
    elif view == "unread":
        q = q.where(_unread_expr(user.id))
    if channel:
        q = q.where(CRMConversation.channel == channel)
    q = q.where(CRMConversation.status == status) if status else q.where(CRMConversation.status != "CLOSED")
    q = q.order_by(CRMConversation.last_message_at.desc().nulls_last()).limit(limit)
    now = datetime.now(timezone.utc)
    items = [to_dict(c, u, now) for c, u in (await db.execute(q)).all()]
    counts = (await db.execute(select(func.count(), func.count().filter(_unread_expr(user.id)))
                               .select_from(CRMConversation)
                               .where(visible_clause(user), CRMConversation.status != "CLOSED"))).one()
    await db.commit()
    return {"items": items, "open": counts[0], "unread": counts[1]}


async def get_visible(db: AsyncSession, user: Any, conversation_id: UUID) -> Optional[CRMConversation]:
    return (await db.execute(select(CRMConversation).where(
        CRMConversation.id == conversation_id, visible_clause(user)).with_for_update())).scalar_one_or_none()


async def mark_read(db: AsyncSession, user: Any, conv: CRMConversation) -> None:
    now = datetime.now(timezone.utc)
    stmt = pg_insert(CRMConversationRead).values(conversation_id=conv.id, user_id=user.id, last_read_at=now)
    await db.execute(stmt.on_conflict_do_update(constraint="uq_crm_conversation_read", set_={"last_read_at": now}))


async def assign(db: AsyncSession, conv: CRMConversation, assignee_id: Optional[UUID]) -> None:
    conv.assignee_id = assignee_id
    if conv.channel == "TICKET":  # keep the helpdesk ticket in step
        ticket = await db.get(HelpdeskTicket, UUID(conv.source_ref))
        if ticket is not None:
            ticket.assigned_to_id = assignee_id


def set_status(conv: CRMConversation, status: str) -> None:
    if conv.channel in ("TICKET", "CHAT"):
        raise ValueError("Ticket status is managed in the helpdesk" if conv.channel == "TICKET" else "Close the chat on the chat page")
    conv.status = status
    conv.closed_at = datetime.now(timezone.utc) if status == "CLOSED" else None
