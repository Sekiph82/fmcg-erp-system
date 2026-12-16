"""M60.G10 dealer network domain rules (see app/models/dealer_network.py for the model).

Reuses the existing engines: the dealer's wholesale price is the price-list engine (a tier's price list is assigned to the dealer),
its credit check is the sales credit check on the dealer's customer record, retailer pricing/ordering mirrors the portal order flow.
What is new is only what the company ledger must not hold: the dealer's own stock, retail prices and sales to its retailers.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dealer_network import (DealerOrder, DealerOrderLine, DealerPriceGuide, DealerRetailerAssignment, DealerRetailPrice,
                                       DealerStock, DealerStockMovement, DealerTier)
from app.models.distribution import Distributor, DistributorStatus
from app.models.master import Product

TIER_NOTE = "dealer-tier:"
ZERO = Decimal("0")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _q3(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.001"))


def refresh_payment_status(order: DealerOrder) -> None:
    """UNPAID / PARTIAL / PAID / OVERPAID from what M-Pesa has paid against the order total (a short delivery lowers the total)."""
    paid, total, tol = Decimal(order.paid_amount or 0), Decimal(order.total or 0), Decimal("0.005")
    order.payment_status = "UNPAID" if paid <= 0 else "OVERPAID" if paid > total + tol else "PAID" if paid >= total - tol else "PARTIAL"


# ── tier and wholesale terms ─────────────────────────────────────────────────

async def set_dealer_terms(db: AsyncSession, dist: Distributor, tier_id: Optional[uuid.UUID], customer_id: Optional[uuid.UUID]) -> Distributor:
    """Tier (wholesale price list) and the customer record the dealer buys under. The price list is assigned to the dealer in the
    price-list engine, so company orders of this dealer resolve their tier price like any other assigned list."""
    from app.models.price_list import PLAssignment
    from app.models.sales import Customer

    if tier_id is not None:
        tier = await db.get(DealerTier, tier_id)
        if tier is None or not tier.is_active:
            raise HTTPException(422, "Unknown or inactive dealer tier.")
    else:
        tier = None
    if customer_id is not None:
        if await db.get(Customer, customer_id) is None:
            raise HTTPException(422, "Unknown customer.")
        clash = (await db.execute(select(Distributor.id).where(Distributor.customer_id == customer_id, Distributor.id != dist.id))).first()
        if clash:
            raise HTTPException(409, "That customer record already belongs to another dealer.")
        retailer = (await db.execute(select(DealerRetailerAssignment.id).where(
            DealerRetailerAssignment.customer_id == customer_id, DealerRetailerAssignment.is_active.is_(True)))).first()
        if retailer:
            raise HTTPException(409, "That customer is a retailer served by a dealer; a dealer needs its own customer record.")
    dist.tier_id, dist.customer_id = tier_id, customer_id
    await db.execute(update(PLAssignment).where(PLAssignment.distributor_id == dist.id, PLAssignment.active_flag.is_(True),
                                                PLAssignment.notes.like(f"{TIER_NOTE}%")).values(active_flag=False))
    if tier is not None and tier.price_list_id is not None:
        db.add(PLAssignment(header_id=tier.price_list_id, distributor_id=dist.id, valid_from=date.today(), priority_rank=10,
                            active_flag=True, notes=f"{TIER_NOTE}{tier.id}"))
    await db.flush()
    return dist


# ── retailer assignment ──────────────────────────────────────────────────────

async def assigned_dealer(db: AsyncSession, customer_id: uuid.UUID) -> Optional[Distributor]:
    """The active dealer of a retailer; none (or a dealer that is no longer ACTIVE) means the retailer orders from the company."""
    row = (await db.execute(select(Distributor).join(DealerRetailerAssignment, DealerRetailerAssignment.distributor_id == Distributor.id)
                            .where(DealerRetailerAssignment.customer_id == customer_id, DealerRetailerAssignment.is_active.is_(True),
                                   Distributor.status == DistributorStatus.ACTIVE))).scalar_one_or_none()
    return row


async def assign_retailer(db: AsyncSession, customer_id: uuid.UUID, distributor_id: uuid.UUID, by_user_id, territory: Optional[str] = None,
                          reason: Optional[str] = None) -> dict:
    """Assign (or reassign) a retailer to exactly one dealer. Open dealer orders stay with the dealer that accepted them."""
    from app.models.sales import Customer

    cust = await db.get(Customer, customer_id)
    dist = await db.get(Distributor, distributor_id)
    if cust is None or dist is None:
        raise HTTPException(404, "Retailer or dealer not found.")
    if dist.status != DistributorStatus.ACTIVE:
        raise HTTPException(409, "The dealer is not active.")
    if (await db.execute(select(Distributor.id).where(Distributor.customer_id == customer_id))).first():
        raise HTTPException(422, "A dealer's own customer record cannot be assigned as a retailer.")
    current = (await db.execute(select(DealerRetailerAssignment).where(
        DealerRetailerAssignment.customer_id == customer_id, DealerRetailerAssignment.is_active.is_(True)).with_for_update())).scalar_one_or_none()
    if current is not None and current.distributor_id == distributor_id:
        if territory is not None:
            current.territory = territory
        return _assignment_out(current, cust, dist, changed=False)
    now = _now()
    if current is not None:
        current.is_active, current.ended_at = False, now
        await db.flush()
    row = DealerRetailerAssignment(customer_id=customer_id, distributor_id=distributor_id, territory=territory, is_active=True,
                                   assigned_by_id=by_user_id, assigned_at=now, reason=reason)
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if "uq_dealer_assignment_active_retailer" not in str(exc.orig):
            raise
        # a concurrent assignment of the same retailer won
        raise HTTPException(409, "This retailer was just assigned by someone else; reload and try again.")
    return _assignment_out(row, cust, dist, changed=True)


async def unassign_retailer(db: AsyncSession, customer_id: uuid.UUID, reason: Optional[str] = None) -> bool:
    row = (await db.execute(select(DealerRetailerAssignment).where(
        DealerRetailerAssignment.customer_id == customer_id, DealerRetailerAssignment.is_active.is_(True)).with_for_update())).scalar_one_or_none()
    if row is None:
        return False
    row.is_active, row.ended_at, row.reason = False, _now(), reason or row.reason
    await db.flush()
    return True


def _assignment_out(row, cust, dist, changed: bool) -> dict:
    mismatch = bool(cust.region and dist.region and cust.region.strip().lower() != dist.region.strip().lower())
    return {"id": str(row.id), "customer_id": str(cust.id), "customer_name": cust.name, "customer_region": cust.region,
            "distributor_id": str(dist.id), "distributor_name": dist.name, "distributor_region": dist.region,
            "territory": row.territory, "is_active": row.is_active, "assigned_at": row.assigned_at.isoformat(),
            "ended_at": row.ended_at.isoformat() if row.ended_at else None, "reason": row.reason,
            "territory_mismatch": mismatch, "changed": changed}


# ── dealer retail prices (RRP and floor) ─────────────────────────────────────

async def set_price_guide(db: AsyncSession, product_id: uuid.UUID, rrp: Optional[Decimal], price_floor: Optional[Decimal]) -> DealerPriceGuide:
    if await db.get(Product, product_id) is None:
        raise HTTPException(404, "Product not found.")
    if rrp is not None and price_floor is not None and price_floor > rrp:
        raise HTTPException(422, "The price floor cannot be above the recommended retail price.")
    g = (await db.execute(select(DealerPriceGuide).where(DealerPriceGuide.product_id == product_id).with_for_update())).scalar_one_or_none()
    if g is None:
        g = DealerPriceGuide(product_id=product_id)
        db.add(g)
    g.rrp, g.price_floor = rrp, price_floor
    await db.flush()
    return g


async def guides_for(db: AsyncSession, product_ids) -> dict:
    ids = list(product_ids)
    if not ids:
        return {}
    return {g.product_id: g for g in (await db.execute(select(DealerPriceGuide).where(DealerPriceGuide.product_id.in_(ids)))).scalars()}


async def set_retail_price(db: AsyncSession, dist: Distributor, product_id: uuid.UUID, price: Decimal) -> DealerRetailPrice:
    """The dealer's price for its retailers. Below the company's optional floor is refused; above the RRP is allowed and flagged."""
    product = await db.get(Product, product_id)
    if product is None or not product.is_active:
        raise HTTPException(404, "Product not found.")
    if price <= 0:
        raise HTTPException(422, "The price must be above zero.")
    g = (await guides_for(db, [product_id])).get(product_id)
    if g is not None and g.price_floor is not None and price < g.price_floor:
        raise HTTPException(422, f"{product.name}: the price cannot be below the minimum retail price of {g.price_floor:.2f}.")
    row = (await db.execute(select(DealerRetailPrice).where(DealerRetailPrice.distributor_id == dist.id,
                                                            DealerRetailPrice.product_id == product_id).with_for_update())).scalar_one_or_none()
    if row is None:
        row = DealerRetailPrice(distributor_id=dist.id, product_id=product_id, price=price, is_active=True)
        db.add(row)
    else:
        row.price, row.is_active = price, True
    await db.flush()
    return row


async def remove_retail_price(db: AsyncSession, dist: Distributor, product_id: uuid.UUID) -> bool:
    row = (await db.execute(select(DealerRetailPrice).where(DealerRetailPrice.distributor_id == dist.id,
                                                            DealerRetailPrice.product_id == product_id))).scalar_one_or_none()
    if row is None or not row.is_active:
        return False
    row.is_active = False
    await db.flush()
    return True


# ── dealer stock ─────────────────────────────────────────────────────────────

async def _lock_stock(db: AsyncSession, dist_id: uuid.UUID, product_id: uuid.UUID) -> DealerStock:
    await db.execute(insert(DealerStock).values(id=uuid.uuid4(), distributor_id=dist_id, product_id=product_id, quantity_on_hand=0,
                                                quantity_reserved=0).on_conflict_do_nothing(constraint="uq_dealer_stock"))
    return (await db.execute(select(DealerStock).where(DealerStock.distributor_id == dist_id, DealerStock.product_id == product_id)
                             .with_for_update().execution_options(populate_existing=True))).scalar_one()


async def _record(db, dist_id, product_id, kind, qty: Decimal, reference=None, ref_key=None, order_id=None, notes=None, by=None) -> bool:
    """Append a stock movement; False (and nothing else to do) when this ref_key already happened."""
    res = await db.execute(insert(DealerStockMovement).values(
        id=uuid.uuid4(), distributor_id=dist_id, product_id=product_id, movement_type=kind, quantity=qty, reference=reference, ref_key=ref_key,
        dealer_order_id=order_id, notes=(notes or None) and notes[:300], created_by=by).on_conflict_do_nothing(constraint="uq_dealer_stock_movement_ref"))
    return res.rowcount == 1


async def adjust_stock(db: AsyncSession, dist: Distributor, product_id: uuid.UUID, new_quantity: Decimal, by: str, notes: Optional[str] = None) -> DealerStock:
    """Stock-take: set the on-hand quantity (never below what is reserved for accepted orders)."""
    if await db.get(Product, product_id) is None:
        raise HTTPException(404, "Product not found.")
    new_quantity = _q3(new_quantity)
    if new_quantity < 0:
        raise HTTPException(422, "Stock cannot be negative.")
    st = await _lock_stock(db, dist.id, product_id)
    if new_quantity < st.quantity_reserved:
        reserved = st.quantity_reserved
        raise HTTPException(409, f"{reserved} are reserved for accepted orders; deliver or release those first.")
    delta = new_quantity - st.quantity_on_hand
    if delta != 0:
        await _record(db, dist.id, product_id, "ADJUSTMENT", delta, notes=notes, by=by)
        st.quantity_on_hand = new_quantity
    await db.flush()
    return st


async def receive_company_order(db: AsyncSession, dist: Distributor, so_id: uuid.UUID, by: str) -> dict:
    """Goods the company shipped to this dealer enter the dealer's stock once per order line (a repeat does nothing)."""
    from app.models.sales import SalesOrder, SOStatus

    so = (await db.execute(select(SalesOrder).where(SalesOrder.id == so_id, SalesOrder.distributor_id == dist.id))).scalar_one_or_none()
    if so is None:
        raise HTTPException(404, "Order not found.")
    if so.status not in (SOStatus.SHIPPED, SOStatus.INVOICED):
        raise HTTPException(409, "This order has not been shipped yet.")
    await db.refresh(so, ["lines"])
    received, already = [], 0
    for line in sorted(so.lines, key=lambda l: str(l.product_id)):
        qty = _q3(line.shipped_quantity or 0)
        if qty <= 0:
            continue
        st = await _lock_stock(db, dist.id, line.product_id)
        if await _record(db, dist.id, line.product_id, "RECEIPT", qty, reference=so.order_no, ref_key=f"so:{so.id}:{line.id}", by=by):
            st.quantity_on_hand += qty
            received.append({"product_id": str(line.product_id), "quantity": float(qty)})
        else:
            already += 1
    await db.flush()
    return {"order_no": so.order_no, "received": received, "already_received_lines": already}


async def stock_rows(db: AsyncSession, dist_id: Optional[uuid.UUID] = None, search: Optional[str] = None) -> list[dict]:
    q = select(DealerStock, Product, Distributor).join(Product, Product.id == DealerStock.product_id) \
        .join(Distributor, Distributor.id == DealerStock.distributor_id)
    if dist_id:
        q = q.where(DealerStock.distributor_id == dist_id)
    if search:
        like = f"%{search.strip()}%"
        q = q.where(Product.name.ilike(like) | Product.sku.ilike(like))
    rows = (await db.execute(q.order_by(Distributor.name, Product.sku))).all()
    return [{"distributor_id": str(d.id), "distributor_name": d.name, "product_id": str(p.id), "sku": p.sku, "name": p.name,
             "on_hand": float(s.quantity_on_hand), "reserved": float(s.quantity_reserved),
             "available": float(s.quantity_on_hand - s.quantity_reserved)} for s, p, d in rows]


# ── retailer ordering ────────────────────────────────────────────────────────

async def dealer_catalog(db: AsyncSession, dist: Distributor, search: Optional[str], page: int, page_size: int = 50) -> tuple[list[dict], bool]:
    q = (select(DealerRetailPrice, Product).join(Product, Product.id == DealerRetailPrice.product_id)
         .where(DealerRetailPrice.distributor_id == dist.id, DealerRetailPrice.is_active.is_(True), Product.is_active.is_(True)))
    if search:
        like = f"%{search.strip()}%"
        q = q.where(Product.name.ilike(like) | Product.sku.ilike(like))
    rows = (await db.execute(q.order_by(Product.name).offset((page - 1) * page_size).limit(page_size + 1))).all()
    more = len(rows) > page_size
    rows = rows[:page_size]
    stock = {s.product_id: s for s in (await db.execute(select(DealerStock).where(
        DealerStock.distributor_id == dist.id, DealerStock.product_id.in_([p.id for _, p in rows])))).scalars()} if rows else {}
    items = []
    for price, p in rows:
        s = stock.get(p.id)
        free = (s.quantity_on_hand - s.quantity_reserved) if s else ZERO
        items.append({"product_id": str(p.id), "sku": p.sku, "name": p.name, "uom": p.uom.value, "units_per_carton": p.units_per_carton,
                      "price": price.price, "availability": "in_stock" if free > 0 else "on_backorder", "next_supply_date": None})
    return items, more


async def price_lines(db: AsyncSession, dist: Distributor, lines) -> list[tuple[Product, Decimal, Decimal]]:
    """(product, quantity, dealer price) for each requested line; 422 for a product this dealer does not price."""
    if len({l.product_id for l in lines}) != len(lines):
        raise HTTPException(422, "Each product may appear only once in an order.")
    out = []
    for l in lines:
        p = await db.get(Product, l.product_id)
        if p is None or not p.is_active:
            raise HTTPException(422, "A product in the order is not available.")
        row = (await db.execute(select(DealerRetailPrice).where(DealerRetailPrice.distributor_id == dist.id, DealerRetailPrice.product_id == p.id,
                                                                DealerRetailPrice.is_active.is_(True)))).scalar_one_or_none()
        if row is None:
            product_name = p.name
            raise HTTPException(422, f"{product_name} is not sold by your dealer.")
        out.append((p, Decimal(str(l.quantity)), row.price))
    return out


async def place_order(db: AsyncSession, dist: Distributor, customer, priced, *, client_ref: str, delivery_date: date, payment_method: str,
                      notes: Optional[str], placed_by: str) -> tuple[DealerOrder, bool]:
    """A retailer's order to its dealer, once per client_ref. Returns (order, duplicate)."""
    existing = (await db.execute(select(DealerOrder).where(DealerOrder.customer_id == customer.id, DealerOrder.client_ref == client_ref))).scalar_one_or_none()
    if existing is not None:
        return existing, True
    total = sum((q * pr for _, q, pr in priced), ZERO).quantize(Decimal("0.01"))
    order = DealerOrder(order_no=f"DLR-{date.today():%y%m%d}-{secrets.token_hex(4).upper()}", distributor_id=dist.id, customer_id=customer.id,
                        client_ref=client_ref, status="PENDING", order_date=date.today(), requested_delivery_date=delivery_date,
                        currency=customer.currency, payment_method=payment_method, total=total, notes=notes, placed_by_name=placed_by,
                        pay_code=secrets.token_hex(4).upper(), paid_amount=ZERO, payment_status="UNPAID")
    db.add(order)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = (await db.execute(select(DealerOrder).where(DealerOrder.customer_id == customer.id, DealerOrder.client_ref == client_ref))).scalar_one_or_none()
        if existing is None:
            raise HTTPException(409, "The order could not be saved; please submit it again.")
        return existing, True
    db.add_all([DealerOrderLine(order_id=order.id, line_no=n, product_id=p.id, quantity=q, unit_price=pr)
                for n, (p, q, pr) in enumerate(priced, start=1)])
    await db.flush()
    return order, False


async def _locked(db: AsyncSession, order_id: uuid.UUID, dist_id: Optional[uuid.UUID] = None, customer_id: Optional[uuid.UUID] = None) -> DealerOrder:
    q = select(DealerOrder).where(DealerOrder.id == order_id)
    if dist_id is not None:
        q = q.where(DealerOrder.distributor_id == dist_id)
    if customer_id is not None:
        q = q.where(DealerOrder.customer_id == customer_id)
    order = (await db.execute(q.with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if order is None:
        raise HTTPException(404, "Order not found.")
    await db.refresh(order, ["lines"])
    return order


async def accept(db: AsyncSession, dist: Distributor, order_id: uuid.UUID) -> DealerOrder:
    """Reserve the dealer's own stock for every line; one short line means the dealer cannot accept (it may reject)."""
    order = await _locked(db, order_id, dist_id=dist.id)
    if order.status == "ACCEPTED":
        return order
    if order.status != "PENDING":
        raise HTTPException(409, f"The order is {order.status.lower()}.")
    locked = {}
    for line in sorted(order.lines, key=lambda l: str(l.product_id)):   # same lock order everywhere: no deadlock between two accepts
        locked[line.id] = await _lock_stock(db, dist.id, line.product_id)
    for line in order.lines:
        st = locked[line.id]
        if st.quantity_on_hand - st.quantity_reserved < line.quantity:
            product_name = (await db.get(Product, line.product_id)).name
            available, ordered = st.quantity_on_hand - st.quantity_reserved, line.quantity
            raise HTTPException(409, f"Not enough stock of {product_name}: {available} available, {ordered} ordered.")
    for line in order.lines:
        locked[line.id].quantity_reserved += line.quantity
        line.reserved_quantity = line.quantity
    order.status, order.decided_at = "ACCEPTED", _now()
    await db.flush()
    return order


async def _release(db, dist_id, order) -> None:
    for line in sorted(order.lines, key=lambda l: str(l.product_id)):
        if line.reserved_quantity > 0:
            st = await _lock_stock(db, dist_id, line.product_id)
            st.quantity_reserved -= line.reserved_quantity
            line.reserved_quantity = ZERO


async def reject(db: AsyncSession, dist: Distributor, order_id: uuid.UUID, reason: Optional[str]) -> DealerOrder:
    """Dealer refuses a new order, or withdraws one it accepted (its reservation is released)."""
    order = await _locked(db, order_id, dist_id=dist.id)
    if order.status == "REJECTED":
        return order
    if order.status not in ("PENDING", "ACCEPTED"):
        raise HTTPException(409, f"The order is {order.status.lower()}.")
    await _release(db, dist.id, order)
    order.status, order.decision_reason, order.decided_at = "REJECTED", (reason or "")[:300] or None, _now()
    await db.flush()
    return order


async def deliver(db: AsyncSession, dist: Distributor, order_id: uuid.UUID, delivered: Optional[dict] = None, by: Optional[str] = None) -> DealerOrder:
    """Goods handed over: stock leaves the dealer (a SALE movement per line). delivered = {line id: quantity} for a short delivery."""
    order = await _locked(db, order_id, dist_id=dist.id)
    if order.status == "DELIVERED":
        return order
    if order.status != "ACCEPTED":
        raise HTTPException(409, "Only an accepted order can be delivered.")
    delivered = delivered or {}
    total = ZERO
    for line in sorted(order.lines, key=lambda l: str(l.product_id)):
        qty = _q3(delivered.get(line.id, line.quantity))
        if qty < 0 or qty > line.quantity:
            raise HTTPException(422, "A delivered quantity must be between zero and the ordered quantity.")
        st = await _lock_stock(db, dist.id, line.product_id)
        st.quantity_reserved -= line.reserved_quantity
        st.quantity_on_hand -= qty
        line.reserved_quantity, line.delivered_quantity = ZERO, qty
        total += qty * line.unit_price
        if qty > 0:
            await _record(db, dist.id, line.product_id, "SALE", -qty, reference=order.order_no, ref_key=f"deliver:{line.id}", order_id=order.id, by=by)
    order.status, order.delivered_at, order.total = "DELIVERED", _now(), total.quantize(Decimal("0.01"))
    refresh_payment_status(order)
    await db.flush()
    return order


async def cancel_by_retailer(db: AsyncSession, customer_id: uuid.UUID, order_id: uuid.UUID) -> DealerOrder:
    order = await _locked(db, order_id, customer_id=customer_id)
    if order.status == "CANCELLED":
        return order
    if order.status != "PENDING":
        raise HTTPException(409, "This order is already handled by your dealer. Please ask them to change or cancel it.")
    order.status, order.decided_at = "CANCELLED", _now()
    await db.flush()
    return order


# ── views and reports ────────────────────────────────────────────────────────

def order_out(o: DealerOrder, names: Optional[dict] = None, with_lines: bool = True, show_prices: bool = True) -> dict:
    out = {"id": str(o.id), "order_no": o.order_no, "order_date": o.order_date.isoformat(), "requested_delivery_date": o.requested_delivery_date.isoformat(),
           "status": o.status, "currency": o.currency, "payment_method": o.payment_method, "total": float(o.total) if show_prices else None,
           "pay_code": o.pay_code, "payment_status": o.payment_status, "paid_amount": float(o.paid_amount or 0),
           "amount_due": float(max(Decimal(o.total or 0) - Decimal(o.paid_amount or 0), ZERO)) if show_prices else None,
           "notes": o.notes, "decision_reason": o.decision_reason, "placed_by": o.placed_by_name,
           "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None, "source": "dealer"}
    if with_lines:
        names = names or {}
        nm = lambda l: names.get(l.product_id, ("?", "?", ""))
        out["lines"] = [{"id": str(l.id), "product_id": str(l.product_id), "sku": nm(l)[1], "product_name": nm(l)[0], "ordered_quantity": float(l.quantity),
                         "unit": nm(l)[2], "unit_price": float(l.unit_price) if show_prices else None, "delivered_quantity": float(l.delivered_quantity)}
                        for l in o.lines]
    return out


async def product_names(db: AsyncSession, product_ids) -> dict:
    ids = list(set(product_ids))
    if not ids:
        return {}
    return {p.id: (p.name, p.sku, p.uom.value) for p in (await db.execute(select(Product).where(Product.id.in_(ids)))).scalars()}


async def sell_out(db: AsyncSession, group_by: str, date_from: Optional[date], date_to: Optional[date], dist_id: Optional[uuid.UUID] = None) -> list[dict]:
    """What dealers delivered to their retailers (DELIVERED orders, by delivery date), grouped by dealer, retailer or SKU."""
    from app.models.sales import Customer

    if group_by not in ("dealer", "retailer", "sku"):
        raise HTTPException(422, "group_by must be dealer, retailer or sku.")
    qty = func.sum(DealerOrderLine.delivered_quantity)
    val = func.sum(DealerOrderLine.delivered_quantity * DealerOrderLine.unit_price)
    day = func.date(DealerOrder.delivered_at)
    if group_by == "dealer":
        cols, joins, key = (Distributor.id, Distributor.name), Distributor, "dealer"
    elif group_by == "retailer":
        cols, joins, key = (Customer.id, Customer.name), Customer, "retailer"
    else:
        cols, joins, key = (Product.id, Product.name, Product.sku), Product, "sku"
    q = select(*cols, func.count(func.distinct(DealerOrder.id)), qty, val).select_from(DealerOrderLine).join(DealerOrder, DealerOrder.id == DealerOrderLine.order_id)
    q = q.join(Product, Product.id == DealerOrderLine.product_id) if joins is Product else q
    if joins is Distributor:
        q = q.join(Distributor, Distributor.id == DealerOrder.distributor_id)
    elif joins is Customer:
        q = q.join(Customer, Customer.id == DealerOrder.customer_id)
    q = q.where(DealerOrder.status == "DELIVERED")
    if date_from:
        q = q.where(day >= date_from)
    if date_to:
        q = q.where(day <= date_to)
    if dist_id:
        q = q.where(DealerOrder.distributor_id == dist_id)
    rows = (await db.execute(q.group_by(*cols).order_by(val.desc()))).all()
    out = []
    for r in rows:
        extra = {"sku": r[2]} if key == "sku" else {}
        n = 3 if key == "sku" else 2
        out.append({f"{key}_id": str(r[0]), "name": r[1], **extra, "orders": r[n], "quantity": float(r[n + 1] or 0), "value": float(r[n + 2] or 0)})
    return out


async def dealer_stock_report(db: AsyncSession, dist_id: Optional[uuid.UUID] = None) -> list[dict]:
    """Per dealer and SKU: received from the company (sell-in), delivered to retailers (sell-out), on hand and reserved."""
    rows = await stock_rows(db, dist_id)
    q = select(DealerStockMovement.distributor_id, DealerStockMovement.product_id, DealerStockMovement.movement_type,
               func.sum(DealerStockMovement.quantity)).group_by(DealerStockMovement.distributor_id, DealerStockMovement.product_id, DealerStockMovement.movement_type)
    if dist_id:
        q = q.where(DealerStockMovement.distributor_id == dist_id)
    flows = {(str(d), str(p), t): float(s) for d, p, t, s in (await db.execute(q)).all()}
    for r in rows:
        k = (r["distributor_id"], r["product_id"])
        r["received_from_company"] = flows.get((*k, "RECEIPT"), 0.0)
        r["sold_to_retailers"] = -flows.get((*k, "SALE"), 0.0)
        r["adjustments"] = flows.get((*k, "ADJUSTMENT"), 0.0)
    return rows


async def check_dealer_credit(db: AsyncSession, dist: Distributor, order_total: Decimal) -> None:
    """A dealer's own purchase from the company on credit: the same credit check sales runs at confirmation, applied when it orders."""
    from app.services.sales_service import get_credit_check

    if dist.tier_id is None or dist.customer_id is None:
        return
    res = await get_credit_check(db, dist.customer_id, order_total)
    if res is not None and res.would_exceed:
        raise HTTPException(409, f"Your credit limit would be exceeded ({res.message}). Please pay open invoices or ask your sales contact.")
