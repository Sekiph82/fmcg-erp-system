"""Web Push for the installed PWA (M37.S03.T001) — RFC 8291 (aes128gcm) payload encryption and RFC 8292 VAPID,
with the `cryptography` package only.

- The VAPID key pair is created once and kept encrypted in SystemConfig (``web_push.vapid``).
- Each signed-in device subscribes with its browser push endpoint; endpoints answering 404/410 are dropped.
- Every new in-app notification (nc_notifications) is also pushed to the recipient's devices, best effort.
- M54.S01.T001: one delivery row per device and message (status only on evidence: gateway accepted, device shown/clicked),
  generic lock-screen text unless the person turns preview on, quiet hours, retries (run_push_retry).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import struct
import time
import uuid
from datetime import datetime, timezone
from app.core.provider_http import provider_client
from typing import Iterable, Optional
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)
CONFIG_KEY = "web_push.vapid"
TTL_SECONDS = 24 * 3600
_vapid_cache: Optional[tuple[ec.EllipticCurvePrivateKey, str]] = None


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _raw_public(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _hkdf(salt: bytes, info: bytes, ikm: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: Optional[bytes] = None,
            server_key: Optional[ec.EllipticCurvePrivateKey] = None) -> bytes:
    """aes128gcm body for one subscription (RFC 8291, single record)."""
    ua_public = unb64u(p256dh)
    auth_secret = unb64u(auth)
    if len(ua_public) != 65 or len(auth_secret) < 16:
        raise ValueError("invalid subscription keys")
    as_private = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = _raw_public(as_private.public_key())
    shared = as_private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hkdf(auth_secret, b"WebPush: info\x00" + ua_public + as_public, shared, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, b"Content-Encoding: aes128gcm\x00", ikm, 16)
    nonce = _hkdf(salt, b"Content-Encoding: nonce\x00", ikm, 12)
    if len(payload) > 3800:
        raise ValueError("payload too large")
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">I", 4096) + bytes([len(as_public)]) + as_public + body


def vapid_header(endpoint: str, private_key: ec.EllipticCurvePrivateKey, subject: str, now: Optional[int] = None) -> str:
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(now or time.time()) + 12 * 3600, "sub": subject}
    signing_input = f"{b64u(json.dumps({'typ': 'JWT', 'alg': 'ES256'}, separators=(',', ':')).encode())}." \
                    f"{b64u(json.dumps(claims, separators=(',', ':')).encode())}"
    r, s = decode_dss_signature(private_key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    jwt = f"{signing_input}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    return f"vapid t={jwt}, k={b64u(_raw_public(private_key.public_key()))}"


async def vapid_keys(db: AsyncSession) -> tuple[ec.EllipticCurvePrivateKey, str]:
    """(private key, public key for the browser). Created once, stored encrypted."""
    global _vapid_cache
    if _vapid_cache is not None:
        return _vapid_cache
    from app.models.utilities import ConfigCategory, SystemConfig
    from app.services.provider_credentials import _cipher

    row = (await db.execute(select(SystemConfig).where(SystemConfig.key == CONFIG_KEY, SystemConfig.company_id.is_(None)))).scalar_one_or_none()
    if row is None:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        from sqlalchemy import text
        # platform row (company_id NULL): only the SECURITY DEFINER function may write it, the API role cannot
        await db.execute(text("SELECT app_platform_config_put(:k, :v, 'SYSTEM', 'Web Push VAPID key (encrypted)')"),
                         {"k": CONFIG_KEY, "v": _cipher().encrypt(pem).decode()})
        await db.commit()   # ON CONFLICT DO NOTHING: when another worker created it first, ITS key is the one to load
        row = (await db.execute(select(SystemConfig).where(SystemConfig.key == CONFIG_KEY, SystemConfig.company_id.is_(None)))).scalar_one()
    if row is not None:
        key = serialization.load_pem_private_key(_cipher().decrypt(row.value.encode()), password=None)
    _vapid_cache = (key, b64u(_raw_public(key.public_key())))
    return _vapid_cache


def _subject() -> str:
    from app.core.config import settings
    url = (settings.PUBLIC_APP_URL or "").rstrip("/")
    return url if url.startswith("https://") else "mailto:noreply@povu.invalid"


GENERIC = {"title": "POVU ERP", "body": "You have a new notification. Open POVU to read it."}
# "generic": the service worker (frontend/public/sw.js) shows this text in the phone's language; the English above is the fallback
MAX_ATTEMPTS = 3


def in_quiet_hours(setting, now: Optional[datetime] = None) -> bool:
    """True while the person's quiet window (hours in their time zone, may cross midnight) is on."""
    if setting is None or setting.quiet_start is None or setting.quiet_end is None or setting.quiet_start == setting.quiet_end:
        return False
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(setting.time_zone or "UTC")
    except Exception:
        tz = ZoneInfo("UTC")
    h = (now or datetime.now(timezone.utc)).astimezone(tz).hour
    a, b = setting.quiet_start, setting.quiet_end
    return a <= h < b if a < b else (h >= a or h < b)


def _receipt_url(delivery_id) -> str:
    from app.core.config import settings
    return f"{(settings.PUBLIC_API_URL or '').rstrip('/')}/api/v1/public/push/receipt/{delivery_id}"


async def send_to_users(db: AsyncSession, user_ids: Iterable[str], message: dict, client=None) -> dict:
    """Queue and push `message` ({title, body, url, tag, critical}) to every subscription of the users. One delivery row per
    device and tag (a tag already pushed to a device is not pushed again). The lock screen shows only a generic text unless
    the person turned preview on. Returns counts of this pass."""
    from sqlalchemy.dialects.postgresql import insert
    from app.models.mobile import WebPushDelivery, WebPushSetting, WebPushSubscription

    ids = []
    for u in user_ids:
        try:
            ids.append(uuid.UUID(str(u)))
        except ValueError:
            pass
    counts = {"sent": 0, "failed": 0, "removed": 0, "held": 0}
    if not ids:
        return counts
    subs = (await db.execute(select(WebPushSubscription).where(WebPushSubscription.user_id.in_(ids)))).scalars().all()
    if not subs:
        return counts
    preview = {s.user_id for s in (await db.execute(select(WebPushSetting).where(
        WebPushSetting.user_id.in_(ids), WebPushSetting.show_preview.is_(True)))).scalars()}
    tag = str(message.get("tag") or uuid.uuid4())[:100]
    full = {"title": str(message.get("title") or GENERIC["title"])[:120], "body": str(message.get("body") or "")[:1000]}
    rows = [{"id": uuid.uuid4(), "subscription_id": s.id, "user_id": s.user_id, "tag": tag, "critical": bool(message.get("critical")),
             "payload": json.dumps({**(full if s.user_id in preview else {**GENERIC, "generic": True}), "url": message.get("url") or "/dashboard", "tag": tag},
                                   ensure_ascii=False)} for s in subs]
    new = (await db.execute(insert(WebPushDelivery).values(rows).on_conflict_do_nothing(constraint="uq_web_push_delivery")
                            .returning(WebPushDelivery.id))).scalars().all()
    if not new:
        await db.commit()
        return counts
    deliveries = (await db.execute(select(WebPushDelivery).where(WebPushDelivery.id.in_(new)))).scalars().all()
    return await _push(db, deliveries, client)


async def _push(db: AsyncSession, deliveries, client=None) -> dict:
    """Send the delivery rows (held ones stay held while quiet hours last) and record what the gateway answered."""
    from app.models.mobile import WebPushSetting, WebPushSubscription
    counts = {"sent": 0, "failed": 0, "removed": 0, "held": 0}
    subs = {s.id: s for s in (await db.execute(select(WebPushSubscription).where(
        WebPushSubscription.id.in_([d.subscription_id for d in deliveries if d.subscription_id])))).scalars()}
    prefs = {p.user_id: p for p in (await db.execute(select(WebPushSetting).where(
        WebPushSetting.user_id.in_({d.user_id for d in deliveries})))).scalars()}
    key, _ = await vapid_keys(db)
    now = datetime.now(timezone.utc)
    own = client is None
    client = client or provider_client(timeout=10)
    gone: list = []
    try:
        for d in deliveries:
            d.updated_at = now
            sub = subs.get(d.subscription_id)
            if sub is None or sub.id in gone:
                d.status = "gone"
                continue
            if not d.critical and in_quiet_hours(prefs.get(d.user_id), now):
                d.status = "held"
                counts["held"] += 1
                continue
            d.attempts += 1
            body = json.dumps({**json.loads(d.payload), "receipt": _receipt_url(d.id)}, ensure_ascii=False).encode()
            try:
                resp = await client.post(sub.endpoint, content=encrypt(body, sub.p256dh, sub.auth), headers={
                    "Authorization": vapid_header(sub.endpoint, key, _subject()), "TTL": str(TTL_SECONDS),
                    "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                    "Urgency": "high" if d.critical else "normal", "Topic": d.tag.replace("-", "")[:32]})
                if resp.status_code in (404, 410):
                    gone.append(sub.id)
                    d.status = "gone"
                    counts["removed"] += 1
                elif resp.status_code < 300:
                    d.status, d.error = "accepted", None
                    sub.last_sent_at = now
                    counts["sent"] += 1
                else:
                    d.status, d.error = "failed", f"push service answered {resp.status_code}"
                    counts["failed"] += 1
            except Exception as exc:
                d.status, d.error = "failed", type(exc).__name__[:200]
                counts["failed"] += 1
                log.warning("web push failed for subscription %s", sub.id, exc_info=True)
    finally:
        if own:
            await client.aclose()
    if gone:
        await db.flush()
        await db.execute(delete(WebPushSubscription).where(WebPushSubscription.id.in_(gone)))
    await db.commit()
    return counts


async def retry_pending(db: AsyncSession, client=None) -> dict:
    """Reconciler pass: held pushes whose quiet hours ended and failed pushes with attempts left (last 24 h). Rows are claimed
    with SKIP LOCKED so two workers never push the same row."""
    from datetime import timedelta
    from sqlalchemy import and_, or_
    from app.models.mobile import WebPushDelivery
    rows = (await db.execute(select(WebPushDelivery).where(
        WebPushDelivery.created_at > datetime.now(timezone.utc) - timedelta(hours=24),
        WebPushDelivery.subscription_id.is_not(None),
        or_(WebPushDelivery.status == "held", and_(WebPushDelivery.status == "failed", WebPushDelivery.attempts < MAX_ATTEMPTS)))
        .order_by(WebPushDelivery.created_at).limit(200).with_for_update(skip_locked=True))).scalars().all()
    if not rows:
        await db.commit()
        return {"sent": 0, "failed": 0, "removed": 0, "held": 0}
    return await _push(db, rows, client)


async def run_push_retry(interval: float = 60) -> None:
    """Background loop (app.worker): retry failed pushes, release held ones after quiet hours, retry failed CONNECT notices."""
    from app.db.session import AsyncSessionLocal
    while True:
        try:
            async with AsyncSessionLocal() as db:
                c = await retry_pending(db)
            if c["sent"] or c["failed"] or c["removed"]:
                log.info("web push retry pass: %s", c)
            from app.core.tenant_context import each_company
            from app.services import connect_notify
            async for cid in each_company():   # connect_notices and nc_notifications are company rows
                async with AsyncSessionLocal() as db:
                    n = await connect_notify.retry_pending(db)
                if n["sent"] or n["failed"]:
                    log.info("CONNECT notice retry pass for company %s: %s", cid, n)
                from app.services import connect_partner_events
                async with AsyncSessionLocal() as db:
                    e = await connect_partner_events.retry_pending(db)
                if e["sent"] or e["failed"]:
                    log.info("CONNECT partner event retry pass for company %s: %s", cid, e)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("web push retry pass failed", exc_info=True)
        await asyncio.sleep(interval)


async def record_receipt(db: AsyncSession, delivery_id, event: str) -> None:
    """Device receipt from the service worker: 'shown' (displayed) or 'clicked' (opened). Status never moves backwards."""
    from app.models.mobile import WebPushDelivery
    before = {"shown": ("queued", "accepted", "failed", "held"), "clicked": ("queued", "accepted", "failed", "held", "shown")}[event]
    await db.execute(update(WebPushDelivery).where(WebPushDelivery.id == delivery_id, WebPushDelivery.status.in_(before))
                     .values(status=event, updated_at=datetime.now(timezone.utc)))
    await db.commit()


# ── every new in-app notification is also pushed (best effort, after commit) ─────

_hook_installed = False


def install_notification_hook() -> None:
    global _hook_installed
    if _hook_installed:
        return
    _hook_installed = True
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.models.notifications import Notification

    @event.listens_for(Session, "after_flush")
    def _collect(session, _ctx):
        new = [n for n in session.new if isinstance(n, Notification) and n.scheduled_for is None]
        if new:   # tagged with the innermost transaction, so a rolled-back savepoint drops only its own
            t = session.get_nested_transaction() or session.get_transaction()
            session.info.setdefault("web_push", []).extend(
                (t, {"user_id": n.user_id, "title": n.title, "body": (n.message or "")[:240],
                     "url": "/dashboard/notification-center", "tag": str(n.notification_id),
                     "critical": getattr(n.priority, "value", n.priority) == "critical"}) for n in new)

    @event.listens_for(Session, "after_commit")
    def _send(session):
        if session.in_nested_transaction():   # a savepoint released: wait for the real commit
            return
        items = [x for _, x in session.info.pop("web_push", [])]
        if not items:
            return
        try:
            asyncio.get_running_loop().create_task(_deliver(items))
        except RuntimeError:
            pass  # no event loop (sync scripts): nothing to push

    @event.listens_for(Session, "after_soft_rollback")
    def _drop(session, previous_transaction):
        from app.services.connect_partner_events import _within
        session.info["web_push"] = [(t, x) for t, x in session.info.get("web_push", []) if not _within(t, previous_transaction)]


async def _deliver(items: list[dict]) -> None:
    from app.db.session import AsyncSessionLocal
    try:
        async with AsyncSessionLocal() as db:
            for item in items:
                await send_to_users(db, [item["user_id"]], item)
    except Exception:
        log.warning("web push delivery failed", exc_info=True)
    try:   # M54.S01.T001: the same notifications as POVU CONNECT notices (idle until CONNECT is configured)
        from app.services import connect_notify
        async with AsyncSessionLocal() as db:
            await connect_notify.deliver(db, [uuid.UUID(i["tag"]) for i in items])
    except Exception:
        log.warning("CONNECT notice delivery failed", exc_info=True)
