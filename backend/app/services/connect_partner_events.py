"""M54.S01.T001: customer/distributor business events in POVU CONNECT.

Order confirmed / being prepared / dispatched / cancelled, shipment on the way / new expected date / delivered, invoice issued / overdue / paid and payment
received are posted by the ERP connector as one notice in the customer's CONNECT business room (connect_rooms scope
`portal_account`, people of that portal account + the responsible sales staff). One room message, not one per person or per
channel, so the app and the portal never show the same event twice.

Any code path that changes these rows is covered: an after-flush hook collects the changes, delivery runs after commit.
`connect_partner_events` (tenant table) is keyed by `<kind>:<row id>:<state>` and that key is the Matrix transaction id, so an
event is posted once. Status: queued -> sent (event id) | no_room (no active portal account room yet) | failed (retried).

M54.S02.T001 suppliers: purchase order sent (ORDERED) / received / cancelled and the supplier's answer to a PO (accepted, new ETA,
partly accepted, rejected; supplier portal or CONNECT) go to the supplier's business room (scope `supplier_account`: the supplier's
contacts + procurement staff) in the supplier account's language, linking the supplier portal.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import String, cast, func, literal, or_, select

from app.services import connect_directory as cd

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3

TEXT = {
    "en": {"so:CONFIRMED": "Order {ref} is confirmed.", "so:PICKING": "Order {ref} is being prepared.",
           "dord:PENDING": "New order {ref} from {who}. Open the Dealer tab to accept or reject it.", "dord:ACCEPTED": "{dealer} accepted your order {ref}.",
           "dord:REJECTED": "{dealer} could not take your order {ref}. {reason}", "dord:DELIVERED": "Your order {ref} from {dealer} is delivered.",
           "dord:CANCELLED": "{who} cancelled order {ref}.",
           "so:SHIPPED": "Order {ref} is dispatched.", "so:CANCELLED": "Order {ref} is cancelled.",
           "sh:DISPATCHED": "Delivery {ref} is on the way.", "sh:ETA": "Delivery {ref} is now expected on {date}.", "sh:DELIVERED": "Delivery {ref} is delivered.",
           "inv:ISSUED": "Invoice {ref} is issued, due {due}.", "inv:OVERDUE": "Invoice {ref} is overdue.",
           "inv:PAID": "Invoice {ref} is paid in full. Thank you.", "pay:RECEIVED": "Payment of {amount} received for invoice {ref}. Thank you.",
           "open": "Details: {url}", "promo": "Reply 'stop offers' in your POVU Assistant chat to stop offers.",
           "po:ORDERED": "Purchase order {ref} is sent to you, delivery expected {date}.", "po:RECEIVED": "Purchase order {ref} is received in full. Thank you.",
           "po:CANCELLED": "Purchase order {ref} is cancelled.", "spr:ACCEPTED": "{who} accepted purchase order {ref}.",
           "spr:ACCEPTED_REVISED_ETA": "{who} accepted purchase order {ref} with a new delivery date {eta}.",
           "spr:PARTIALLY_ACCEPTED": "{who} accepted part of purchase order {ref}.", "spr:REJECTED": "{who} rejected purchase order {ref}."},
    "sw": {"so:CONFIRMED": "Oda {ref} imethibitishwa.", "so:PICKING": "Oda {ref} inaandaliwa.",
           "dord:PENDING": "Oda mpya {ref} kutoka {who}. Fungua kichupo cha Muuzaji ukubali au ukatae.", "dord:ACCEPTED": "{dealer} amekubali oda yako {ref}.",
           "dord:REJECTED": "{dealer} hawezi kupokea oda yako {ref}. {reason}", "dord:DELIVERED": "Oda yako {ref} kutoka {dealer} imefikishwa.",
           "dord:CANCELLED": "{who} ameghairi oda {ref}.",
           "so:SHIPPED": "Oda {ref} imetumwa.", "so:CANCELLED": "Oda {ref} imeghairiwa.",
           "sh:DISPATCHED": "Mzigo {ref} uko njiani.", "sh:ETA": "Mzigo {ref} sasa unatarajiwa tarehe {date}.", "sh:DELIVERED": "Mzigo {ref} umefikishwa.",
           "inv:ISSUED": "Ankara {ref} imetolewa, inalipwa {due}.", "inv:OVERDUE": "Ankara {ref} imepitwa na muda.",
           "inv:PAID": "Ankara {ref} imelipwa yote. Asante.", "pay:RECEIVED": "Malipo ya {amount} yamepokelewa kwa ankara {ref}. Asante.",
           "open": "Maelezo: {url}", "promo": "Andika 'acha ofa' kwenye mazungumzo ya Msaidizi wa POVU kuacha ofa.",
           "po:ORDERED": "Oda ya ununuzi {ref} imetumwa kwako, inatarajiwa kufika {date}.", "po:RECEIVED": "Oda ya ununuzi {ref} imepokelewa yote. Asante.",
           "po:CANCELLED": "Oda ya ununuzi {ref} imeghairiwa.", "spr:ACCEPTED": "{who} amekubali oda ya ununuzi {ref}.",
           "spr:ACCEPTED_REVISED_ETA": "{who} amekubali oda ya ununuzi {ref} kwa tarehe mpya ya kufika {eta}.",
           "spr:PARTIALLY_ACCEPTED": "{who} amekubali sehemu ya oda ya ununuzi {ref}.", "spr:REJECTED": "{who} amekataa oda ya ununuzi {ref}."},
    "tr": {"so:CONFIRMED": "{ref} siparişi onaylandı.", "so:PICKING": "{ref} siparişi hazırlanıyor.",
           "dord:PENDING": "{who} kişisinden yeni sipariş {ref}. Kabul veya ret için Bayi sekmesini açın.", "dord:ACCEPTED": "{dealer}, {ref} siparişinizi kabul etti.",
           "dord:REJECTED": "{dealer}, {ref} siparişinizi alamadı. {reason}", "dord:DELIVERED": "{dealer} tarafından {ref} siparişiniz teslim edildi.",
           "dord:CANCELLED": "{who}, {ref} siparişini iptal etti.",
           "so:SHIPPED": "{ref} siparişi sevk edildi.", "so:CANCELLED": "{ref} siparişi iptal edildi.",
           "sh:DISPATCHED": "{ref} teslimatı yolda.", "sh:ETA": "{ref} teslimatının yeni tahmini tarihi {date}.", "sh:DELIVERED": "{ref} teslimatı teslim edildi.",
           "inv:ISSUED": "{ref} faturası kesildi, vade {due}.", "inv:OVERDUE": "{ref} faturasının vadesi geçti.",
           "inv:PAID": "{ref} faturası tamamen ödendi. Teşekkürler.", "pay:RECEIVED": "{ref} faturası için {amount} ödeme alındı. Teşekkürler.",
           "open": "Ayrıntılar: {url}", "promo": "Kampanyaları durdurmak için POVU Asistanı sohbetine 'kampanya istemiyorum' yazın.",
           "po:ORDERED": "{ref} satınalma siparişi size gönderildi, beklenen teslim {date}.", "po:RECEIVED": "{ref} satınalma siparişi tamamen teslim alındı. Teşekkürler.",
           "po:CANCELLED": "{ref} satınalma siparişi iptal edildi.", "spr:ACCEPTED": "{who}, {ref} satınalma siparişini kabul etti.",
           "spr:ACCEPTED_REVISED_ETA": "{who}, {ref} satınalma siparişini yeni teslim tarihi {eta} ile kabul etti.",
           "spr:PARTIALLY_ACCEPTED": "{who}, {ref} satınalma siparişini kısmen kabul etti.", "spr:REJECTED": "{who}, {ref} satınalma siparişini reddetti."},
}
QUIET = (20, 8)   # promotions wait between 20:00 and 08:00 Nairobi time (transactional events do not)


def queue_after_commit(session, keys: list[str]) -> None:
    """Send these event keys once the current transaction commits (same path as the flush hook)."""
    t = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault("connect_partner", []).extend((t, k) for k in keys)


def _quiet(now) -> bool:
    from zoneinfo import ZoneInfo
    h = now.astimezone(ZoneInfo("Africa/Nairobi")).hour
    return h >= QUIET[0] or h < QUIET[1]
TRACKED = {"SalesOrder": "so", "Shipment": "sh", "Invoice": "inv", "PurchaseOrder": "po", "SPPOResponse": "spr", "DealerOrder": "dord"}   # dord: M60.G10 dealer network
SUPPLIER_KINDS = ("po", "spr")


def _changes(session) -> list[str]:
    """Event keys for the rows of this flush whose status became a tracked state (and new payments)."""
    from sqlalchemy import inspect
    out = []
    for obj in list(session.new) + list(session.dirty):
        kind = TRACKED.get(type(obj).__name__)
        if kind:
            hist = inspect(obj).attrs.response_status.history if kind == "spr" else inspect(obj).attrs.status.history
            if hist.added and (obj in session.new or hist.has_changes()):
                state = getattr(hist.added[0], "value", hist.added[0])
                if f"{kind}:{state}" in TEXT["en"]:
                    out.append(f"{kind}:{obj.id}:{state}")
            if kind == "sh" and obj not in session.new:   # planned delivery date moved: tell the customer the new ETA
                eta = inspect(obj).attrs.scheduled_date.history
                if eta.has_changes() and eta.deleted and eta.added and eta.added[0]:
                    out.append(f"sh:{obj.id}:ETA{eta.added[0]:%Y%m%d}")
        elif type(obj).__name__ == "Payment" and obj in session.new:
            out.append(f"pay:{obj.id}:RECEIVED")
    return out


_hook_installed = False


def install_hook() -> None:
    global _hook_installed
    if _hook_installed:
        return
    _hook_installed = True
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    @event.listens_for(Session, "after_flush")
    def _collect(session, _ctx):
        keys = _changes(session)
        if keys:   # tagged with the innermost transaction, so a rolled-back savepoint drops only its own events
            t = session.get_nested_transaction() or session.get_transaction()
            session.info.setdefault("connect_partner", []).extend((t, k) for k in keys)

    @event.listens_for(Session, "after_commit")
    def _send(session):
        if session.in_nested_transaction():   # a savepoint released: wait for the real commit
            return
        keys = [k for _, k in session.info.pop("connect_partner", [])]
        if keys and cd.configured():
            try:
                asyncio.get_running_loop().create_task(_deliver_after_commit(keys))
            except RuntimeError:
                pass   # no event loop (sync scripts): the retry pass cannot see unqueued events; acceptable for scripts

    @event.listens_for(Session, "after_soft_rollback")
    def _drop(session, previous_transaction):
        session.info["connect_partner"] = [(t, k) for t, k in session.info.get("connect_partner", [])
                                           if not _within(t, previous_transaction)]


def _within(t, ancestor) -> bool:
    while t is not None:
        if t is ancestor:
            return True
        t = t.parent
    return False


async def _deliver_after_commit(keys: list[str]) -> None:
    from app.db.session import AsyncSessionLocal
    try:
        async with AsyncSessionLocal() as db:
            await deliver(db, keys)
    except Exception:
        log.warning("CONNECT partner event delivery failed", exc_info=True)


async def _describe(db, key: str):
    """(customer id, text args, sales order id or None) of one event key, or None when the row is gone."""
    from app.models.sales import Customer, Invoice, Payment, SalesOrder, Shipment
    kind, rid, state = key.split(":")
    if kind == "promo":   # promo:<campaign>:<customer>: only while the campaign is still going out
        from app.models.crm import CRMEmailCampaign
        from app.models.sales import Customer
        from app.services.crm_campaign_service import render
        camp, cust = await db.get(CRMEmailCampaign, uuid.UUID(rid)), await db.get(Customer, uuid.UUID(state))
        return camp and cust and camp.status == "QUEUED" and (cust.id, {"text": render(camp.body, cust)}, None)
    rid = uuid.UUID(rid)
    if kind in SUPPLIER_KINDS:   # (supplier id, args, None): the supplier's room
        from app.models.procurement import PurchaseOrder
        from app.models.supplier_portal import SPPOResponse, SPUser
        resp = await db.get(SPPOResponse, rid) if kind == "spr" else None
        po = await db.get(PurchaseOrder, resp.po_id if resp else rid)
        if po is None:
            return None
        who = (await db.get(SPUser, resp.responded_by_user)) if resp and resp.responded_by_user else None
        return (po.supplier_id, {"ref": po.po_no, "date": po.expected_delivery_date.isoformat(),
                                 "who": who.full_name if who else "The supplier",
                                 "eta": resp.proposed_eta.isoformat() if resp and resp.proposed_eta else "-"}, None)
    if kind == "dord":   # a new or cancelled order goes to the dealer's account, every other state to the retailer
        from app.models.dealer_network import DealerOrder
        from app.models.distribution import Distributor
        order = await db.get(DealerOrder, rid)
        dealer = order and await db.get(Distributor, order.distributor_id)
        if order is None or dealer is None:
            return None
        retailer = await db.get(Customer, order.customer_id)
        target = dealer.customer_id if state in ("PENDING", "CANCELLED") else order.customer_id
        return target and (target, {"ref": order.order_no, "who": retailer.name, "dealer": dealer.name, "reason": order.decision_reason or ""}, order.id)
    if kind == "so":
        so = await db.get(SalesOrder, rid)
        return so and (so.customer_id, {"ref": so.order_no}, so.id)
    if kind == "sh":
        sh = await db.get(Shipment, rid)
        so = sh and await db.get(SalesOrder, sh.so_id)
        return so and (so.customer_id, {"ref": f"{sh.shipment_no} ({so.order_no})"}, so.id)
    if kind == "inv":
        inv = await db.get(Invoice, rid)
        return inv and (inv.customer_id, {"ref": inv.invoice_no, "due": inv.due_date.isoformat()}, inv.so_id)
    pay = await db.get(Payment, rid)
    inv = pay and await db.get(Invoice, pay.invoice_id)
    return inv and (inv.customer_id, {"ref": inv.invoice_no, "amount": f"{inv.currency} {pay.amount:,.2f}"}, inv.so_id)


async def deliver(db, keys) -> dict:
    from sqlalchemy.dialects.postgresql import insert
    from app.models.notifications import ConnectPartnerEvent
    keys = list(dict.fromkeys(keys))
    if not keys or not cd.configured():
        return {"sent": 0, "failed": 0, "no_room": 0}
    await db.execute(insert(ConnectPartnerEvent).values([{"key": k} for k in keys]).on_conflict_do_nothing())
    rows = (await db.execute(select(ConnectPartnerEvent).where(ConnectPartnerEvent.key.in_(keys), ConnectPartnerEvent.status == "queued")
                             .with_for_update(skip_locked=True))).scalars().all()
    return await _send(db, rows)


async def _send(db, rows) -> dict:
    from app.core.config import settings
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.portal import PortalAccount, PortalAccountStatus
    counts = {"sent": 0, "failed": 0, "no_room": 0}
    now = datetime.now(timezone.utc)
    portal = f"{(settings.PUBLIC_APP_URL or '').rstrip('/')}/portal"
    connect = (settings.CONNECT_PUBLIC_URL or "").rstrip("/")
    for row in rows:
        row.updated_at = now
        found = await _describe(db, row.key)
        room = None
        if found and row.key.split(":")[0] in SUPPLIER_KINDS:
            from app.models.supplier_portal import SPAccount, SPAccountStatus
            room = (await db.execute(select(ConnectRoom.room_id, SPAccount.preferred_language, literal(False).label("connect_offers"))
                                     .join(SPAccount, cast(SPAccount.id, String) == ConnectRoom.scope_id)
                                     .where(ConnectRoom.scope_type == "supplier_account", SPAccount.supplier_id == found[0],
                                            SPAccount.portal_status == SPAccountStatus.ACTIVE).limit(1))).first()
        elif found:
            room = (await db.execute(select(ConnectRoom.room_id, PortalAccount.preferred_language, PortalAccount.connect_offers)
                                     .join(PortalAccount, cast(PortalAccount.id, String) == ConnectRoom.scope_id)
                                     .where(ConnectRoom.scope_type == "portal_account", PortalAccount.linked_customer_id == str(found[0]),
                                            PortalAccount.portal_status == PortalAccountStatus.ACTIVE).limit(1))).first()
        if room is None:
            row.status = "no_room"
            counts["no_room"] += 1
            continue
        kind, _, state = row.key.split(":")
        t = TEXT.get(room.preferred_language or "en", TEXT["en"])
        if kind == "promo":
            if not room.connect_offers:   # the partner never opted in (or stopped): nothing is posted
                row.status = "no_consent"
                continue
            if _quiet(now):               # stays queued; the reconciler posts it after the quiet hours
                continue
            body = found[1]["text"] + "\n\n" + t["promo"]
        else:
            args = dict(found[1], date=f"{state[3:7]}-{state[7:9]}-{state[9:]}") if state.startswith("ETA") else found[1]
            # the order itself in the CONNECT app (Orders, checked again by the ERP on open) once CONNECT is live, else the partner portal
            url = (f"{(settings.PUBLIC_APP_URL or '').rstrip('/')}/supplier" if kind in SUPPLIER_KINDS
                   else f"{connect}/?order={found[2]}" if connect and found[2] else portal)
            body = t[f"{kind}:ETA" if state.startswith("ETA") else f"{kind}:{state}"].format(**args) + "\n" + t["open"].format(url=url)
        row.attempts += 1
        try:
            ev = await cd._client("PUT", f"/rooms/{quote(room.room_id, safe='')}/send/m.room.message/{quote('povu-erp-' + row.key, safe='')}",
                                  {"msgtype": "m.notice", "body": body})
            row.status, row.room_id, row.event_id, row.error = "sent", room.room_id, ev.get("event_id"), None
            counts["sent"] += 1
        except Exception as exc:
            row.status, row.error = "failed", type(exc).__name__[:200]
            counts["failed"] += 1
            log.warning("CONNECT partner event %s failed", row.key, exc_info=True)
    await db.commit()
    return counts


async def retry_pending(db) -> dict:
    """Reconciler pass (web-push-retry loop, per company): failed events with attempts left, newest 24 h, SKIP LOCKED."""
    from app.models.notifications import ConnectPartnerEvent
    if not cd.configured():
        return {"sent": 0, "failed": 0, "no_room": 0}
    now = datetime.now(timezone.utc)
    rows = (await db.execute(select(ConnectPartnerEvent).where(
        or_(ConnectPartnerEvent.status == "failed",   # also rows left queued by a worker that stopped mid-send
            (ConnectPartnerEvent.status == "queued") & (func.coalesce(ConnectPartnerEvent.updated_at, ConnectPartnerEvent.created_at) < now - timedelta(minutes=5))),
        ConnectPartnerEvent.attempts < MAX_ATTEMPTS, ConnectPartnerEvent.created_at > now - timedelta(hours=24))
        .order_by(ConnectPartnerEvent.created_at).limit(100).with_for_update(skip_locked=True))).scalars().all()
    return await _send(db, rows)
