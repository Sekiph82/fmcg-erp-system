"""M54.S01.T003: the POVU Assistant in POVU CONNECT, 24/7, for customers/distributors signed in by phone.

Not a second bot: each partner gets one private "POVU Assistant" chat with the ERP connector account, backed by a CRM chat session of
the existing website chat (crm_chat_service + service_agent): answers only from approved public knowledge with citations, own order /
ticket status (the session is the person's portal account), tickets only after the person confirms, safety reports escalated, money
requests refused, "person" hands the chat to the CRM inbox, where staff replies come back into the room. Same rate limits and audit
(service agent turns) as the website chat; no provider call unless SERVICE_AGENT_LLM_ENABLED (deterministic otherwise).

Worker `connect-assistant`: Matrix /sync as the connector, resumes from connect_sync_state (one row, locked FOR UPDATE SKIP LOCKED
while a pass runs, so several worker processes never answer twice). A fresh install starts at "now" (no replay of history).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

from sqlalchemy import select

from app.services import connect_directory as cd

log = logging.getLogger(__name__)
NAME = "assistant"
DISPLAY_NAME = "POVU"
HEALTHY_AGE_S = 120
WELCOME = {
    "en": "Hello {name}, I am the POVU assistant. Ask me about POVU products, the status of your orders (for example: status of {example}) "
          "or ask me to open a support ticket. Write \"person\" at any time to reach our team.",
    "sw": "Habari {name}, mimi ni msaidizi wa POVU. Niulize kuhusu bidhaa za POVU, hali ya oda zako (kwa mfano: hali ya {example}) "
          "au niombe nifungue tiketi ya msaada. Andika \"person\" wakati wowote kumfikia mtu wa timu yetu.",
    "tr": "Merhaba {name}, ben POVU asistanıyım. POVU ürünlerini, siparişlerinizin durumunu (örneğin: {example} durumu) sorabilir "
          "veya destek talebi açmamı isteyebilirsiniz. Ekibimize ulaşmak için istediğiniz zaman \"person\" yazın.",
}
FILTER = {"presence": {"not_types": ["*"]}, "account_data": {"not_types": ["*"]},
          "room": {"timeline": {"types": ["m.room.message"], "limit": 50}, "state": {"not_types": ["*"]},
                   "ephemeral": {"not_types": ["*"]}, "account_data": {"not_types": ["*"]}}}


async def _send(room_id: str, txn: str, body: str) -> None:
    await cd._client("PUT", f"/rooms/{quote(room_id, safe='')}/send/m.room.message/{quote(txn, safe='')}", {"msgtype": "m.notice", "body": body})


async def ensure_room(db, user) -> str:
    """The person's assistant chat (created, with a welcome in their language, if missing or left)."""
    from app.core.tenant_context import current_company_id
    from app.models.notifications import ConnectAssistantRoom
    from app.services import crm_chat_service as chat
    from app.api.v1.endpoints.portal_self import connect_localpart

    mx = f"@{connect_localpart(user.id)}:{(await cd._client('GET', '/account/whoami'))['user_id'].split(':', 1)[1]}"
    row = (await db.execute(select(ConnectAssistantRoom).where(ConnectAssistantRoom.portal_user_id == user.id))).scalar_one_or_none()
    if row is not None:
        r = await cd._admin("GET", f"/_matrix/client/v3/rooms/{quote(row.room_id, safe='')}/state/m.room.member/{quote(mx, safe='')}")
        if r.status_code == 200 and r.json().get("membership") in ("invite", "join"):
            return row.room_id
        await db.delete(row)   # the person left: a new chat
        await db.flush()
    room_id = (await cd._client("POST", "/createRoom", {"preset": "trusted_private_chat", "invite": [mx],   # not is_direct: the app shows the room name
                                                        "name": "POVU Assistant"}))["room_id"]
    sess, _ = await chat.start(db, ip=None, name=None, email=None, consent=False, page_url="povu-connect", honeypot=None, portal_user=user)
    db.add(ConnectAssistantRoom(room_id=room_id, portal_user_id=user.id, matrix_user_id=mx, company_id=current_company_id.get(),
                                crm_session_id=sess.id))
    await db.commit()
    lang = user.account.preferred_language if user.account.preferred_language in WELCOME else "en"
    await _send(room_id, f"povu-ai-welcome-{room_id}", WELCOME[lang].format(name=user.full_name.split()[0], example="WEB-261204-1A2B3C4D5E"))
    return room_id


async def handle(row, events: list[dict]) -> int:
    """Answer the person's new text messages in one assistant room; returns how many were handled."""
    n = 0
    for ev in events:
        content = ev.get("content") or {}
        body = content.get("body")
        if (ev.get("type") != "m.room.message" or ev.get("sender") != row.matrix_user_id or content.get("msgtype") not in ("m.text", "m.image")
                or not isinstance(body, str) or (content["msgtype"] == "m.text" and not body.strip())
                or (content.get("m.relates_to") or {}).get("rel_type") == "m.replace"):
            continue
        try:
            if content["msgtype"] == "m.image":   # the body is a caption only when a separate file name is given
                caption = body if content.get("filename") and body != content["filename"] else ""
                n += await _answer(row, ev, caption, photo=await _store_photo(content))
                continue
            n += await _answer(row, ev, body)
        except Exception:   # logged and skipped: the sync position still moves on, so one bad message never stalls every
            log.exception("CONNECT assistant: message %s not answered", ev.get("event_id"))   # chat or repeats its side effects
    return n


PHOTO_EXT = {"image/jpeg": ".jpg", "image/png": ".png"}


async def _store_photo(content: dict) -> dict:
    """The person's picture from the homeserver into the ERP document storage (type/content checks, malware scan);
    {} when it cannot be taken (other type, too big, unreadable, infected)."""
    from io import BytesIO
    from fastapi import HTTPException, UploadFile
    from starlette.datastructures import Headers
    from app.services.document_storage_service import get_document_storage, scan_document
    from app.services.ticket_attachment_service import MAX_BYTES
    mime = ((content.get("info") or {}).get("mimetype") or "").lower()
    url = content.get("url") or ""
    if mime not in PHOTO_EXT or not url.startswith("mxc://"):
        return {}
    r = await cd._admin("GET", "/_matrix/client/v1/media/download/" + "/".join(quote(p, safe="") for p in url[6:].split("/", 1)))
    if r.status_code != 200 or not 0 < len(r.content) <= MAX_BYTES:
        return {}
    storage = get_document_storage()
    try:
        f = await storage.store_upload(UploadFile(BytesIO(r.content), filename=f"connect-photo{PHOTO_EXT[mime]}",
                                                  headers=Headers({"content-type": mime})), max_bytes=MAX_BYTES)
    except HTTPException:
        return {}
    scan = await scan_document(storage.path_for(f.storage_key))
    if scan.status == "INFECTED":
        storage.delete(f.storage_key)
        return {}
    return {"storage_key": f.storage_key, "file_name": f.file_name, "file_size_bytes": f.file_size_bytes, "mime_type": f.mime_type,
            "sha256": f.sha256, "scan_status": scan.status}


async def _answer(row, ev: dict, body: str, photo: Optional[dict] = None) -> int:
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.crm import CRMChatSession
    from app.models.notifications import ConnectAssistantRoom
    from app.models.portal import PortalUser
    from app.services import crm_chat_service as chat
    with company_context(row.company_id):
        async with AsyncSessionLocal() as db:
            sess = await db.get(CRMChatSession, row.crm_session_id, with_for_update=True) if row.crm_session_id else None
            if sess is None or sess.status == "CLOSED":   # closed by staff (or purged): a new conversation
                user = await db.get(PortalUser, row.portal_user_id)
                if user is None or not user.is_active:
                    return 0
                sess, _ = await chat.start(db, ip=None, name=None, email=None, consent=False, page_url="povu-connect", honeypot=None,
                                           portal_user=user)
                live = await db.get(ConnectAssistantRoom, row.room_id)
                live.crm_session_id = row.crm_session_id = sess.id
            try:
                out = await chat.visitor_says(db, sess, body.strip()[:2000], photo=photo)
                replies = [m.body for m in out if m.sender == "BOT"]
            except chat.ChatRefused as e:
                replies = [str(e)]
                if photo:
                    from app.services.service_agent import _drop_photos
                    _drop_photos([photo])
            await db.commit()
    for i, text in enumerate(replies):   # the Matrix transaction id = the person's event: a replayed event is not answered twice
        await _send(row.room_id, f"povu-ai-{ev.get('event_id')}-{i}", text)
    return 1


async def forward_agent_reply(db, sess, msg, agent_name: str) -> None:
    """A staff reply in the CRM inbox to a CONNECT assistant chat goes into the person's room."""
    from app.models.notifications import ConnectAssistantRoom
    if not cd.configured():
        return
    row = (await db.execute(select(ConnectAssistantRoom).where(ConnectAssistantRoom.crm_session_id == sess.id))).scalar_one_or_none()
    if row is not None:
        try:
            await _send(row.room_id, f"povu-agent-{msg.id}", f"{agent_name} (POVU): {msg.body}")
        except Exception:
            log.warning("CONNECT assistant: staff reply not delivered to the room", exc_info=True)


async def _sync(since: Optional[str], timeout_ms: int) -> dict:
    from app.core.config import settings
    from app.core.provider_http import provider_client
    base = settings.CONNECT_ADMIN_URL.rstrip("/")
    params = {"timeout": str(timeout_ms), "filter": json.dumps(FILTER, separators=(",", ":"))}
    if since:
        params["since"] = since
    async with provider_client(timeout=timeout_ms / 1000 + 20, allow_endpoint=base, allow_plain_http=True) as c:
        r = await c.get(base + "/_matrix/client/v3/sync", params=params, headers={"Authorization": f"Bearer {settings.CONNECT_ADMIN_TOKEN}"})
    r.raise_for_status()
    return r.json()


async def sync_once(timeout_ms: int = 30000) -> Optional[int]:
    """One /sync pass while holding the state row; None when another worker holds it."""
    from sqlalchemy.dialects.postgresql import insert
    from app.db.session import AsyncSessionLocal
    from app.models.notifications import ConnectAssistantRoom, ConnectSyncState
    async with AsyncSessionLocal() as db:
        await db.execute(insert(ConnectSyncState).values(name=NAME, next_batch="").on_conflict_do_nothing())
        await db.commit()
        state = (await db.execute(select(ConnectSyncState).where(ConnectSyncState.name == NAME).with_for_update(skip_locked=True))).scalar_one_or_none()
        if state is None:
            return None
        if not state.next_batch:   # first run: start now, never answer old history
            r = await _sync(None, 0)
            handled = 0
        else:
            r = await _sync(state.next_batch, timeout_ms)
            joined = (r.get("rooms") or {}).get("join") or {}
            rows = {x.room_id: x for x in (await db.execute(select(ConnectAssistantRoom).where(
                ConnectAssistantRoom.room_id.in_(list(joined))))).scalars()} if joined else {}
            handled = 0
            for rid, room in joined.items():
                if rid in rows:
                    handled += await handle(rows[rid], (room.get("timeline") or {}).get("events") or [])
            from app.models.ecosystem_identity import ConnectRoom
            business = [rid for rid in joined if rid not in rows]
            business = set((await db.execute(select(ConnectRoom.room_id).where(ConnectRoom.room_id.in_(business)))).scalars()) if business else set()
            if business:   # staff commands in ERP business rooms (connect_room_ai)
                from app.services import connect_room_ai
                me = (await cd._client("GET", "/account/whoami"))["user_id"]
                for rid in business:
                    handled += await connect_room_ai.handle(rid, (joined[rid].get("timeline") or {}).get("events") or [], me)
        state.next_batch, state.updated_at = r["next_batch"], datetime.now(timezone.utc)
        await db.commit()
        return handled


async def health() -> dict:
    """For /health: "off" (CONNECT not configured), "not_started", "ok" (a /sync pass finished in the last 2 minutes; a pass
    long-polls 30 s) or "stale" (worker down or stuck: partners' messages wait, nothing is lost, the position resumes)."""
    from app.db.session import AsyncSessionLocal
    from app.models.notifications import ConnectSyncState
    if not cd.configured():
        return {"status": "off"}
    async with AsyncSessionLocal() as db:
        row = await db.get(ConnectSyncState, NAME)
    if row is None or not row.next_batch:
        return {"status": "not_started"}
    age = int((datetime.now(timezone.utc) - row.updated_at).total_seconds())
    return {"status": "ok" if age <= HEALTHY_AGE_S else "stale", "last_pass_age_s": age}


async def set_display_name() -> None:
    """Partners see the ERP connector as "POVU", not its account name (shown on every notice and assistant answer)."""
    me = (await cd._client("GET", "/account/whoami"))["user_id"]
    await cd._client("PUT", f"/profile/{quote(me, safe='')}/displayname", {"displayname": DISPLAY_NAME})


async def run_connect_assistant() -> None:
    named = False
    while True:
        if not cd.configured():
            await asyncio.sleep(60)
            continue
        try:
            if not named:
                await set_display_name()
                named = True
            if await sync_once() is None:
                await asyncio.sleep(30)   # another worker process is the active one
        except asyncio.CancelledError:
            raise
        except Exception:   # homeserver or database blip: back off, the saved position replays nothing twice
            log.warning("CONNECT assistant sync failed", exc_info=True)
            await asyncio.sleep(10)
