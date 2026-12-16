"""M60.G10 the dealer's own screens (POVU CONNECT and the partner portal): inbox of its retailers' orders, accept / reject / deliver,
its own stock, its own retail price list, receipt of goods bought from the company.

Signed in as a portal user whose account is linked to a distributor. Every query is scoped to that distributor, and the retailers it
may see are only the ones assigned to it (territory isolation); another dealer's order is a 404.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import external_auth as ext
from app.core.callback_security import verify_mpesa_callback
from app.db.session import get_db
from app.models.dealer_network import DealerOrder, DealerRetailerAssignment, DealerRetailPrice
from app.models.distribution import Distributor, DistributorStatus
from app.models.master import Product
from app.models.portal import PortalUser, PortalUserRole
from app.services import dealer_mpesa as dm
from app.services import dealer_network as dn

public = APIRouter()   # the external-realm loader expects it; the dealer has no sign-in routes of its own (portal sign-in is used)
router = APIRouter()
MANAGE_ROLES = {PortalUserRole.OWNER, PortalUserRole.BUYER}


async def dealer_of(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)) -> Distributor:
    try:
        did = uuid.UUID(user.account.linked_distributor_id) if user.account.linked_distributor_id else None
    except ValueError:
        did = None
    dist = await db.get(Distributor, did) if did else None
    if dist is None or dist.status != DistributorStatus.ACTIVE:
        raise HTTPException(403, "This account is not an active dealer.")
    return dist


def can_manage(user: PortalUser) -> None:
    if user.role_type not in MANAGE_ROLES:
        raise HTTPException(403, "Your portal role cannot change dealer data.")


def _by(user: PortalUser) -> str:
    return f"{user.full_name} ({user.email})"[:200]


@router.get("/me")
async def me(dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    from app.models.dealer_network import DealerTier
    tier = await db.get(DealerTier, dist.tier_id) if dist.tier_id else None
    n = (await db.execute(select(func.count()).select_from(DealerRetailerAssignment).where(
        DealerRetailerAssignment.distributor_id == dist.id, DealerRetailerAssignment.is_active.is_(True)))).scalar_one()
    pending = (await db.execute(select(func.count()).select_from(DealerOrder).where(
        DealerOrder.distributor_id == dist.id, DealerOrder.status == "PENDING"))).scalar_one()
    return {"id": str(dist.id), "name": dist.name, "region": dist.region, "territory": dist.territory, "tier": tier.name if tier else None,
            "retailers": n, "pending_orders": pending}


@router.get("/retailers")
async def my_retailers(dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    from app.models.sales import Customer
    rows = (await db.execute(select(Customer, DealerRetailerAssignment).join(DealerRetailerAssignment, DealerRetailerAssignment.customer_id == Customer.id)
                             .where(DealerRetailerAssignment.distributor_id == dist.id, DealerRetailerAssignment.is_active.is_(True))
                             .order_by(Customer.name))).all()
    return [{"customer_id": str(c.id), "name": c.name, "phone": c.phone, "city": c.city, "territory": a.territory,
             "lat": float(c.gps_lat) if c.gps_lat is not None else None, "lng": float(c.gps_lng) if c.gps_lng is not None else None} for c, a in rows]


# ── orders from my retailers ─────────────────────────────────────────────────

@router.get("/orders")
async def inbox(status: Optional[str] = Query(None, max_length=20), page: int = Query(1, ge=1, le=500),
                dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    from app.models.sales import Customer
    q = select(DealerOrder, Customer.name).join(Customer, Customer.id == DealerOrder.customer_id).where(DealerOrder.distributor_id == dist.id)
    if status:
        q = q.where(DealerOrder.status == status.upper())
    rows = (await db.execute(q.order_by(DealerOrder.created_at.desc()).offset((page - 1) * 50).limit(50))).all()
    return [{**dn.order_out(o, with_lines=False), "retailer": name} for o, name in rows]


async def _detail(db: AsyncSession, dist: Distributor, order_id: uuid.UUID) -> dict:
    from app.models.sales import Customer
    o = (await db.execute(select(DealerOrder).where(DealerOrder.id == order_id, DealerOrder.distributor_id == dist.id))).scalar_one_or_none()
    if o is None:
        raise HTTPException(404, "Order not found.")
    await db.refresh(o, ["lines"])
    c = await db.get(Customer, o.customer_id)
    names = await dn.product_names(db, [l.product_id for l in o.lines])
    stock = {r["product_id"]: r for r in await dn.stock_rows(db, dist.id)}
    out = dn.order_out(o, names)
    out.update(retailer=c.name, retailer_phone=c.phone, delivery_address=c.delivery_address or c.address)
    from app.models.dealer_mpesa import DealerMpesaPayment
    out["payments"] = [dm.payment_out(p) for p in (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.order_id == o.id)
                                                                      .order_by(DealerMpesaPayment.created_at.desc()).limit(20))).scalars()]
    for l in out["lines"]:
        s = stock.get(l["product_id"])
        l["available"] = s["available"] if s else 0.0
    return out


@router.get("/orders/{order_id}")
async def order_detail(order_id: uuid.UUID, dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    return await _detail(db, dist, order_id)


@router.post("/orders/{order_id}/accept")
async def accept(order_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    can_manage(user)
    await dn.accept(db, dist, order_id)
    await db.commit()
    return await _detail(db, dist, order_id)


class RejectIn(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=300)


@router.post("/orders/{order_id}/reject")
async def reject(order_id: uuid.UUID, body: RejectIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                 db: AsyncSession = Depends(get_db)):
    can_manage(user)
    await dn.reject(db, dist, order_id, body.reason)
    await db.commit()
    return await _detail(db, dist, order_id)


class DeliverIn(BaseModel):
    delivered: Optional[Dict[uuid.UUID, Decimal]] = None   # order line id -> quantity, for a short delivery; none = everything


@router.post("/orders/{order_id}/deliver")
async def deliver(order_id: uuid.UUID, body: DeliverIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                  db: AsyncSession = Depends(get_db)):
    can_manage(user)
    await dn.deliver(db, dist, order_id, body.delivered, _by(user))
    await db.commit()
    return await _detail(db, dist, order_id)


# ── stock ────────────────────────────────────────────────────────────────────

@router.get("/stock")
async def stock(search: Optional[str] = Query(None, max_length=100), dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    return await dn.stock_rows(db, dist.id, search)


class StockIn(BaseModel):
    product_id: uuid.UUID
    new_quantity: Decimal = Field(ge=0, le=Decimal("100000000"))
    notes: Optional[str] = Field(default=None, max_length=300)


@router.post("/stock/adjust")
async def adjust(body: StockIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    can_manage(user)
    st = await dn.adjust_stock(db, dist, body.product_id, body.new_quantity, _by(user), body.notes)
    await db.commit()
    return {"product_id": str(body.product_id), "on_hand": float(st.quantity_on_hand), "reserved": float(st.quantity_reserved)}


@router.get("/purchases")
async def purchases(dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    """My orders to the company that are on their way or delivered, so the goods can be booked into my stock."""
    from app.models.dealer_network import DealerStockMovement
    from app.models.sales import SalesOrder, SOStatus
    rows = (await db.execute(select(SalesOrder).where(SalesOrder.distributor_id == dist.id,
                                                      SalesOrder.status.in_((SOStatus.SHIPPED, SOStatus.INVOICED)))
                             .order_by(SalesOrder.created_at.desc()).limit(50))).scalars().all()
    got = {r for (r,) in (await db.execute(select(DealerStockMovement.reference).where(
        DealerStockMovement.distributor_id == dist.id, DealerStockMovement.movement_type == "RECEIPT"))).all()}
    return [{"id": str(s.id), "order_no": s.order_no, "status": s.status.value, "received": s.order_no in got} for s in rows]


@router.post("/purchases/{so_id}/receive")
async def receive(so_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    can_manage(user)
    out = await dn.receive_company_order(db, dist, so_id, _by(user))
    await db.commit()
    return out


# ── my retail price list ─────────────────────────────────────────────────────

@router.get("/prices")
async def prices(search: Optional[str] = Query(None, max_length=100), page: int = Query(1, ge=1, le=500),
                 dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    """Active products with my price (if set), the company's RRP and minimum retail price. Unpriced products are listed too so I can price them."""
    q = select(Product).where(Product.is_active.is_(True))
    if search:
        like = f"%{search.strip()}%"
        q = q.where(Product.name.ilike(like) | Product.sku.ilike(like))
    prods = (await db.execute(q.order_by(Product.name).offset((page - 1) * 50).limit(51))).scalars().all()
    more, prods = len(prods) > 50, prods[:50]
    mine = {r.product_id: r for r in (await db.execute(select(DealerRetailPrice).where(
        DealerRetailPrice.distributor_id == dist.id, DealerRetailPrice.product_id.in_([p.id for p in prods])))).scalars()}
    guides = await dn.guides_for(db, [p.id for p in prods])
    items = []
    for p in prods:
        m, g = mine.get(p.id), guides.get(p.id)
        items.append({"product_id": str(p.id), "sku": p.sku, "name": p.name, "uom": p.uom.value,
                      "price": float(m.price) if m and m.is_active else None,
                      "rrp": float(g.rrp) if g and g.rrp is not None else None,
                      "price_floor": float(g.price_floor) if g and g.price_floor is not None else None,
                      "above_rrp": bool(m and m.is_active and g and g.rrp is not None and m.price > g.rrp)})
    return {"page": page, "has_more": more, "items": items}


class PriceIn(BaseModel):
    price: Decimal = Field(gt=0, le=Decimal("100000000"))


@router.put("/prices/{product_id}")
async def put_price(product_id: uuid.UUID, body: PriceIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                    db: AsyncSession = Depends(get_db)):
    can_manage(user)
    row = await dn.set_retail_price(db, dist, product_id, body.price)
    await db.commit()
    return {"product_id": str(product_id), "price": float(row.price)}


@router.delete("/prices/{product_id}")
async def delete_price(product_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                       db: AsyncSession = Depends(get_db)):
    can_manage(user)
    removed = await dn.remove_retail_price(db, dist, product_id)
    await db.commit()
    return {"product_id": str(product_id), "removed": removed}


# ── M-Pesa: the dealer's own number, payments in, review queue, statement ────

def _mpesa_out(acct, dist: Distributor) -> dict:
    return dm.account_out(acct, dist)


@router.get("/mpesa-account")
async def get_mpesa_account(dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    return _mpesa_out(await dm.get_account(db, dist.id), dist)


class MpesaAccountIn(BaseModel):
    kind: str = Field(pattern=r"^(till|paybill)$")
    shortcode: str = Field(min_length=5, max_length=8)
    till_number: Optional[str] = Field(default=None, max_length=8)
    account_rule: str = Field(default="order_code", pattern=r"^(order_code|retailer_code)$")
    environment: str = Field(default="sandbox", pattern=r"^(sandbox|production)$")
    consumer_key: Optional[str] = Field(default=None, max_length=500)
    consumer_secret: Optional[str] = Field(default=None, max_length=500)
    passkey: Optional[str] = Field(default=None, max_length=500)
    is_active: bool = True
    rotate_token: bool = False


@router.put("/mpesa-account")
async def put_mpesa_account(body: MpesaAccountIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                            db: AsyncSession = Depends(get_db)):
    can_manage(user)
    acct = await dm.save_account(db, dist, **body.model_dump())
    await db.commit()
    return _mpesa_out(acct, dist)


@router.post("/mpesa-account/register-c2b")
async def register_c2b(user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    can_manage(user)
    out = await dm.register_c2b_urls(db, dist)
    await db.commit()
    return out


class RequestPaymentIn(BaseModel):
    amount: Optional[int] = Field(default=None, ge=1, le=10_000_000)
    phone: Optional[str] = Field(default=None, max_length=30)


@router.post("/orders/{order_id}/request-payment", status_code=201)
async def request_payment(order_id: uuid.UUID, body: RequestPaymentIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                          db: AsyncSession = Depends(get_db)):
    """The dealer asks the retailer to pay the open amount of an accepted order: an M-Pesa prompt to the retailer's phone, paid into the dealer's number."""
    from app.models.sales import Customer
    can_manage(user)
    order = (await db.execute(select(DealerOrder).where(DealerOrder.id == order_id, DealerOrder.distributor_id == dist.id))).scalar_one_or_none()
    if order is None:
        raise HTTPException(404, "Order not found.")
    phone = body.phone or (await db.get(Customer, order.customer_id)).phone
    if not phone:
        raise HTTPException(422, "No phone number is registered for this retailer.")
    pay = await dm.request_payment(db, dist, order, phone, body.amount, _by(user))
    await db.commit()
    return dm.payment_out(pay)


@router.get("/payments")
async def payments(status: Optional[str] = Query(None, max_length=12), page: int = Query(1, ge=1, le=500), dist: Distributor = Depends(dealer_of),
                   db: AsyncSession = Depends(get_db)):
    from app.models.dealer_mpesa import DealerMpesaPayment
    q = select(DealerMpesaPayment).where(DealerMpesaPayment.distributor_id == dist.id)
    if status:
        q = q.where(DealerMpesaPayment.status == status.upper())
    rows = (await db.execute(q.order_by(DealerMpesaPayment.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars().all()
    return [dm.payment_out(p) for p in rows]


@router.get("/payments/review")
async def payments_review(dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    return await dm.review_queue(db, dist.id)


@router.post("/payments/{payment_id}/status")
async def payment_status(payment_id: uuid.UUID, dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    """Ask M-Pesa about a prompt that has not been answered (the phone was off, the answer was lost)."""
    p = await dm.query_status(db, dist, payment_id)
    await db.commit()
    return dm.payment_out(p)


class AssignIn(BaseModel):
    order_id: uuid.UUID


@router.post("/payments/{payment_id}/assign")
async def assign_payment(payment_id: uuid.UUID, body: AssignIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                         db: AsyncSession = Depends(get_db)):
    can_manage(user)
    p = await dm.assign_to_order(db, dist, payment_id, body.order_id, _by(user))
    await db.commit()
    return dm.payment_out(p)


class ResolveIn(BaseModel):
    note: str = Field(min_length=3, max_length=200)


@router.post("/payments/{payment_id}/resolve")
async def resolve_payment(payment_id: uuid.UUID, body: ResolveIn, user: PortalUser = Depends(ext.get_portal_user), dist: Distributor = Depends(dealer_of),
                          db: AsyncSession = Depends(get_db)):
    can_manage(user)
    p = await dm.resolve(db, payment_id, dist.id, body.note, _by(user))
    await db.commit()
    return dm.payment_out(p)


@router.get("/statement")
async def statement(dist: Distributor = Depends(dealer_of), db: AsyncSession = Depends(get_db)):
    """Receipts from retailers (with the M-Pesa receipt numbers), payments to the company by Paybill and the invoices still open."""
    return await dm.statement(db, dist)


# ── Safaricom's callbacks (no session: the secret address is the credential; the company is found from it) ──

async def _body(request: Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def _account(db: AsyncSession, token: str):
    acct = await dm.account_by_token(db, token)
    if acct is None or not acct.is_active:
        raise HTTPException(404, "Not found.")
    return acct


@public.post("/mpesa/stk-callback/{token}")
async def stk_callback(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    out = await dm.handle_stk_callback(db, await _account(db, token), await _body(request))
    await db.commit()
    return out


@public.post("/mpesa/c2b/{token}/validation")
async def c2b_validation(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await dm.c2b_validation(db, await _account(db, token), await _body(request))


@public.post("/mpesa/c2b/{token}/confirmation")
async def c2b_confirmation(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    out = await dm.handle_c2b(db, await _account(db, token), await _body(request))
    await db.commit()
    return out


@public.post("/mpesa/company-c2b/confirmation", dependencies=[Depends(verify_mpesa_callback)])
async def company_c2b_confirmation(request: Request, db: AsyncSession = Depends(get_db)):
    """The company's own Paybill: a dealer pays with its dealer code as the account number."""
    out = await dm.company_c2b(db, await _body(request))
    await db.commit()
    return out


@public.post("/mpesa/company-c2b/validation", dependencies=[Depends(verify_mpesa_callback)])
async def company_c2b_validation(request: Request, db: AsyncSession = Depends(get_db)):
    return dm.ACK
