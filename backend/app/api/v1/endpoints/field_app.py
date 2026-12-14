"""Field app (M38.S02/S03): one mobile screen per field role, scoped to the signed-in employee.

* Sales rep / pre-seller / moto rider (a SalesRep linked to the user): today's route stops, visits with GPS and outlet
  photo, order capture with server prices (DRAFT sales order, source FIELD_SALES), open invoices, collections
  (cash / M-Pesa code / cheque, PENDING until finance confirms) and M-Pesa STK requests.
* Delivery driver (DeliveryTrip.driver_user_id): my trips, start/finish, proof of delivery with signature, photo and
  GPS, failed delivery with reason.
* Cash collector (assigned collector on open dunning cases, DunningCase.assigned_collector_id; no SalesRep link
  needed): the assigned accounts only, their open invoices, collections and M-Pesa STK requests (M48.S01.T024).
* Field controller (permission field.audit): outlet audits with a fixed checklist, score, photos, GPS.
* Supervisor (permission field.supervise): compliance per rep (coverage, orders, collections, audit scores).

Every action that the device may retry carries a client_ref, so a resend never creates a second record.

Offline (owner 2026-12-13): the phone queues visits, orders and collections while there is no network and sends them later.
Each carries captured_at (when the rep did it); the record is dated by that, within MAX_OFFLINE_AGE. An order may name its
visit by the visit's client_ref (visit_ref) when the visit itself was still queued. A collection's receipt code is derived
from its client_ref (receipt_code), so the phone can show it to the customer at once, offline; the customer finds the same
code under their own portal account once the phone has synced.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user
from app.db.session import get_db

router = APIRouter()

CHECKLIST = (  # outlet audit items (v1); score = % OK
    ("stock_available", "Our core products are in stock"),
    ("shelf_share", "Products are on the agreed shelf / planogram"),
    ("price_tags", "Correct price tags are displayed"),
    ("posm", "Posters / branded material in place"),
    ("fridge", "Branded fridge is clean, ours only, switched on"),
    ("freshness", "No expired or damaged stock on shelf"),
    ("rep_visit", "Outlet confirms our rep visits on schedule"),
)
OPEN_INVOICE = ("ISSUED", "PARTIALLY_PAID", "OVERDUE")


# ── schemas ───────────────────────────────────────────────────────────────────

class GPS(BaseModel):
    lat: Optional[Decimal] = Field(default=None, ge=-90, le=90)
    lng: Optional[Decimal] = Field(default=None, ge=-180, le=180)


MAX_OFFLINE_AGE = timedelta(days=7)        # a queued action older than this is refused (the supervisor records it)
CLOCK_SKEW = timedelta(minutes=5)          # phone clocks run a little ahead


class Captured(BaseModel):
    captured_at: Optional[datetime] = None     # when the rep did it on the phone; blank = now


class VisitIn(GPS, Captured):
    client_ref: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    customer_id: uuid.UUID
    outcome: str = Field(pattern=r"^(ORDERED|NO_ORDER|CUSTOMER_CLOSED|CREDIT_HOLD|NOT_FOUND)$")
    notes: Optional[str] = Field(default=None, max_length=1000)


class LineIn(BaseModel):
    product_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=Decimal("1000000"))


class OrderIn(Captured):
    client_ref: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    customer_id: uuid.UUID
    requested_delivery_date: date
    payment_method: str = Field(default="cash", pattern=r"^(cash|mpesa|credit|bank_transfer)$")
    visit_id: Optional[uuid.UUID] = None
    visit_ref: Optional[str] = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")  # the visit's client_ref
    notes: Optional[str] = Field(default=None, max_length=1000)
    lines: List[LineIn] = Field(min_length=1, max_length=200)


class CollectionIn(GPS, Captured):
    client_ref: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    customer_id: uuid.UUID
    invoice_id: uuid.UUID          # v1: every collection settles an invoice (on-account credit is not booked yet)
    method: str = Field(pattern=r"^(CASH|MPESA|CHEQUE|BANK_TRANSFER)$")
    amount: Decimal = Field(gt=0, le=Decimal("100000000"), decimal_places=2)
    mpesa_code: Optional[str] = Field(default=None, pattern=r"^[A-Z0-9]{8,12}$")
    mpesa_phone: Optional[str] = Field(default=None, pattern=r"^\+?[0-9]{9,15}$")
    reference: Optional[str] = Field(default=None, max_length=100)
    notes: Optional[str] = Field(default=None, max_length=1000)


class StkIn(BaseModel):
    phone: str = Field(pattern=r"^(\+?254|0)[17][0-9]{8}$")
    amount: Decimal = Field(gt=0, le=Decimal("250000"), decimal_places=2)


class FailIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class AnswerIn(BaseModel):
    key: str
    ok: bool
    note: Optional[str] = Field(default=None, max_length=500)


class AuditIn(GPS):
    client_ref: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    customer_id: uuid.UUID
    answers: List[AnswerIn]
    notes: Optional[str] = Field(default=None, max_length=2000)


# ── helpers ───────────────────────────────────────────────────────────────────

async def _my_rep(db: AsyncSession, user):
    from app.models.field_sales import SalesRep

    return (await db.execute(select(SalesRep).where(SalesRep.user_id == user.id, SalesRep.is_active.is_(True))
                             .limit(1))).scalar_one_or_none()


async def _rep_or_403(db: AsyncSession, user):
    rep = await _my_rep(db, user)
    if rep is None:
        raise HTTPException(403, "You are not set up as a field sales rep. Ask your sales manager to link your login.")
    return rep


async def _route_stops(db: AsyncSession, rep):
    from app.models.field_sales import RouteStop, SalesRoute

    return (await db.execute(select(RouteStop, SalesRoute).join(SalesRoute, SalesRoute.id == RouteStop.route_id)
                             .where(SalesRoute.assigned_rep_id == rep.id, SalesRoute.is_active.is_(True))
                             .order_by(SalesRoute.code, RouteStop.stop_sequence))).all()


async def _my_customer(db: AsyncSession, rep, customer_id: uuid.UUID):
    """The customer if it is on one of the rep's routes (else 403); returns (customer, route_id)."""
    from app.models.sales import Customer

    for stop, route in await _route_stops(db, rep):
        if stop.customer_id == customer_id:
            customer = await db.get(Customer, customer_id)
            if customer is None or not customer.is_active:
                break
            return customer, route.id
    raise HTTPException(403, "This customer is not on your route.")


OPEN_CASE = ("OPEN", "ON_HOLD", "DISPUTED", "PROMISE_TO_PAY", "ESCALATED")  # not RESOLVED / CLOSED


async def _collector_cases(db: AsyncSession, user):
    """Open dunning cases assigned to this user as collector: what a cash collector may work on."""
    from app.models.dunning import DunningCase, DunningCaseStatus

    return (await db.execute(select(DunningCase).where(
        DunningCase.assigned_collector_id == user.id,
        DunningCase.case_status.in_([DunningCaseStatus(s) for s in OPEN_CASE])))).scalars().all()


async def _collect_scope(db: AsyncSession, user, customer_id: uuid.UUID):
    """(customer, rep or None) when the user may collect from this customer: it is on their rep route, or they are the
    assigned collector on an open dunning case of the customer. Anything else is 403."""
    from app.models.sales import Customer

    rep = await _my_rep(db, user)
    if rep is not None:
        for stop, _route in await _route_stops(db, rep):
            if stop.customer_id == customer_id:
                customer = await db.get(Customer, customer_id)
                if customer is not None and customer.is_active:
                    return customer, rep
    cases = await _collector_cases(db, user)
    if any(c.customer_id == customer_id for c in cases):
        customer = await db.get(Customer, customer_id)
        if customer is not None and customer.is_active:
            return customer, rep
    if rep is None and not cases:
        raise HTTPException(403, "You are not set up as a field sales rep or collector. Ask your manager to link your login.")
    raise HTTPException(403, "This customer is not on your route or collection list.")


def _gps(body):
    return getattr(body, "lat", None), getattr(body, "lng", None)


async def open_to_collect(db: AsyncSession, inv) -> Decimal:
    """Invoice balance minus collections already recorded and awaiting finance confirmation."""
    from app.models.field_ops import CashCollection

    pending = (await db.execute(select(func.coalesce(func.sum(CashCollection.amount), 0)).where(
        CashCollection.invoice_id == inv.id, CashCollection.status.in_(("PENDING", "DEPOSITED"))))).scalar_one()
    return Decimal(inv.total_amount) - Decimal(inv.paid_amount) - Decimal(pending)


def _when(body) -> datetime:
    """When the action happened: the phone's captured_at (offline queue), else now. Future or too old is refused."""
    now = datetime.now(timezone.utc)
    at = getattr(body, "captured_at", None)
    if at is None:
        return now
    if at.tzinfo is None:
        raise HTTPException(422, "captured_at needs a time zone.")
    if at > now + CLOCK_SKEW:
        raise HTTPException(422, "The phone's clock is ahead of the server; set the phone's date and time, then send again.")
    if at < now - MAX_OFFLINE_AGE:
        raise HTTPException(422, "This was saved on the phone more than 7 days ago and can no longer be sent; tell your supervisor.")
    return min(at, now)


def receipt_code(client_ref: Optional[str]) -> Optional[str]:
    """The receipt code the phone shows the customer for a collection: same rule on the phone (lib/field.ts receiptCode)."""
    if not client_ref:
        return None
    k = "".join(ch for ch in client_ref if ch.isalnum()).upper()[:10]
    return f"R-{k[:5]}-{k[5:]}"


def _no(prefix: str) -> str:
    return f"{prefix}-{date.today():%y%m%d}-{secrets.token_hex(4).upper()}"


MAX_PHOTOS = 10  # owner 2026-11-20: up to 10 photos per delivery / audit


def _forget(keys: list[str]) -> None:
    from app.services.document_storage_service import get_document_storage

    storage = get_document_storage()
    for k in keys:
        try:
            storage.delete(k)
        except Exception:
            pass


async def _store(file: UploadFile) -> str:
    """Store an image through the document storage service; returns the opaque key. Infected files are refused."""
    from app.services.document_storage_service import get_document_storage, scan_document

    if not (file.filename or "").lower().endswith((".jpg", ".jpeg", ".png")):
        raise HTTPException(415, "Photos and signatures must be JPG or PNG images.")
    storage = get_document_storage()
    stored = await storage.store_upload(file, max_bytes=8 * 1024 * 1024)
    from app.core.config import settings

    scan = (await scan_document(storage.path_for(stored.storage_key))).status
    if scan == "INFECTED" or (scan == "SCAN_ERROR" and settings.DOCUMENT_CLAMAV_HOST.strip()):
        storage.delete(stored.storage_key)
        raise HTTPException(422, "The file was rejected by the malware scanner (or the scanner is unavailable); try again.")
    return stored.storage_key


def _perm(user, code: str):
    if not has_permission(user, code):
        raise HTTPException(403, f"Missing permission {code}")


async def _existing(db: AsyncSession, model, client_ref: str):
    return (await db.execute(select(model).where(model.client_ref == client_ref))).scalar_one_or_none()


async def _replay(db: AsyncSession, model, client_ref: str, owner_attr: str, owner_id):
    """After an IntegrityError: the earlier record for this client_ref if it is the caller's own, else 409."""
    existing = await _existing(db, model, client_ref)
    if existing is None or getattr(existing, owner_attr) != owner_id:
        raise HTTPException(409, "This was already recorded, or conflicts with an existing record.")
    return existing


# ── who am I ──────────────────────────────────────────────────────────────────

@router.get("/me")
async def me(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.delivery import DeliveryTrip
    from app.models.van_sales import Van

    rep = await _my_rep(db, user)
    van = (await db.execute(select(Van).where(Van.driver_id == user.id).limit(1))).scalar_one_or_none()
    driver = (await db.execute(select(func.count()).select_from(DeliveryTrip).where(
        DeliveryTrip.driver_user_id == user.id, DeliveryTrip.trip_date >= date.today() - timedelta(days=1)))).scalar_one()
    return {
        "full_name": user.full_name or user.username,
        "rep": {"id": str(rep.id), "code": rep.code, "name": rep.name, "vehicle_type": rep.vehicle_type.value,
                "region": rep.region} if rep else None,
        "van": {"id": str(van.id), "van_code": van.van_code} if van else None,
        "is_driver": driver > 0,
        "is_collector": bool(await _collector_cases(db, user)),
        "can_audit": has_permission(user, "field.audit"),
        "can_supervise": has_permission(user, "field.supervise"),
    }


# ── rep: my day ───────────────────────────────────────────────────────────────

@router.get("/today")
async def today(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_sales import DailyTarget, VisitLog
    from app.models.sales import Customer, Invoice, InvoiceStatus, OrderSource, SalesOrder, SOLine, SOStatus

    rep = await _rep_or_403(db, user)
    stops = await _route_stops(db, rep)
    ids = [s.customer_id for s, _ in stops]
    customers = {c.id: c for c in (await db.execute(select(Customer).where(Customer.id.in_(ids)))).scalars()} if ids else {}
    visits = {v.customer_id: v for v in (await db.execute(select(VisitLog).where(
        VisitLog.rep_id == rep.id, VisitLog.visit_date == date.today()).order_by(VisitLog.visited_at))).scalars()}
    balances = dict((await db.execute(select(Invoice.customer_id, func.sum(Invoice.total_amount - Invoice.paid_amount)).where(
        Invoice.customer_id.in_(ids), Invoice.status.in_([InvoiceStatus[s] for s in OPEN_INVOICE]))
        .group_by(Invoice.customer_id))).all()) if ids else {}
    sold = (await db.execute(select(func.coalesce(func.sum(SOLine.ordered_quantity * SOLine.unit_price), 0)).join(
        SalesOrder, SalesOrder.id == SOLine.so_id).where(SalesOrder.sales_rep_id == rep.id, SalesOrder.order_date == date.today(),
                                                         SalesOrder.source == OrderSource.FIELD_SALES,
                                                         SalesOrder.status != SOStatus.CANCELLED))).scalar_one()
    target = (await db.execute(select(DailyTarget).where(DailyTarget.rep_id == rep.id, DailyTarget.target_date == date.today())
                               .limit(1))).scalar_one_or_none()
    out = []
    for stop, route in stops:
        c = customers.get(stop.customer_id)
        if c is None or not c.is_active:
            continue
        v = visits.get(c.id)
        out.append({"customer_id": str(c.id), "name": c.name, "contact": c.contact_person, "phone": c.phone,
                    "address": c.delivery_address or c.address, "route": route.name, "sequence": stop.stop_sequence,
                    "lat": float(stop.lat_override or c.gps_lat) if (stop.lat_override or c.gps_lat) is not None else None,
                    "lng": float(stop.lng_override or c.gps_lng) if (stop.lng_override or c.gps_lng) is not None else None,
                    "visit": {"id": str(v.id), "outcome": v.outcome.value, "order_id": str(v.order_id) if v.order_id else None}
                    if v else None,
                    "open_balance": float(balances.get(c.id) or 0), "currency": c.currency})
    return {"date": date.today().isoformat(), "stops": out, "visited": sum(1 for s in out if s["visit"]),
            "sold_today": float(sold), "target_amount": float(target.target_amount) if target else None}


@router.post("/visits", status_code=201)
async def log_visit(body: VisitIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_sales import VisitLog, VisitOutcome

    rep = await _rep_or_403(db, user)
    if (existing := await _existing(db, VisitLog, body.client_ref)) is not None:
        if existing.rep_id != rep.id:
            raise HTTPException(409, "Duplicate reference.")
        return {"id": str(existing.id), "duplicate": True}
    _, route_id = await _my_customer(db, rep, body.customer_id)
    lat, lng = _gps(body)
    at = _when(body)
    v = VisitLog(rep_id=rep.id, customer_id=body.customer_id, route_id=route_id, visit_date=at.astimezone().date(),
                 visited_at=at, outcome=VisitOutcome(body.outcome), gps_lat=lat, gps_lng=lng,
                 notes=body.notes, client_ref=body.client_ref)
    db.add(v)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return {"id": str((await _replay(db, VisitLog, body.client_ref, "rep_id", rep.id)).id), "duplicate": True}
    return {"id": str(v.id), "duplicate": False}


@router.post("/visits/{visit_id}/photo")
async def visit_photo(visit_id: uuid.UUID, file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                      user=Depends(get_current_user)):
    from app.models.field_sales import VisitLog

    rep = await _rep_or_403(db, user)
    v = await db.get(VisitLog, visit_id)
    if v is None or v.rep_id != rep.id:
        raise HTTPException(404, "Visit not found")
    v.photo_key = await _store(file)
    await db.commit()
    return {"ok": True}


@router.get("/catalog")
async def catalog(customer_id: uuid.UUID, search: Optional[str] = Query(None, max_length=100),
                  db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.master import Product
    from app.services.customer_pricing import unit_price

    rep = await _rep_or_403(db, user)
    customer, _ = await _my_customer(db, rep, customer_id)
    q = select(Product).where(Product.is_active.is_(True))
    if search:
        q = q.where(or_(Product.name.ilike(f"%{search.strip()}%"), Product.sku.ilike(f"%{search.strip()}%")))
    items, cache = [], {}
    for p in (await db.execute(q.order_by(Product.name).limit(5000))).scalars():   # price first, then keep 60: unpriced products must not crowd out the orderable ones
        price = await unit_price(db, p, customer, None, Decimal("1"), cache=cache)
        if price is not None:
            items.append({"product_id": str(p.id), "sku": p.sku, "name": p.name, "uom": p.uom.value, "unit_price": float(price)})
            if len(items) == 60:
                break
    return {"currency": customer.currency, "items": items}


@router.post("/orders", status_code=201)
async def place_order(body: OrderIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_sales import VisitLog, VisitOutcome
    from app.models.master import Product
    from app.models.sales import OrderSource, PaymentMethod, SalesOrder, SOLine, SOStatus
    from app.services.commercial_access_service import inherit_commercial_scope
    from app.services.customer_pricing import unit_price

    rep = await _rep_or_403(db, user)
    offline_id = f"field:{body.client_ref}"
    existing = (await db.execute(select(SalesOrder).where(SalesOrder.offline_id == offline_id))).scalar_one_or_none()
    if existing is not None:
        if existing.sales_rep_id != rep.id:
            raise HTTPException(409, "Duplicate reference.")
        return {"id": str(existing.id), "order_no": existing.order_no, "duplicate": True}
    customer, route_id = await _my_customer(db, rep, body.customer_id)
    at = _when(body)
    if body.requested_delivery_date < date.today():
        raise HTTPException(422, "The delivery date cannot be in the past.")
    if len({l.product_id for l in body.lines}) != len(body.lines):
        raise HTTPException(422, "Each product may appear only once.")
    priced = []
    for line in body.lines:
        product = await db.get(Product, line.product_id)
        if product is None or not product.is_active:
            raise HTTPException(422, "A product in the order is not available.")
        price = await unit_price(db, product, customer, None, line.quantity)
        if price is None:
            raise HTTPException(422, f"{product.name} has no price for this customer.")
        priced.append((product, line.quantity, price))
    so = SalesOrder(order_no=_no("FS"), customer_id=customer.id, order_date=at.astimezone().date(),
                    requested_delivery_date=body.requested_delivery_date, status=SOStatus.DRAFT, currency=customer.currency,
                    payment_method=PaymentMethod(body.payment_method), source=OrderSource.FIELD_SALES, sales_rep_id=rep.id,
                    route_id=route_id, offline_id=offline_id, offline_synced_at=datetime.now(timezone.utc),
                    created_by_id=user.id, notes=body.notes)
    inherit_commercial_scope(so, customer)
    db.add(so)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = (await db.execute(select(SalesOrder).where(SalesOrder.offline_id == offline_id))).scalar_one_or_none()
        if existing is None or existing.sales_rep_id != rep.id:
            raise HTTPException(409, "The order could not be saved; please send it again.")
        return {"id": str(existing.id), "order_no": existing.order_no, "duplicate": True}
    so_lines = [SOLine(so_id=so.id, line_no=n, product_id=product.id, ordered_quantity=qty, unit=product.uom.value,
                       unit_price=price, cost_price=product.standard_cost, discount_pct=Decimal("0"))
                for n, (product, qty, price) in enumerate(priced, start=1)]
    db.add_all(so_lines)
    await db.flush()
    from app.services.shop_promotions import apply_to_order  # same list price for all; the shop's promotions on top

    promotions = await apply_to_order(db, so, customer)
    order_total = sum((l.ordered_quantity * l.unit_price * (1 - l.discount_pct) for l in so_lines), Decimal("0"))  # before commit expires the lines
    v = await db.get(VisitLog, body.visit_id) if body.visit_id else (
        await _existing(db, VisitLog, body.visit_ref) if body.visit_ref else None)
    if v is not None and v.rep_id == rep.id and v.customer_id == customer.id:
        v.order_id, v.outcome = so.id, VisitOutcome.ORDERED
    await db.commit()
    from app.services.notifications_service import notify_new_order
    await notify_new_order(db, so, customer.name, "field")
    return {"id": str(so.id), "order_no": so.order_no, "currency": so.currency,
            "total": float(order_total), "promotions": promotions, "duplicate": False}


@router.get("/customers/{customer_id}/invoices")
async def open_invoices(customer_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.sales import Invoice, InvoiceStatus

    await _collect_scope(db, user, customer_id)
    rows = (await db.execute(select(Invoice).where(Invoice.customer_id == customer_id,
                                                  Invoice.status.in_([InvoiceStatus[s] for s in OPEN_INVOICE]))
                             .order_by(Invoice.due_date))).scalars().all()
    return [{"id": str(i.id), "invoice_no": i.invoice_no, "due_date": str(i.due_date), "currency": i.currency,
             "total": float(i.total_amount), "outstanding": float(i.total_amount - i.paid_amount),
             "overdue": i.due_date < date.today()} for i in rows]


@router.post("/collections", status_code=201)
async def record_collection(body: CollectionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_ops import CashCollection
    from app.models.sales import Invoice, InvoiceStatus

    if (existing := await _existing(db, CashCollection, body.client_ref)) is not None:
        if existing.collected_by_id != user.id:
            raise HTTPException(409, "Duplicate reference.")
        return {"id": str(existing.id), "collection_no": existing.collection_no, "receipt_code": receipt_code(existing.client_ref),
                "duplicate": True}
    customer, rep = await _collect_scope(db, user, body.customer_id)
    if body.method == "MPESA" and not body.mpesa_code:
        raise HTTPException(422, "Enter the M-Pesa confirmation code from the customer's message.")
    inv = (await db.execute(select(Invoice).where(Invoice.id == body.invoice_id).with_for_update())).scalar_one_or_none()
    if inv is None or inv.customer_id != customer.id or inv.status.value not in OPEN_INVOICE:
        raise HTTPException(422, "The invoice is not an open invoice of this customer.")
    if body.amount > await open_to_collect(db, inv):
        raise HTTPException(422, "The amount is more than the invoice's open balance (including collections awaiting confirmation).")
    so_id = inv.so_id
    lat, lng = _gps(body)
    at = _when(body)
    c = CashCollection(collection_no=_no("COL"), customer_id=customer.id, invoice_id=body.invoice_id, sales_order_id=so_id,
                       rep_id=rep.id if rep else None, collected_by_id=user.id, collection_date=at.astimezone().date(), method=body.method,
                       amount=body.amount, currency=inv.currency, reference=body.reference, mpesa_code=body.mpesa_code,
                       mpesa_phone=body.mpesa_phone, gps_lat=lat, gps_lng=lng, status="PENDING", client_ref=body.client_ref,
                       notes=body.notes)
    db.add(c)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await _existing(db, CashCollection, body.client_ref)
        if existing is not None and existing.collected_by_id == user.id:
            return {"id": str(existing.id), "collection_no": existing.collection_no, "receipt_code": receipt_code(existing.client_ref),
                    "duplicate": True}
        raise HTTPException(409, "This M-Pesa code was already recorded.")
    return {"id": str(c.id), "collection_no": c.collection_no, "receipt_code": receipt_code(c.client_ref), "status": c.status,
            "duplicate": False}


@router.get("/collections")
async def my_collections(day: Optional[date] = None, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_ops import CashCollection
    from app.models.sales import Customer

    rows = (await db.execute(select(CashCollection, Customer.name).join(Customer, Customer.id == CashCollection.customer_id)
                             .where(CashCollection.collected_by_id == user.id,
                                    CashCollection.collection_date == (day or date.today()))
                             .order_by(CashCollection.created_at.desc()))).all()
    return [{"id": str(c.id), "collection_no": c.collection_no, "customer": name, "method": c.method,
             "amount": float(c.amount), "currency": c.currency, "status": c.status, "mpesa_code": c.mpesa_code,
             "receipt_code": receipt_code(c.client_ref)}
            for c, name in rows]


@router.post("/invoices/{invoice_id}/stk", status_code=201)
async def stk_push(invoice_id: uuid.UUID, body: StkIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Ask the customer's phone to pay an invoice by M-Pesa (STK push on the invoice's order)."""
    from app.models.sales import Invoice, SalesOrder
    from app.services import mpesa_service

    inv = await db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    customer, _ = await _collect_scope(db, user, inv.customer_id)
    if inv.status.value not in OPEN_INVOICE:
        raise HTTPException(422, "This invoice is not open.")
    if body.amount > inv.total_amount - inv.paid_amount:
        raise HTTPException(422, "The amount is more than the invoice's open balance.")
    digits = lambda x: (x or "")[-9:]  # compare the national number (07.. / 2547..)
    if not customer.phone or digits(customer.phone) != digits(body.phone):
        raise HTTPException(422, "M-Pesa requests go only to the customer's registered phone number.")
    so = (await db.execute(select(SalesOrder).where(SalesOrder.id == inv.so_id).with_for_update())).scalar_one()
    if so.payment_method.value != "mpesa":
        raise HTTPException(422, "This order is not set up for M-Pesa payment; record the M-Pesa code instead.")
    tx = await mpesa_service.initiate_payment(db, so, body.phone, body.amount, user.id)
    await db.commit()
    return {"id": str(tx.id), "status": getattr(tx.status, "value", tx.status), "checkout_request_id": tx.mpesa_request_id}


@router.get("/collector/accounts")
async def collector_accounts(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """The cash collector's own list: customers of the open dunning cases assigned to them, nothing else."""
    from app.models.sales import Customer, Invoice, InvoiceStatus

    cases = await _collector_cases(db, user)
    if not cases:
        raise HTTPException(403, "No collection accounts are assigned to you.")
    ids = list({c.customer_id for c in cases})
    customers = {c.id: c for c in (await db.execute(select(Customer).where(Customer.id.in_(ids)))).scalars()}
    balances = dict((await db.execute(select(Invoice.customer_id, func.sum(Invoice.total_amount - Invoice.paid_amount)).where(
        Invoice.customer_id.in_(ids), Invoice.status.in_([InvoiceStatus[s] for s in OPEN_INVOICE]))
        .group_by(Invoice.customer_id))).all())
    out = []
    for case in sorted(cases, key=lambda c: (-(c.priority_score or 0), c.case_no)):
        cu = customers.get(case.customer_id)
        if cu is None or not cu.is_active:
            continue
        out.append({"case_id": str(case.id), "case_no": case.case_no, "status": case.case_status.value,
                    "customer_id": str(cu.id), "name": cu.name, "contact": cu.contact_person, "phone": cu.phone,
                    "address": cu.delivery_address or cu.address,
                    "lat": float(cu.gps_lat) if cu.gps_lat is not None else None,
                    "lng": float(cu.gps_lng) if cu.gps_lng is not None else None,
                    "overdue": float(case.total_overdue_amount or 0), "open_balance": float(balances.get(cu.id) or 0),
                    "currency": cu.currency, "next_action_date": str(case.next_action_date) if case.next_action_date else None})
    return out


# ── driver: my trips ──────────────────────────────────────────────────────────

async def _my_trip(db: AsyncSession, user, trip_id: uuid.UUID):
    from app.models.delivery import DeliveryTrip

    trip = await db.get(DeliveryTrip, trip_id)
    if trip is None or trip.driver_user_id != user.id:
        raise HTTPException(404, "Trip not found")
    return trip


async def _my_stop(db: AsyncSession, user, trip_order_id: uuid.UUID):
    from app.models.delivery import TripOrder

    to = (await db.execute(select(TripOrder).where(TripOrder.id == trip_order_id).with_for_update())).scalar_one_or_none()
    if to is None:
        raise HTTPException(404, "Stop not found")
    trip = await _my_trip(db, user, to.trip_id)
    return to, trip


@router.get("/trips")
async def my_trips(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.delivery import DeliveryTrip, TripOrder
    from app.models.sales import Customer, SalesOrder, Shipment

    trips = (await db.execute(select(DeliveryTrip).where(DeliveryTrip.driver_user_id == user.id,
                                                         DeliveryTrip.trip_date >= date.today() - timedelta(days=1))
                              .order_by(DeliveryTrip.trip_date, DeliveryTrip.trip_no))).scalars().all()
    out = []
    for t in trips:
        rows = (await db.execute(select(TripOrder, Shipment, SalesOrder, Customer)
                                 .join(Shipment, Shipment.id == TripOrder.shipment_id)
                                 .join(SalesOrder, SalesOrder.id == Shipment.so_id)
                                 .join(Customer, Customer.id == SalesOrder.customer_id)
                                 .where(TripOrder.trip_id == t.id).order_by(TripOrder.delivery_sequence))).all()
        out.append({"id": str(t.id), "trip_no": t.trip_no, "trip_date": str(t.trip_date), "status": t.status.value,
                    "vehicle": t.vehicle_plate, "stops": [
                        {"id": str(o.id), "sequence": o.delivery_sequence, "status": o.status.value,
                         "failure_reason": o.failure_reason, "shipment_no": sh.shipment_no, "order_no": so.order_no,
                         "customer": c.name, "phone": c.phone, "address": c.delivery_address or c.address,
                         "lat": float(c.gps_lat) if c.gps_lat is not None else None,
                         "lng": float(c.gps_lng) if c.gps_lng is not None else None} for o, sh, so, c in rows]})
    return out


async def _tell_dispatcher(db: AsyncSession, trip, user, title: str, text: str, warn: bool = False) -> None:
    """M54.S01.T004: the trip's dispatcher hears trip progress at once (ERP bell, push, POVU CONNECT via connect_notify)."""
    if not trip.created_by_id or trip.created_by_id == user.id:
        return
    from app.models.notifications import NotificationType
    from app.schemas.notifications import NotificationCreate
    from app.services.notifications_service import create_notification
    await create_notification(db, NotificationCreate(
        user_id=str(trip.created_by_id), title=title, message=f"{getattr(user, 'full_name', None) or 'The driver'}: {text}",
        notification_type=NotificationType.WARNING if warn else NotificationType.INFO,
        reference_type="delivery_trip", reference_id=str(trip.id), module="delivery"))


@router.post("/trips/{trip_id}/start")
async def start_trip(trip_id: uuid.UUID, background: BackgroundTasks, db: AsyncSession = Depends(get_db),
                     user=Depends(get_current_user)):
    from app.models.delivery import TripStatus
    from app.services.customer_messaging import notify_trip_started

    trip = await _my_trip(db, user, trip_id)
    if trip.status not in (TripStatus.PLANNED, TripStatus.LOADING):
        raise HTTPException(409, f"Trip is {trip.status.value}.")
    from app.services.crate_service import assert_loaded
    await assert_loaded(db, trip.id)   # M56.S02.T003: every crate of the trip is scanned onto the vehicle first
    trip.status, trip.departed_at = TripStatus.IN_TRANSIT, datetime.now(timezone.utc)
    await db.commit()
    background.add_task(notify_trip_started, trip.id)  # "on the way" to each shop (WhatsApp / SMS once set up)
    await _tell_dispatcher(db, trip, user, f"Trip {trip.trip_no} started", "on the way.")
    return {"status": "IN_TRANSIT"}


class LivePosition(BaseModel):
    lat: Decimal = Field(ge=-90, le=90)
    lng: Decimal = Field(ge=-180, le=180)


@router.post("/trips/{trip_id}/position", status_code=204)
async def trip_position(trip_id: uuid.UUID, body: LivePosition, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """The driver's phone reports where the vehicle is while the trip is on the road: the shops on the trip see it and a live ETA."""
    from app.models.delivery import TripStatus

    trip = await _my_trip(db, user, trip_id)
    if trip.status != TripStatus.IN_TRANSIT:
        raise HTTPException(409, f"Trip is {trip.status.value}.")
    trip.last_lat, trip.last_lng, trip.last_seen_at = body.lat, body.lng, datetime.now(timezone.utc)
    await db.commit()


@router.post("/trips/{trip_id}/finish")
async def finish_trip(trip_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.delivery import TripOrder, TripOrderStatus, TripStatus

    trip = await _my_trip(db, user, trip_id)
    if trip.status != TripStatus.IN_TRANSIT:
        raise HTTPException(409, f"Trip is {trip.status.value}.")
    pending = (await db.execute(select(func.count()).select_from(TripOrder).where(
        TripOrder.trip_id == trip.id, TripOrder.status == TripOrderStatus.PENDING))).scalar_one()
    if pending:
        raise HTTPException(409, f"{pending} stop(s) still have no result.")
    trip.status, trip.returned_at = TripStatus.COMPLETED, datetime.now(timezone.utc)
    await db.commit()
    counts = dict((await db.execute(select(TripOrder.status, func.count()).where(TripOrder.trip_id == trip.id)
                                    .group_by(TripOrder.status))).all())
    summary = ", ".join(f"{n} {st.value.lower()}" for st, n in sorted(counts.items(), key=lambda x: x[0].value))
    await _tell_dispatcher(db, trip, user, f"Trip {trip.trip_no} finished", f"{summary or 'no stops'}.")
    return {"status": "COMPLETED"}


@router.post("/trip-orders/{trip_order_id}/deliver", status_code=201)
async def deliver(trip_order_id: uuid.UUID, received_by: str = Form(..., min_length=2, max_length=255),
                  lat: Optional[Decimal] = Form(None, ge=-90, le=90), lng: Optional[Decimal] = Form(None, ge=-180, le=180),
                  notes: Optional[str] = Form(None, max_length=1000), signature: UploadFile = File(...),
                  crates_returned: int = Form(0, ge=0, le=500),
                  photo: Optional[UploadFile] = File(None), photos: Optional[list[UploadFile]] = File(None),
                  db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.delivery import ProofOfDelivery, TripOrderStatus, TripStatus
    from app.models.sales import Shipment, ShipmentStatus

    to, trip = await _my_stop(db, user, trip_order_id)
    if trip.status != TripStatus.IN_TRANSIT:
        raise HTTPException(409, "Start the trip first.")
    existing = (await db.execute(select(ProofOfDelivery).where(ProofOfDelivery.trip_order_id == to.id))).scalar_one_or_none()
    if existing is not None:  # a resend after a lost response
        return {"id": str(existing.id), "status": to.status.value, "duplicate": True}
    if to.status not in (TripOrderStatus.PENDING, TripOrderStatus.FAILED):  # FAILED: re-attempt later the same trip
        raise HTTPException(409, f"This stop is {to.status.value.lower()}.")
    files = [f for f in [photo, *(photos or [])] if f is not None and f.filename]
    if len(files) > MAX_PHOTOS:
        raise HTTPException(422, f"At most {MAX_PHOTOS} photos per delivery.")
    if not all((f.filename or "").lower().endswith((".jpg", ".jpeg", ".png")) for f in [signature, *files]):
        raise HTTPException(415, "Photos and signatures must be JPG or PNG images.")
    stored: list[str] = []
    try:
        for f in [signature, *files]:
            stored.append(await _store(f))
    except Exception:
        _forget(stored)  # nothing half-saved when one photo is refused
        raise
    sig_key = stored[0]
    # several photos: their storage keys, comma-separated (uuid hex keys, so the comma is safe; photo_url is free text)
    photo_key = ",".join(stored[1:]) or None
    pod = ProofOfDelivery(shipment_id=to.shipment_id, trip_order_id=to.id, received_by=received_by.strip(),
                          signature_key=sig_key, photo_url=photo_key, delivered_at=datetime.now(timezone.utc),
                          gps_lat=lat, gps_lng=lng, notes=notes, confirmed_by_id=user.id)
    db.add(pod)
    to.status = TripOrderStatus.DELIVERED
    from app.services.crate_service import delivered as crates_delivered
    await crates_delivered(db, to.shipment_id, trip.id, crates_returned, user.id)
    shipment = await db.get(Shipment, to.shipment_id)
    if shipment is not None and shipment.status == ShipmentStatus.DISPATCHED:
        # the invoice is cut at delivery and e-mailed to the shop (never blocks the delivery)
        from app.services.invoice_delivery_service import invoice_on_delivery

        await invoice_on_delivery(db, shipment.id, user.id)
        shipment.status = ShipmentStatus.DELIVERED
    try:
        await db.commit()
    except IntegrityError:  # a parallel identical request won
        await db.rollback()
        _forget(stored)
        existing = (await db.execute(select(ProofOfDelivery).where(ProofOfDelivery.trip_order_id == trip_order_id))).scalar_one()
        return {"id": str(existing.id), "status": "DELIVERED", "duplicate": True}
    return {"id": str(pod.id), "status": to.status.value, "duplicate": False}


@router.post("/trip-orders/{trip_order_id}/fail")
async def fail_delivery(trip_order_id: uuid.UUID, body: FailIn, db: AsyncSession = Depends(get_db),
                        user=Depends(get_current_user)):
    from app.models.delivery import TripOrderStatus, TripStatus

    to, trip = await _my_stop(db, user, trip_order_id)
    if trip.status != TripStatus.IN_TRANSIT or to.status != TripOrderStatus.PENDING:
        raise HTTPException(409, "This stop is not open.")
    to.status, to.failure_reason = TripOrderStatus.FAILED, body.reason
    await db.commit()
    await _tell_dispatcher(db, trip, user, f"Delivery failed on trip {trip.trip_no}, stop {to.delivery_sequence}", body.reason, warn=True)
    return {"status": "FAILED"}


# ── field controller: outlet audits ───────────────────────────────────────────

@router.get("/audit-checklist")
async def audit_checklist(user=Depends(get_current_user)):
    _perm(user, "field.audit")
    return [{"key": k, "label": label} for k, label in CHECKLIST]


@router.get("/audit-outlets")
async def audit_outlets(search: str = Query(..., min_length=2, max_length=100), db: AsyncSession = Depends(get_db),
                        user=Depends(get_current_user)):
    """Outlets on any active route, with the rep who serves them."""
    from app.models.field_sales import RouteStop, SalesRep, SalesRoute
    from app.models.sales import Customer

    _perm(user, "field.audit")
    rows = (await db.execute(select(Customer, SalesRoute, SalesRep).join(RouteStop, RouteStop.customer_id == Customer.id)
                             .join(SalesRoute, SalesRoute.id == RouteStop.route_id)
                             .outerjoin(SalesRep, SalesRep.id == SalesRoute.assigned_rep_id)
                             .where(SalesRoute.is_active.is_(True), Customer.is_active.is_(True),
                                    or_(Customer.name.ilike(f"%{search}%"), Customer.code.ilike(f"%{search}%")))
                             .order_by(Customer.name).limit(30))).all()
    return [{"customer_id": str(c.id), "name": c.name, "address": c.delivery_address or c.address, "route": r.name,
             "rep": rep.name if rep else None} for c, r, rep in rows]


@router.post("/audits", status_code=201)
async def create_audit(body: AuditIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_ops import FieldAudit
    from app.models.field_sales import RouteStop, SalesRoute
    from app.models.sales import Customer

    _perm(user, "field.audit")
    if (existing := await _existing(db, FieldAudit, body.client_ref)) is not None:
        if existing.auditor_id != user.id:
            raise HTTPException(409, "Duplicate reference.")
        return {"id": str(existing.id), "audit_no": existing.audit_no, "score": float(existing.score), "duplicate": True}
    keys = [k for k, _ in CHECKLIST]
    answers = {a.key: a for a in body.answers}
    if len(body.answers) != len(keys) or sorted(answers) != sorted(keys):
        raise HTTPException(422, "Answer every checklist item exactly once.")
    customer = await db.get(Customer, body.customer_id)
    if customer is None or not customer.is_active:
        raise HTTPException(404, "Outlet not found")
    route = (await db.execute(select(SalesRoute).join(RouteStop, RouteStop.route_id == SalesRoute.id).where(
        RouteStop.customer_id == customer.id, SalesRoute.is_active.is_(True)).order_by(SalesRoute.code).limit(1))).scalar_one_or_none()
    score = Decimal(sum(1 for a in answers.values() if a.ok) * 100) / Decimal(len(keys))
    lat, lng = _gps(body)
    audit = FieldAudit(audit_no=_no("AUD"), auditor_id=user.id, rep_id=route.assigned_rep_id if route else None,
                       customer_id=customer.id, route_id=route.id if route else None, audit_date=date.today(),
                       answers=[{"key": k, "ok": answers[k].ok, "note": answers[k].note} for k in keys],
                       score=score.quantize(Decimal("0.01")), photo_keys=[], gps_lat=lat, gps_lng=lng,
                       client_ref=body.client_ref, notes=body.notes)
    db.add(audit)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await _replay(db, FieldAudit, body.client_ref, "auditor_id", user.id)
        return {"id": str(existing.id), "audit_no": existing.audit_no, "score": float(existing.score), "duplicate": True}
    return {"id": str(audit.id), "audit_no": audit.audit_no, "score": float(audit.score), "duplicate": False}


@router.post("/audits/{audit_id}/photo")
async def audit_photo(audit_id: uuid.UUID, file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                      user=Depends(get_current_user)):
    from app.models.field_ops import FieldAudit

    _perm(user, "field.audit")
    audit = (await db.execute(select(FieldAudit).where(FieldAudit.id == audit_id).with_for_update())).scalar_one_or_none()
    if audit is None or audit.auditor_id != user.id:
        raise HTTPException(404, "Audit not found")
    if len(audit.photo_keys or []) >= MAX_PHOTOS:
        raise HTTPException(422, f"At most {MAX_PHOTOS} photos per audit.")
    audit.photo_keys = [*(audit.photo_keys or []), await _store(file)]
    await db.commit()
    return {"photos": len(audit.photo_keys)}


@router.get("/audits")
async def list_audits(days: int = Query(7, ge=1, le=92), db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_ops import FieldAudit
    from app.models.field_sales import SalesRep
    from app.models.sales import Customer

    supervise = has_permission(user, "field.supervise")
    if not supervise:
        _perm(user, "field.audit")
    q = (select(FieldAudit, Customer.name, SalesRep.name).join(Customer, Customer.id == FieldAudit.customer_id)
         .outerjoin(SalesRep, SalesRep.id == FieldAudit.rep_id)
         .where(FieldAudit.audit_date >= date.today() - timedelta(days=days)))
    if not supervise:
        q = q.where(FieldAudit.auditor_id == user.id)
    rows = (await db.execute(q.order_by(FieldAudit.created_at.desc()).limit(200))).all()
    labels = dict(CHECKLIST)
    return [{"id": str(a.id), "audit_no": a.audit_no, "date": str(a.audit_date), "outlet": cname, "rep": rname,
             "score": float(a.score), "photos": len(a.photo_keys or []),
             "failed": [labels.get(x["key"], x["key"]) for x in a.answers if not x["ok"]]} for a, cname, rname in rows]


# ── supervisor ────────────────────────────────────────────────────────────────

@router.get("/compliance")
async def compliance(days: int = Query(7, ge=1, le=92), db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Per active rep over the last N days: route coverage, orders, collections, audit scores."""
    from app.services.field_daily_summary import rep_stats

    _perm(user, "field.supervise")
    since = date.today() - timedelta(days=days - 1)
    out = [{k: v for k, v in r.items() if k != "user_id"} for r in await rep_stats(db, since)]
    return {"days": days, "since": since.isoformat(), "reps": out}


@router.get("/moto")
async def moto_overview(days: int = Query(7, ge=1, le=92), db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Moto/van riders for supervisors: open fraud alerts and the performance leaderboard, with rider names."""
    from app.models.user import User
    from app.services import moto_sales_service as moto

    _perm(user, "field.supervise")
    alerts = await moto.list_fraud_alerts(db, status="OPEN", limit=100)
    board = await moto.leaderboard(db, from_date=date.today() - timedelta(days=days - 1), to_date=date.today())
    ids = {a.driver_id for a in alerts if a.driver_id} | {uuid.UUID(b["driver_id"]) for b in board if b["driver_id"] not in (None, "None")}
    names = {u.id: (u.full_name or u.username) for u in (await db.execute(select(User).where(User.id.in_(ids)))).scalars()} if ids else {}
    return {
        "alerts": [{"id": str(a.id), "fraud_type": a.fraud_type, "severity": a.severity, "risk_score": float(a.risk_score or 0),
                    "rider": names.get(a.driver_id), "description": a.description,
                    "created_at": a.created_at.isoformat() if a.created_at else None} for a in alerts],
        "leaderboard": [{**b, "rider": names.get(uuid.UUID(b["driver_id"])) if b["driver_id"] not in (None, "None") else None}
                        for b in board],
    }


# ── screen timings (P-5, Kenya pilot) ─────────────────────────────────────────
# The phone measures each screen (opened -> its data on screen) and each send, with KB and the network type the phone
# reports, and posts them in batches. Supervisors read p50 / p90 per screen and network. Rows are kept 60 days.

SCREEN_GUIDE_MS = {"slow-2g": 20000, "2g": 20000, "3g": 8000, "4g": 3000}   # same guides as the slow-network test (P-3)
TIMING_KEEP = timedelta(days=60)


class TimingIn(BaseModel):
    screen: str = Field(pattern=r"^[a-z][a-z_]{1,39}$")
    ms: int = Field(ge=0, le=600_000)
    kb: float = Field(ge=0, le=100_000)
    requests: int = Field(ge=0, le=1000)
    net: Optional[str] = Field(default=None, pattern=r"^(slow-2g|2g|3g|4g)$")
    downlink: Optional[float] = Field(default=None, ge=0, le=10_000)
    rtt: Optional[int] = Field(default=None, ge=0, le=60_000)
    saved_copy: bool = False
    at: datetime


class TimingsIn(BaseModel):
    items: List[TimingIn] = Field(min_length=1, max_length=50)


@router.post("/timings", status_code=201)
async def post_timings(body: TimingsIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Screen timings from this user's phone. A timing dated in the future or older than the keep period is skipped."""
    from app.models.field_ops import FieldScreenTiming

    now = datetime.now(timezone.utc)
    rows = []
    for t in body.items:
        at = t.at if t.at.tzinfo else t.at.replace(tzinfo=timezone.utc)
        if at > now + timedelta(minutes=5) or at < now - TIMING_KEEP:
            continue
        rows.append(FieldScreenTiming(user_id=user.id, screen=t.screen, ms=t.ms, kb=round(t.kb, 1), requests=t.requests, net=t.net,
                                      downlink=t.downlink, rtt=t.rtt, saved_copy=t.saved_copy, measured_at=at))
    db.add_all(rows)
    await db.commit()
    return {"saved": len(rows), "skipped": len(body.items) - len(rows)}


@router.get("/timings")
async def timings_summary(days: int = Query(7, ge=1, le=60), db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Per screen and network over the last N days: count, median and 90th-percentile time, average KB, share over the
    guide for that network (4G 3 s, 3G 8 s, 2G 20 s). Timings shown from the phone's saved copy are counted apart."""
    from app.models.field_ops import FieldScreenTiming as T

    _perm(user, "field.supervise")
    since = datetime.now(timezone.utc) - timedelta(days=days)
    net = func.coalesce(T.net, "unknown")
    q = (select(T.screen, net.label("net"), func.count().label("n"),
                func.percentile_cont(0.5).within_group(T.ms).label("p50"),
                func.percentile_cont(0.9).within_group(T.ms).label("p90"),
                func.avg(T.kb).label("kb"), func.avg(T.requests).label("req"),
                func.count(func.distinct(T.user_id)).label("phones"),
                func.sum(case(*[(and_(T.net == k, T.ms > v), 1) for k, v in SCREEN_GUIDE_MS.items()], else_=0)).label("over"))
         .where(T.measured_at >= since, T.saved_copy.is_(False)).group_by(T.screen, net).order_by(T.screen, net))
    rows = [{"screen": r.screen, "net": r.net, "count": r.n, "phones": r.phones, "p50_ms": round(r.p50), "p90_ms": round(r.p90),
             "avg_kb": round(float(r.kb), 1), "avg_requests": round(float(r.req), 1),
             "guide_ms": SCREEN_GUIDE_MS.get(r.net), "over_guide": int(r.over or 0)} for r in (await db.execute(q)).all()]
    saved = (await db.execute(select(func.count()).where(T.measured_at >= since, T.saved_copy.is_(True)))).scalar_one()
    return {"days": days, "since": since.isoformat(), "rows": rows, "from_saved_copy": saved}


# ── Merchandiser shelf check (M40.S01.T004) ─────────────────────────────────────
# During a visit the rep records, per product, the facings on the shelf, out-of-stock, the shelf price and whether
# the planogram is followed, with an optional photo. Supervisors see per outlet and product what is missing.

class ShelfLineIn(BaseModel):
    product_id: uuid.UUID
    facings: int = Field(ge=0, le=500)
    out_of_stock: bool = False
    shelf_price: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("10000000"))
    planogram_ok: Optional[bool] = None
    notes: Optional[str] = Field(default=None, max_length=300)


class ShelfIn(BaseModel):
    lines: List[ShelfLineIn] = Field(min_length=1, max_length=200)


async def _my_visit(db: AsyncSession, user, visit_id: uuid.UUID):
    from app.models.field_sales import VisitLog
    rep = await _rep_or_403(db, user)
    v = await db.get(VisitLog, visit_id)
    if v is None or v.rep_id != rep.id:
        raise HTTPException(404, "Visit not found")
    return v


@router.put("/visits/{visit_id}/shelf")
async def save_shelf(visit_id: uuid.UUID, body: ShelfIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Record (or correct) the shelf check of a visit; a product sent again replaces its earlier line."""
    from sqlalchemy.dialects.postgresql import insert
    from app.models.field_sales import ShelfCheck
    from app.models.master import Product

    v = await _my_visit(db, user, visit_id)
    ids = {line.product_id for line in body.lines}
    if len(ids) != len(body.lines):
        raise HTTPException(422, "Each product once per shelf check.")
    known = set((await db.execute(select(Product.id).where(Product.id.in_(ids)))).scalars().all())
    if known != ids:
        raise HTTPException(422, "Unknown product in the shelf check.")
    for line in body.lines:
        facings = 0 if line.out_of_stock else line.facings
        stmt = insert(ShelfCheck).values(id=uuid.uuid4(), visit_id=v.id, product_id=line.product_id, facings=facings,
                                         out_of_stock=line.out_of_stock, shelf_price=line.shelf_price,
                                         planogram_ok=line.planogram_ok, notes=line.notes)
        await db.execute(stmt.on_conflict_do_update(
            constraint="uq_field_shelf_checks_visit_product",
            set_={"facings": facings, "out_of_stock": line.out_of_stock, "shelf_price": line.shelf_price,
                  "planogram_ok": line.planogram_ok, "notes": line.notes, "updated_at": func.now()}))
    await db.commit()
    return await shelf_of_visit(visit_id, db, user)


@router.get("/visits/{visit_id}/shelf")
async def shelf_of_visit(visit_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.field_sales import ShelfCheck
    from app.models.master import Product

    await _my_visit(db, user, visit_id)
    rows = (await db.execute(select(ShelfCheck, Product.name, Product.sku).join(Product, Product.id == ShelfCheck.product_id)
                             .where(ShelfCheck.visit_id == visit_id).order_by(Product.name))).all()
    return [{"id": str(c.id), "product_id": str(c.product_id), "product": n, "sku": k, "facings": c.facings,
             "out_of_stock": c.out_of_stock, "shelf_price": float(c.shelf_price) if c.shelf_price is not None else None,
             "planogram_ok": c.planogram_ok, "notes": c.notes, "has_photo": bool(c.photo_key)} for c, n, k in rows]


@router.post("/shelf/{check_id}/photo")
async def shelf_photo(check_id: uuid.UUID, file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                      user=Depends(get_current_user)):
    from app.models.field_sales import ShelfCheck
    c = await db.get(ShelfCheck, check_id)
    if c is None:
        raise HTTPException(404, "Shelf check not found")
    await _my_visit(db, user, c.visit_id)
    old = c.photo_key
    key = await _store(file)
    c.photo_key = key
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        _forget([key])
        raise
    if old:
        _forget([old])
    return {"ok": True}


@router.get("/shelf-report")
async def shelf_report(days: int = Query(7, ge=1, le=92), db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Supervisor: per product over the last N days — outlets checked, out-of-stock outlets, average facings,
    planogram compliance and shelf price range; plus the latest out-of-stock findings with outlet and rep."""
    from app.models.field_sales import SalesRep, ShelfCheck, VisitLog
    from app.models.master import Product
    from app.models.sales import Customer

    _perm(user, "field.supervise")
    since = date.today() - timedelta(days=days - 1)
    base = select(ShelfCheck).join(VisitLog, VisitLog.id == ShelfCheck.visit_id).where(VisitLog.visit_date >= since).subquery()
    rows = (await db.execute(select(
        Product.name, Product.sku, func.count(func.distinct(VisitLog.customer_id)),
        func.count(func.distinct(VisitLog.customer_id)).filter(base.c.out_of_stock.is_(True)),
        func.avg(base.c.facings).filter(base.c.out_of_stock.is_(False)),
        func.count().filter(base.c.planogram_ok.is_(True)), func.count(base.c.planogram_ok),
        func.min(base.c.shelf_price), func.max(base.c.shelf_price))
        .select_from(base).join(VisitLog, VisitLog.id == base.c.visit_id).join(Product, Product.id == base.c.product_id)
        .group_by(Product.name, Product.sku).order_by(Product.name))).all()
    oos = (await db.execute(select(Product.name, Customer.name, SalesRep.name, VisitLog.visit_date, base.c.id, base.c.photo_key)
                            .select_from(base).join(VisitLog, VisitLog.id == base.c.visit_id)
                            .join(Product, Product.id == base.c.product_id).join(Customer, Customer.id == VisitLog.customer_id)
                            .join(SalesRep, SalesRep.id == VisitLog.rep_id)
                            .where(base.c.out_of_stock.is_(True)).order_by(VisitLog.visit_date.desc()).limit(50))).all()
    return {
        "days": days,
        "products": [{"product": n, "sku": k, "outlets_checked": checked, "outlets_out_of_stock": oos_n,
                      "avg_facings": round(float(avgf), 1) if avgf is not None else None,
                      "planogram_compliance_pct": round(ok * 100 / assessed) if assessed else None,
                      "min_price": float(lo) if lo is not None else None, "max_price": float(hi) if hi is not None else None}
                     for n, k, checked, oos_n, avgf, ok, assessed, lo, hi in rows],
        "out_of_stock": [{"product": p, "outlet": c, "rep": r, "date": d.isoformat(), "check_id": str(i), "has_photo": bool(ph)}
                         for p, c, r, d, i, ph in oos],
    }
