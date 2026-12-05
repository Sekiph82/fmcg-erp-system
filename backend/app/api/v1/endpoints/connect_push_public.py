"""M54.S01.T001 PUBLIC POVU CONNECT push (prefix /public/matrix-push, no ERP login).

  GET  /public-key                       the ERP VAPID public key (the app subscribes its browser with it)
  POST /register    Bearer <Matrix token> {endpoint, keys}  -> {"token"}   the token goes into the Synapse pusher data
  POST /unregister  Bearer <Matrix token> {endpoint}
  POST /_matrix/push/v1/notify          Matrix push gateway API at the ERP ROOT (Synapse requires exactly this path), `gateway` router

The gateway sends only to registered subscriptions whose pusher data carries the subscription's token (so a third party cannot make
the ERP push), and only a generic text (no sender, no message, no room name). Synapse sends no message content
(`push.include_content: false`); of what it does send the gateway reads only the room and the event type. A MatrixRTC call
notification (pushed because of the app's call push rule, M55.S01.T001) gets the generic call text and opens the room with the
incoming-call bar; in encrypted chats the type is hidden and the call pushes as a message. Unknown or gone subscriptions are returned as `rejected`, and Synapse then removes the pusher.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db

router = APIRouter()
gateway = APIRouter()   # mounted by app.main at the root, with the shared public rate limit
log = logging.getLogger(__name__)
APP_ID = "povu.connect.web"
TEXT = {"title": "POVU CONNECT", "body": "You have a new message. Open POVU CONNECT to read it."}
CALL_TEXT = {"title": "POVU CONNECT", "body": "Incoming call. Open POVU CONNECT to answer."}
CALL_TYPES = {"org.matrix.msc4075.rtc.notification", "m.rtc.notification"}


class Keys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Optional[Keys] = None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _matrix_user(authorization: Optional[str]) -> str:
    """The Matrix account of the caller's access token, asked from the homeserver itself."""
    from app.core.config import settings
    from app.core.provider_http import provider_client
    base = (settings.CONNECT_ADMIN_URL or "").rstrip("/")
    if not base or not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Sign in to POVU CONNECT first.")
    async with provider_client(timeout=10, allow_endpoint=base, allow_plain_http=True) as c:
        r = await c.get(base + "/_matrix/client/v3/account/whoami", headers={"Authorization": authorization})
    if r.status_code != 200:
        raise HTTPException(401, "Sign in to POVU CONNECT first.")
    return r.json()["user_id"]


@router.get("/public-key")
async def connect_push_public_key(db: AsyncSession = Depends(get_db)):
    from app.services.web_push_service import vapid_keys
    return {"public_key": (await vapid_keys(db))[1], "app_id": APP_ID}


@router.post("/register")
async def connect_push_register(body: SubscriptionIn, authorization: Optional[str] = Header(None), db: AsyncSession = Depends(get_db)):
    from sqlalchemy.dialects.postgresql import insert
    from app.models.mobile import ConnectPushSubscription
    from app.services.web_push_service import unb64u
    mx = await _matrix_user(authorization)
    if urlsplit(body.endpoint).scheme != "https" or body.keys is None:
        raise HTTPException(422, "Push endpoint must be an https URL.")
    try:
        if len(unb64u(body.keys.p256dh)) != 65 or len(unb64u(body.keys.auth)) < 16:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Invalid subscription keys.")
    token = secrets.token_urlsafe(32)
    vals = {"matrix_user_id": mx, "p256dh": body.keys.p256dh, "auth": body.keys.auth, "token_hash": _hash(token), "last_status": None}
    await db.execute(insert(ConnectPushSubscription).values(id=uuid.uuid4(), endpoint=body.endpoint, **vals)
                     .on_conflict_do_update(index_elements=["endpoint"], set_=vals))
    await db.commit()
    return {"token": token, "app_id": APP_ID}


@router.post("/unregister")
async def connect_push_unregister(body: SubscriptionIn, authorization: Optional[str] = Header(None), db: AsyncSession = Depends(get_db)):
    from app.models.mobile import ConnectPushSubscription
    mx = await _matrix_user(authorization)
    await db.execute(delete(ConnectPushSubscription).where(ConnectPushSubscription.endpoint == body.endpoint,
                                                           ConnectPushSubscription.matrix_user_id == mx))
    await db.commit()
    return {"subscribed": False}


@gateway.post("/_matrix/push/v1/notify")
async def connect_push_notify(payload: dict, db: AsyncSession = Depends(get_db)):
    from app.models.mobile import ConnectPushSubscription
    from app.services.web_push_service import TTL_SECONDS, _subject, encrypt, provider_client, vapid_header, vapid_keys
    n = payload.get("notification") if isinstance(payload, dict) else None
    if not isinstance(n, dict) or not isinstance(n.get("devices"), list):
        raise HTTPException(400, "Not a Matrix push notification.")
    rejected: list[str] = []
    key = None
    now = datetime.now(timezone.utc)
    room = n.get("room_id") if isinstance(n.get("room_id"), str) else None
    unread = (n.get("counts") or {}).get("unread") if isinstance(n.get("counts"), dict) else None
    def msg(call: bool) -> bytes:
        url = "/" + (f"?room={quote(room, safe='')}" + ("&ring=1" if call else "") if room else "")
        return json.dumps({**(CALL_TEXT if call else TEXT), "url": url, "tag": (room or "povu-connect") + (":call" if call else ""),
                           "unread": unread if isinstance(unread, int) else None}).encode()
    async with provider_client(timeout=10) as client:
        for dev in n["devices"][:20]:
            pushkey = dev.get("pushkey") if isinstance(dev, dict) else None
            token = (dev.get("data") or {}).get("povu_token") if isinstance(dev, dict) and isinstance(dev.get("data"), dict) else None
            if not isinstance(pushkey, str):
                continue
            sub = (await db.execute(select(ConnectPushSubscription).where(ConnectPushSubscription.endpoint == pushkey))).scalar_one_or_none()
            if (dev.get("app_id") != APP_ID or sub is None or not isinstance(token, str)
                    or not secrets.compare_digest(sub.token_hash, _hash(token))):
                rejected.append(pushkey)
                continue
            if n.get("event_id") is None:   # badge-only update (counts changed by reading elsewhere): nothing to show
                continue
            key = key or (await vapid_keys(db))[0]
            try:
                r = await client.post(sub.endpoint, content=encrypt(msg(n.get("type") in CALL_TYPES), sub.p256dh, sub.auth), headers={
                    "Authorization": vapid_header(sub.endpoint, key, _subject()), "TTL": str(TTL_SECONDS),
                    "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "Urgency": "high"})
                status = r.status_code
            except Exception as exc:   # the push service is down: Synapse retries this notification itself
                log.warning("CONNECT push to %s failed: %s", sub.id, type(exc).__name__)
                sub.last_status = f"failed {type(exc).__name__}"[:40]
                continue
            if status in (404, 410):
                await db.delete(sub)
                rejected.append(pushkey)
            else:
                sub.last_status = "accepted" if status < 300 else f"failed {status}"
                if status < 300:
                    sub.last_sent_at = now
    await db.commit()
    return {"rejected": rejected}
