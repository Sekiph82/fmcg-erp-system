"""M60.G10 staff screens of the dealer network (sales manager): tiers, dealer terms, retailer assignment and reassignment,
RRP / price floor, dealer stock and sell-out reports. The dealer's own screens are in dealer_self.py."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_permission
from app.db.session import get_db
from app.models.dealer_network import DealerOrder, DealerPriceGuide, DealerRetailerAssignment, DealerStock, DealerTier
from app.models.distribution import Distributor
from app.models.master import Product
from app.services import dealer_mpesa as dm
from app.services import dealer_network as dn

router = APIRouter()
VIEW = [Depends(require_permission("sales", "view"))]
EDIT = [Depends(require_permission("sales", "edit"))]


class TierIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=100)
    price_list_id: Optional[uuid.UUID] = None
    is_active: bool = True
    notes: Optional[str] = Field(default=None, max_length=1000)


class TierPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    price_list_id: Optional[uuid.UUID] = None
    is_active: Optional[bool] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


def _tier(t: DealerTier) -> dict:
    return {"id": str(t.id), "code": t.code, "name": t.name, "price_list_id": str(t.price_list_id) if t.price_list_id else None,
            "is_active": t.is_active, "notes": t.notes}


@router.get("/tiers", dependencies=VIEW)
async def list_tiers(db: AsyncSession = Depends(get_db)):
    return [_tier(t) for t in (await db.execute(select(DealerTier).order_by(DealerTier.code))).scalars()]


@router.post("/tiers", status_code=201, dependencies=EDIT)
async def create_tier(body: TierIn, db: AsyncSession = Depends(get_db)):
    from app.models.price_list import PLHeader
    if body.price_list_id and await db.get(PLHeader, body.price_list_id) is None:
        raise HTTPException(422, "Price list not found.")
    if (await db.execute(select(DealerTier.id).where(func.lower(DealerTier.code) == body.code.lower()))).first():
        raise HTTPException(409, "A dealer tier with this code already exists.")
    t = DealerTier(**body.model_dump())
    db.add(t)
    await db.commit()
    return _tier(t)


@router.patch("/tiers/{tier_id}", dependencies=EDIT)
async def update_tier(tier_id: uuid.UUID, body: TierPatch, db: AsyncSession = Depends(get_db)):
    from app.models.price_list import PLHeader
    t = await db.get(DealerTier, tier_id)
    if t is None:
        raise HTTPException(404, "Dealer tier not found.")
    data = body.model_dump(exclude_unset=True)
    if data.get("price_list_id") and await db.get(PLHeader, data["price_list_id"]) is None:
        raise HTTPException(422, "Price list not found.")
    for k, v in data.items():
        setattr(t, k, v)
    if "price_list_id" in data:   # dealers on this tier follow the new list
        for d in (await db.execute(select(Distributor).where(Distributor.tier_id == t.id))).scalars():
            await dn.set_dealer_terms(db, d, t.id, d.customer_id)
    await db.commit()
    return _tier(t)


class DealerIn(BaseModel):
    tier_id: Optional[uuid.UUID] = None
    customer_id: Optional[uuid.UUID] = None


@router.get("/dealers", dependencies=VIEW)
async def list_dealers(db: AsyncSession = Depends(get_db)):
    retailers = dict((await db.execute(select(DealerRetailerAssignment.distributor_id, func.count()).where(
        DealerRetailerAssignment.is_active.is_(True)).group_by(DealerRetailerAssignment.distributor_id))).all())
    open_orders = dict((await db.execute(select(DealerOrder.distributor_id, func.count()).where(
        DealerOrder.status.in_(("PENDING", "ACCEPTED"))).group_by(DealerOrder.distributor_id))).all())
    tiers = {t.id: t for t in (await db.execute(select(DealerTier))).scalars()}
    rows = (await db.execute(select(Distributor).order_by(Distributor.name))).scalars().all()
    return [{"id": str(d.id), "code": d.code, "name": d.name, "region": d.region, "territory": d.territory, "status": d.status.value,
             "tier_id": str(d.tier_id) if d.tier_id else None, "tier_name": tiers[d.tier_id].name if d.tier_id in tiers else None,
             "customer_id": str(d.customer_id) if d.customer_id else None, "retailers": retailers.get(d.id, 0),
             "open_orders": open_orders.get(d.id, 0)} for d in rows]


@router.put("/dealers/{distributor_id}", dependencies=EDIT)
async def set_dealer(distributor_id: uuid.UUID, body: DealerIn, db: AsyncSession = Depends(get_db)):
    """Tier and customer record. The credit limit and payment terms are the customer record's (finance sets them there)."""
    d = await db.get(Distributor, distributor_id)
    if d is None:
        raise HTTPException(404, "Distributor not found.")
    await dn.set_dealer_terms(db, d, body.tier_id, body.customer_id)
    await db.commit()
    return {"id": str(d.id), "tier_id": str(d.tier_id) if d.tier_id else None, "customer_id": str(d.customer_id) if d.customer_id else None}


class AssignIn(BaseModel):
    customer_id: uuid.UUID
    distributor_id: uuid.UUID
    territory: Optional[str] = Field(default=None, max_length=200)
    reason: Optional[str] = Field(default=None, max_length=300)


@router.post("/assignments", status_code=201, dependencies=EDIT)
async def assign(body: AssignIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    out = await dn.assign_retailer(db, body.customer_id, body.distributor_id, user.id, body.territory, body.reason)
    await db.commit()
    return out


@router.delete("/assignments/{customer_id}", dependencies=EDIT)
async def unassign(customer_id: uuid.UUID, reason: Optional[str] = Query(None, max_length=300), db: AsyncSession = Depends(get_db)):
    """The retailer goes back to ordering from the company."""
    done = await dn.unassign_retailer(db, customer_id, reason)
    await db.commit()
    return {"customer_id": str(customer_id), "unassigned": done}


@router.get("/assignments", dependencies=VIEW)
async def list_assignments(distributor_id: Optional[uuid.UUID] = None, customer_id: Optional[uuid.UUID] = None, history: bool = False,
                           db: AsyncSession = Depends(get_db)):
    from app.models.sales import Customer
    q = select(DealerRetailerAssignment, Customer, Distributor).join(Customer, Customer.id == DealerRetailerAssignment.customer_id) \
        .join(Distributor, Distributor.id == DealerRetailerAssignment.distributor_id)
    if distributor_id:
        q = q.where(DealerRetailerAssignment.distributor_id == distributor_id)
    if customer_id:
        q = q.where(DealerRetailerAssignment.customer_id == customer_id)
    if not history:
        q = q.where(DealerRetailerAssignment.is_active.is_(True))
    rows = (await db.execute(q.order_by(Customer.name, DealerRetailerAssignment.assigned_at.desc()).limit(500))).all()
    return [dn._assignment_out(a, c, d, changed=False) for a, c, d in rows]


@router.get("/retailers", dependencies=VIEW)
async def retailers(unassigned: bool = False, search: Optional[str] = Query(None, max_length=100), page: int = Query(1, ge=1, le=500),
                    db: AsyncSession = Depends(get_db)):
    """Customers that could be assigned (not dealers themselves), with their current dealer."""
    from app.models.sales import Customer
    dealer_customers = select(Distributor.customer_id).where(Distributor.customer_id.is_not(None))
    q = select(Customer, DealerRetailerAssignment.distributor_id).outerjoin(
        DealerRetailerAssignment, (DealerRetailerAssignment.customer_id == Customer.id) & DealerRetailerAssignment.is_active.is_(True)) \
        .where(Customer.is_active.is_(True), Customer.id.not_in(dealer_customers))
    if unassigned:
        q = q.where(DealerRetailerAssignment.id.is_(None))
    if search:
        like = f"%{search.strip()}%"
        q = q.where(or_(Customer.name.ilike(like), Customer.code.ilike(like)))
    rows = (await db.execute(q.order_by(Customer.name).offset((page - 1) * 50).limit(50))).all()
    return [{"customer_id": str(c.id), "code": c.code, "name": c.name, "region": c.region, "city": c.city,
             "distributor_id": str(d) if d else None} for c, d in rows]


@router.get("/suggest/{customer_id}", dependencies=VIEW)
async def suggest(customer_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Active dealers whose region matches the retailer's region (territory hint for the sales manager)."""
    from app.models.sales import Customer
    from app.models.distribution import DistributorStatus
    c = await db.get(Customer, customer_id)
    if c is None:
        raise HTTPException(404, "Customer not found.")
    if not c.region:
        return []
    rows = (await db.execute(select(Distributor).where(Distributor.status == DistributorStatus.ACTIVE,
                                                       func.lower(Distributor.region) == c.region.strip().lower()).order_by(Distributor.name))).scalars()
    return [{"id": str(d.id), "name": d.name, "region": d.region, "territory": d.territory} for d in rows]


class GuideIn(BaseModel):
    rrp: Optional[Decimal] = Field(default=None, ge=0)
    price_floor: Optional[Decimal] = Field(default=None, ge=0)


@router.get("/price-guides", dependencies=VIEW)
async def price_guides(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(DealerPriceGuide, Product).join(Product, Product.id == DealerPriceGuide.product_id).order_by(Product.sku))).all()
    return [{"product_id": str(p.id), "sku": p.sku, "name": p.name, "rrp": float(g.rrp) if g.rrp is not None else None,
             "price_floor": float(g.price_floor) if g.price_floor is not None else None} for g, p in rows]


@router.put("/price-guides/{product_id}", dependencies=EDIT)
async def put_price_guide(product_id: uuid.UUID, body: GuideIn, db: AsyncSession = Depends(get_db)):
    g = await dn.set_price_guide(db, product_id, body.rrp, body.price_floor)
    await db.commit()
    return {"product_id": str(product_id), "rrp": float(g.rrp) if g.rrp is not None else None,
            "price_floor": float(g.price_floor) if g.price_floor is not None else None}


@router.get("/orders", dependencies=VIEW)
async def dealer_orders(distributor_id: Optional[uuid.UUID] = None, status: Optional[str] = Query(None, max_length=20),
                        page: int = Query(1, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    from app.models.sales import Customer
    q = select(DealerOrder, Customer.name, Distributor.name).join(Customer, Customer.id == DealerOrder.customer_id) \
        .join(Distributor, Distributor.id == DealerOrder.distributor_id)
    if distributor_id:
        q = q.where(DealerOrder.distributor_id == distributor_id)
    if status:
        q = q.where(DealerOrder.status == status.upper())
    rows = (await db.execute(q.order_by(DealerOrder.created_at.desc()).offset((page - 1) * 50).limit(50))).all()
    return [{**dn.order_out(o, with_lines=False), "retailer": rn, "dealer": dname} for o, rn, dname in rows]


class StockAdjustIn(BaseModel):
    distributor_id: uuid.UUID
    product_id: uuid.UUID
    new_quantity: Decimal = Field(ge=0, le=Decimal("100000000"))
    notes: Optional[str] = Field(default=None, max_length=300)


@router.get("/stock", dependencies=VIEW)
async def dealer_stock(distributor_id: Optional[uuid.UUID] = None, search: Optional[str] = Query(None, max_length=100), db: AsyncSession = Depends(get_db)):
    return await dn.stock_rows(db, distributor_id, search)


@router.post("/stock/adjust", dependencies=EDIT)
async def adjust_dealer_stock(body: StockAdjustIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    d = await db.get(Distributor, body.distributor_id)
    if d is None:
        raise HTTPException(404, "Distributor not found.")
    st = await dn.adjust_stock(db, d, body.product_id, body.new_quantity, f"staff:{user.username}", body.notes)
    await db.commit()
    return {"on_hand": float(st.quantity_on_hand), "reserved": float(st.quantity_reserved)}


@router.get("/reports/dealer-stock", dependencies=VIEW)
async def report_dealer_stock(distributor_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db)):
    return await dn.dealer_stock_report(db, distributor_id)


@router.get("/reports/sell-out", dependencies=VIEW)
async def report_sell_out(group_by: str = Query("dealer"), date_from: Optional[date] = None, date_to: Optional[date] = None,
                          distributor_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db)):
    return await dn.sell_out(db, group_by, date_from, date_to, distributor_id)


# ── M60.G10b dealer M-Pesa: the staff side (set up a dealer's number, review what no dealer could be found for) ──

async def _dealer(db: AsyncSession, distributor_id: uuid.UUID) -> Distributor:
    d = await db.get(Distributor, distributor_id)
    if d is None:
        raise HTTPException(404, "Distributor not found.")
    return d


@router.get("/dealers/{distributor_id}/mpesa-account", dependencies=VIEW)
async def get_dealer_mpesa(distributor_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    d = await _dealer(db, distributor_id)
    return dm.account_out(await dm.get_account(db, d.id), d)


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


@router.put("/dealers/{distributor_id}/mpesa-account", dependencies=EDIT)
async def put_dealer_mpesa(distributor_id: uuid.UUID, body: MpesaAccountIn, db: AsyncSession = Depends(get_db)):
    d = await _dealer(db, distributor_id)
    acct = await dm.save_account(db, d, **body.model_dump())
    await db.commit()
    return dm.account_out(acct, d)


@router.get("/mpesa/payments", dependencies=VIEW)
async def mpesa_payments(distributor_id: Optional[uuid.UUID] = None, page: int = Query(1, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    from app.models.dealer_mpesa import DealerMpesaPayment
    q = select(DealerMpesaPayment)
    if distributor_id:
        q = q.where(DealerMpesaPayment.distributor_id == distributor_id)
    rows = (await db.execute(q.order_by(DealerMpesaPayment.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars().all()
    return [dm.payment_out(p) for p in rows]


@router.get("/mpesa/review", dependencies=VIEW)
async def mpesa_review(db: AsyncSession = Depends(get_db)):
    return await dm.review_queue(db, None)


class AssignDealerIn(BaseModel):
    distributor_id: uuid.UUID


@router.post("/mpesa/review/{payment_id}/assign-dealer", dependencies=EDIT)
async def mpesa_assign_dealer(payment_id: uuid.UUID, body: AssignDealerIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await dm.assign_to_dealer(db, payment_id, body.distributor_id, f"staff:{user.username}")
    await db.commit()
    return dm.payment_out(p)


class ResolveIn(BaseModel):
    note: str = Field(min_length=3, max_length=200)


@router.post("/mpesa/review/{payment_id}/resolve", dependencies=EDIT)
async def mpesa_resolve(payment_id: uuid.UUID, body: ResolveIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await dm.resolve(db, payment_id, None, body.note, f"staff:{user.username}")
    await db.commit()
    return dm.payment_out(p)
