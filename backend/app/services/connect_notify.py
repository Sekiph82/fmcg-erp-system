"""M54.S01.T001: ERP notifications also reach the person in POVU CONNECT (Matrix), as a notice from the ERP connector in a private
"POVU ERP alerts" chat with that person. The CONNECT app's own push then wakes their phone.

- Recipient: the ERP user's identity-provider subject -> their CONNECT account (connect_directory.matrix_id); no account = `no_account`.
- One chat per person: the connector keeps it in its own `m.direct` account data and reuses it while the person is invited or joined.
- One notice per ERP notification: `connect_notices` is keyed by the notification id and the Matrix send uses that id as the
  transaction id, so a retry never posts twice. Status only on evidence: `sent` = the homeserver stored the event (event id kept);
  `failed` rows are retried (3 attempts within 24 h); read state stays the ERP notification's read flag.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select

from app.services import connect_directory as cd

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
ROOM_NAME = "POVU ERP alerts"


def _q(v: str) -> str:
    return quote(v, safe="")


async def _whoami() -> str:
    return (await cd._client("GET", "/account/whoami"))["user_id"]


async def dm_room(me: str, mx: str) -> str:
    """The connector's private alerts chat with `mx`, created (and remembered in m.direct) when missing or left."""
    r = await cd._admin("GET", f"/_matrix/client/v3/user/{_q(me)}/account_data/m.direct")
    direct = r.json() if r.status_code == 200 else {}
    if r.status_code not in (200, 404):
        r.raise_for_status()
    for rid in direct.get(mx, []):
        m = await cd._admin("GET", f"/_matrix/client/v3/rooms/{_q(rid)}/state/m.room.member/{_q(mx)}")
        if m.status_code == 200 and m.json().get("membership") in ("invite", "join"):
            return rid
    rid = (await cd._client("POST", "/createRoom", {"preset": "trusted_private_chat", "is_direct": True, "invite": [mx],
                                                     "name": ROOM_NAME, "topic": "Notifications from the POVU ERP. Open the ERP to act."}))["room_id"]
    direct[mx] = [rid] + [x for x in direct.get(mx, []) if x != rid]
    await cd._client("PUT", f"/user/{_q(me)}/account_data/m.direct", direct)
    return rid


def _text(n) -> str:
    from app.core.config import settings
    link = f"{(settings.PUBLIC_APP_URL or '').rstrip('/')}/dashboard/notification-center"
    return f"{n.title}\n{(n.message or '')[:1500]}\n{link}"


async def deliver(db, notification_ids) -> dict:
    """Queue and send the notices of these ERP notifications (already committed). Returns counts of this pass."""
    from sqlalchemy.dialects.postgresql import insert
    from app.models.notifications import ConnectNotice
    ids = list(notification_ids)
    if not ids or not cd.configured():
        return {"sent": 0, "failed": 0, "no_account": 0}
    await db.execute(insert(ConnectNotice).values([{"notification_id": i} for i in ids]).on_conflict_do_nothing())
    rows = (await db.execute(select(ConnectNotice).where(ConnectNotice.notification_id.in_(ids), ConnectNotice.status == "queued")
                             .with_for_update(skip_locked=True))).scalars().all()
    return await _send(db, rows)


async def _send(db, rows) -> dict:
    from app.models.ecosystem_identity import IdentityLink
    from app.models.notifications import Notification
    counts = {"sent": 0, "failed": 0, "no_account": 0}
    if not rows:
        await db.commit()
        return counts
    me, now, mxids = await _whoami(), datetime.now(timezone.utc), {}
    for row in rows:
        row.updated_at = now
        n = await db.get(Notification, row.notification_id)
        sub = None
        try:
            uid = uuid.UUID(n.user_id) if n is not None else None
        except ValueError:
            uid = None
        if uid is not None:
            sub = (await db.execute(select(IdentityLink.subject).where(IdentityLink.user_id == uid).limit(1))).scalar_one_or_none()
        try:
            if sub is not None and sub not in mxids:
                mxids[sub] = await cd.matrix_id(sub)
            mx = mxids.get(sub)
            if mx is None:
                row.status = "no_account"
                counts["no_account"] += 1
                continue
            row.attempts += 1
            rid = await dm_room(me, mx)
            ev = await cd._client("PUT", f"/rooms/{_q(rid)}/send/m.room.message/povu-erp-{row.notification_id}",
                                  {"msgtype": "m.notice", "body": _text(n)})
            row.status, row.room_id, row.event_id, row.error = "sent", rid, ev.get("event_id"), None
            counts["sent"] += 1
        except Exception as exc:
            row.status, row.error = "failed", f"{type(exc).__name__}"[:200]
            counts["failed"] += 1
            log.warning("CONNECT notice for notification %s failed", row.notification_id, exc_info=True)
    await db.commit()
    return counts


async def retry_pending(db) -> dict:
    """Reconciler pass (run with the web push retry loop): failed notices with attempts left, newest 24 h, SKIP LOCKED."""
    from app.models.notifications import ConnectNotice
    if not cd.configured():
        return {"sent": 0, "failed": 0, "no_account": 0}
    rows = (await db.execute(select(ConnectNotice).where(
        ConnectNotice.status == "failed", ConnectNotice.attempts < MAX_ATTEMPTS,
        ConnectNotice.created_at > datetime.now(timezone.utc) - timedelta(hours=24))
        .order_by(ConnectNotice.created_at).limit(100).with_for_update(skip_locked=True))).scalars().all()
    return await _send(db, rows)
