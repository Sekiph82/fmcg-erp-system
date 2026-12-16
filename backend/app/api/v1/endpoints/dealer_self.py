"""M60.G10 the dealer's own screens (POVU CONNECT and the partner portal): inbox of its retailers' orders, accept / reject / deliver,
its own stock, its own retail price list, receipt of goods bought from the company.

Signed in as a portal user whose account is linked to a distributor. Every query is scoped to that distributor, and the retailers it
may see are only the ones assigned to it (territory isolation); another dealer's order is a 404.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import external_auth as ext
from app.db.session import get_db
from app.models.dealer_network import DealerOrder, DealerRetailerAssignment, DealerRetailPrice
from app.models.distribution import Distributor, DistributorStatus
from app.models.master import Product
from app.models.portal import PortalUser, PortalUserRole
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
    return [{"customer_id": str(c.id), "name": c.name, "phone": c.phone, "city": c.city, "territory": a.territory} for c, a in rows]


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
