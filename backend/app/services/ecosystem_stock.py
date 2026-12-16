"""M60 INT-015/016: stock-command helpers - unit conversion, bin (location) resolution, lot resolution and the exact stock row.

Units: only an exact match with the ERP item's stock unit or a conversion inside one dimension (mass g/kg/t/mg, volume mL/L,
count pcs) is accepted; anything else is 422 unit_mismatch. Location: location_code must be an active storage location of the
named warehouse (unknown -> 422). A count targets the stock row of (warehouse, bin, item, lot); a lot is required when the item is
lot-tracked (the ERP has lots for it).
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# wire unit -> (dimension, factor to the dimension's base unit)
WIRE_UNITS = {"mg": ("mass", Decimal("0.000001")), "g": ("mass", Decimal("0.001")), "kg": ("mass", Decimal(1)),
              "t": ("mass", Decimal(1000)), "mL": ("volume", Decimal("0.001")), "L": ("volume", Decimal(1)),
              "pcs": ("count", Decimal(1))}
ERP_UOM_TO_WIRE = {"PCS": "pcs", "KG": "kg", "G": "g", "L": "L", "ML": "mL"}   # BOX/CARTON/PALLET have no wire unit: never convertible
QTY_STEP = Decimal("0.001")                                                     # stock quantities are Numeric(14, 3)


def _fail(code: str, detail: str):
    from app.services.ecosystem_commands import CommandError
    return CommandError(422, code, detail)


def to_erp_unit(value: str, wire_unit: str, erp_uom) -> Decimal:
    """The quantity in the ERP item's stock unit, or 422 unit_mismatch."""
    q = Decimal(value)
    erp_unit = ERP_UOM_TO_WIRE.get(getattr(erp_uom, "value", erp_uom))
    if erp_unit is None:
        raise _fail("unit_mismatch", f"The ERP stock unit {getattr(erp_uom, 'value', erp_uom)} is a pack unit the contract has no unit for; "
                                     "this item cannot be moved by command.")
    src, dst = WIRE_UNITS.get(wire_unit), WIRE_UNITS[erp_unit]
    if wire_unit != erp_unit and (src is None or src[0] != dst[0]):
        raise _fail("unit_mismatch", f"Unit {wire_unit} cannot be converted to the ERP stock unit {erp_unit}.")
    out = q if wire_unit == erp_unit else q * src[1] / dst[1]
    if out != out.quantize(QTY_STEP):
        raise _fail("unit_mismatch", f"{value} {wire_unit} is not a whole 0.001 {erp_unit} (ERP stock precision).")
    return out.quantize(QTY_STEP)


def convert_exact(value: Decimal, wire_unit: str, erp_uom) -> Decimal:
    """`value` wire_unit expressed in the ERP unit `erp_uom` (no rounding); 422 unit_mismatch when the units are not one dimension."""
    erp_unit = ERP_UOM_TO_WIRE.get(getattr(erp_uom, "value", erp_uom))
    src = WIRE_UNITS.get(wire_unit)
    dst = WIRE_UNITS.get(erp_unit) if erp_unit else None
    if wire_unit == erp_unit and dst:
        return Decimal(value)
    if src is None or dst is None or src[0] != dst[0]:
        raise _fail("unit_mismatch", f"Unit {wire_unit} cannot be converted to the ERP unit {getattr(erp_uom, 'value', erp_uom)}.")
    return Decimal(value) * src[1] / dst[1]


async def resolve_location(db: AsyncSession, warehouse_id, code: str | None):
    """The active storage location `code` of the warehouse; None when no code is given; 422 when given but unknown."""
    if not code:
        return None
    from app.models.wms import StorageLocation, WarehouseZone
    loc = (await db.execute(select(StorageLocation).join(WarehouseZone, WarehouseZone.id == StorageLocation.zone_id)
                            .where(WarehouseZone.warehouse_id == warehouse_id, StorageLocation.code == code,
                                   StorageLocation.is_active.is_(True)))).scalars().first()
    if loc is None:
        raise _fail("validation_failed", f"Unknown location_code {code} in this warehouse.")
    return loc


async def resolve_lot(db: AsyncSession, kind: str, item_id, lot_no: str | None, *, create: bool = False):
    """(lot or None). 422 lot_required when the item is lot-tracked and no lot is named; 422 for an unknown lot unless create."""
    from app.models.inventory import Lot
    col = Lot.product_id if kind == "product" else Lot.material_id
    if not lot_no:
        has = (await db.execute(select(Lot.id).where(col == item_id).limit(1))).first()
        if has:
            raise _fail("validation_failed", "This item is lot-tracked: lot_no is required.")
        return None
    lot = (await db.execute(select(Lot).where(col == item_id, Lot.lot_number == lot_no))).scalars().first()
    if lot is None and not create:
        raise _fail("validation_failed", f"Unknown lot {lot_no} for this item.")
    return lot


async def stock_row(db: AsyncSession, kind: str, warehouse_id, location_id, item_id, lot_id, *, lock: bool = True):
    """The stock row of exactly (warehouse, bin or none, item, lot or none), locked FOR UPDATE; None if it does not exist."""
    from app.models.inventory import Stock, StockType
    q = select(Stock).where(Stock.warehouse_id == warehouse_id,
                            Stock.stock_type == (StockType.PRODUCT if kind == "product" else StockType.MATERIAL),
                            (Stock.product_id if kind == "product" else Stock.material_id) == item_id,
                            Stock.location_id == location_id if location_id else Stock.location_id.is_(None),
                            Stock.lot_id == lot_id if lot_id else Stock.lot_id.is_(None))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(q)).scalars().first()


def stock_ref(prefix: str, key: str) -> str:
    import hashlib
    return hashlib.sha256(f"{prefix}:{key}".encode()).hexdigest()[:40]
