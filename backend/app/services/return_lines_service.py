"""Customer return lines checked against the original sales order (M52 barcode returns).

What a return may hold when it names an original order:
  * a product only if it was invoiced on that order (non-cancelled invoices: the credit note credits an invoice);
  * a lot only if it went out with that product on a non-cancelled shipment of that order;
  * at most sold minus already returned, per product (invoiced) and per lot (shipped). "Already returned" counts every
    other return of the order that is not REJECTED, drafts included, so two drafts cannot both claim the same goods.
The order row is locked while a return is checked and written. Without an original order a lot must still belong to
the product. The credit price comes from the invoice, never from the client. Stock re-entry, quality hold and the
credit note stay in sales_return_service (on approval).
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select

from app.models.inventory import Lot
from app.models.master import Product
from app.models.returns_mgmt import ReturnLine, ReturnOrder, ReturnStatus
from app.models.sales import Invoice, InvoiceLine, InvoiceStatus, SalesOrder, Shipment, ShipmentLine, ShipmentStatus
from app.schemas.returns_mgmt import ReturnLineCreate, ReturnOrderCreate

ZERO = Decimal("0")


def _n(v) -> str:
    """A quantity as people write it: 5, 2.5 (no trailing zeros)."""
    d = Decimal(v or 0).normalize()
    return format(d if d != d.to_integral() else d.quantize(Decimal(1)), "f")


async def returnable(db, so_id: uuid.UUID, *, exclude_return_id: Optional[uuid.UUID] = None, lock: bool = False) -> dict:
    """What can still be returned on a sales order: per invoiced product, and per lot shipped with it."""
    q = select(SalesOrder).where(SalesOrder.id == so_id)
    so = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if so is None:
        raise HTTPException(404, "Sales order not found")
    sold = (await db.execute(
        select(InvoiceLine.product_id, func.sum(InvoiceLine.quantity), func.max(InvoiceLine.unit_price), func.min(InvoiceLine.unit))
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(Invoice.so_id == so_id, Invoice.status != InvoiceStatus.CANCELLED)
        .group_by(InvoiceLine.product_id))).all()
    shipped = (await db.execute(
        select(ShipmentLine.product_id, ShipmentLine.lot_id, func.sum(ShipmentLine.quantity))
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .where(Shipment.so_id == so_id, Shipment.status != ShipmentStatus.CANCELLED, ShipmentLine.lot_id.is_not(None))
        .group_by(ShipmentLine.product_id, ShipmentLine.lot_id))).all()
    rq = (select(ReturnLine.product_id, ReturnLine.lot_id, func.sum(ReturnLine.quantity))
          .join(ReturnOrder, ReturnOrder.id == ReturnLine.return_id)
          .where(ReturnOrder.original_so_id == so_id, ReturnOrder.status != ReturnStatus.REJECTED)
          .group_by(ReturnLine.product_id, ReturnLine.lot_id))
    if exclude_return_id is not None:
        rq = rq.where(ReturnOrder.id != exclude_return_id)
    returned_by_product: dict = {}
    returned_by_lot: dict = {}
    for pid, lid, qty in (await db.execute(rq)).all():
        returned_by_product[pid] = returned_by_product.get(pid, ZERO) + Decimal(qty)
        if lid is not None:
            returned_by_lot[(pid, lid)] = returned_by_lot.get((pid, lid), ZERO) + Decimal(qty)
    lots: dict = {}
    lot_rows = {lot.id: lot for lot in (await db.execute(select(Lot).where(Lot.id.in_([r[1] for r in shipped])))).scalars()} if shipped else {}
    for pid, lid, qty in shipped:
        lot = lot_rows.get(lid)
        back = returned_by_lot.get((pid, lid), ZERO)
        lots.setdefault(pid, []).append({
            "lot_id": str(lid), "lot_number": lot.lot_number if lot else None,
            "expiry_date": lot.expiry_date.isoformat() if lot and lot.expiry_date else None,
            "shipped": Decimal(qty), "returned": back, "remaining": max(Decimal(qty) - back, ZERO)})
    products = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_([r[0] for r in sold])))).scalars()} if sold else {}
    items = []
    for pid, qty, price, unit in sold:
        p = products.get(pid)
        back = returned_by_product.get(pid, ZERO)
        items.append({
            "product_id": str(pid), "product_name": p.name if p else None, "sku": p.sku if p else None,
            "barcode": p.barcode if p else None, "unit": unit or "PCS", "unit_price": Decimal(price or 0),
            "sold": Decimal(qty), "returned": back, "remaining": max(Decimal(qty) - back, ZERO),
            "lots": sorted(lots.get(pid, []), key=lambda x: x["lot_number"] or ""),
        })
    items.sort(key=lambda x: (x["product_name"] or "", x["sku"] or ""))
    return {"so_id": str(so.id), "order_no": so.order_no, "customer_id": str(so.customer_id), "items": items}


async def check_lines(db, data: ReturnOrderCreate) -> list[ReturnLineCreate]:
    """The lines of a new return, refused with a clear message when they break the rules above; prices from the invoice."""
    if data.original_so_id is None:
        for line in data.lines:
            await _check_one(db, line)
        return list(data.lines)
    sold = await returnable(db, data.original_so_id, lock=True)
    order_no = sold["order_no"]
    if sold["customer_id"] != str(data.customer_id):
        raise HTTPException(422, f"Order {order_no} belongs to another customer.")
    items = {i["product_id"]: i for i in sold["items"]}
    want_product: dict = {}
    want_lot: dict = {}
    out = []
    for line in data.lines:
        product, lot = await _check_one(db, line)
        name = product.name
        item = items.get(str(line.product_id))
        if item is None:
            raise HTTPException(422, f"{name} was not sold on order {order_no}.")
        if lot is not None:
            lot_no = lot.lot_number
            if not any(x["lot_id"] == str(lot.id) for x in item["lots"]):
                raise HTTPException(422, f"Lot {lot_no} of {name} was not shipped on order {order_no}.")
            want_lot[lot.id] = want_lot.get(lot.id, ZERO) + line.quantity
        want_product[line.product_id] = want_product.get(line.product_id, ZERO) + line.quantity
        out.append(line.model_copy(update={"unit_price": item["unit_price"], "unit": item["unit"]}))
    for pid, qty in want_product.items():
        item = items[str(pid)]
        if qty > item["remaining"]:
            name, left, unit = item["product_name"] or item["sku"], _n(item["remaining"]), item["unit"]
            sold_qty, returned = _n(item["sold"]), _n(item["returned"])
            raise HTTPException(422, f"Only {left} {unit} of {name} can still be returned on order {order_no} "
                                     f"(sold {sold_qty}, already returned {returned}).")
    for item in items.values():
        for x in item["lots"]:
            qty = want_lot.get(uuid.UUID(x["lot_id"]))
            if qty is not None and qty > x["remaining"]:
                lot_no, name, left = x["lot_number"], item["product_name"] or item["sku"], _n(x["remaining"])
                shipped, returned = _n(x["shipped"]), _n(x["returned"])
                raise HTTPException(422, f"Only {left} of lot {lot_no} ({name}) can still be returned on order {order_no} "
                                         f"(shipped {shipped}, already returned {returned}).")
    return out


async def _check_one(db, line: ReturnLineCreate):
    product = await db.get(Product, line.product_id)
    if product is None:
        raise HTTPException(422, "Returned product not found")
    if line.quantity <= 0:
        raise HTTPException(422, "Return quantity must be greater than zero")
    lot = None
    if line.lot_id is not None:
        lot = await db.get(Lot, line.lot_id)
        if lot is None:
            raise HTTPException(422, "Returned lot not found")
        if lot.product_id != product.id:
            lot_no, name = lot.lot_number, product.name
            raise HTTPException(422, f"Lot {lot_no} is not a lot of {name}.")
    return product, lot
