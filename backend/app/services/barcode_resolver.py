"""The one barcode resolver: every screen and endpoint that takes a scanned code goes through here.

What a scanner can send (keyboard-wedge, camera, typed):
  * a prepared-lot label (shop-floor dispensing), a registered barcode label (integrations / labels)
  * a GS1 element string — human-readable "(01)…(10)…", raw with FNC1 as GS (0x1D), or with an AIM symbology
    identifier (]C1 GS1-128, ]d2 GS1 DataMatrix, ]Q3 GS1 QR, ]e0 DataBar)
  * an SSCC (00) pallet label, a GTIN-8/12/13/14 on its own
  * a lot number, a material code, a product barcode / SKU, a storage-location barcode / code

`parse_gs1` is the GS1 parser (gs1_service.parse_gs1_string delegates here); `resolve` returns everything the system
knows about a code as one flat dict (product / material / lot / location / quantity fields), or None.
"""
from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

GS = "\x1d"
FNC1 = "\xf1"   # python-barcode's FNC1 marker inside a GS1-128 symbol

# AIM symbology identifiers a scanner may prefix (only the GS1 ones mean "this is a GS1 element string")
_AIM_GS1 = ("]C1", "]d2", "]Q3", "]e0", "]J1")
_AIM_OTHER = re.compile(r"^\][A-Za-z][0-9A-Za-z]")

# AI length by its first two digits (GS1 General Specifications, figure 3.2-1): 3- and 4-digit AIs
_AI3 = {"23", "24", "25", "40", "41", "42", "71"}
_AI4 = {"31", "32", "33", "34", "35", "36", "39", "43", "70", "72", "80", "81", "82"}
# fixed data lengths; every other AI is variable-length, ended by FNC1/GS or the end of the data
_FIXED = {"00": 18, "01": 14, "02": 14, "03": 14, "04": 16, "11": 6, "12": 6, "13": 6, "15": 6, "16": 6, "17": 6,
          "20": 2, "402": 17, "410": 13, "411": 13, "412": 13, "413": 13, "414": 13, "415": 13, "416": 13, "417": 13,
          "422": 3, "424": 3, "426": 3, "7001": 13, "7003": 10, "7006": 6, "8001": 14, "8005": 6, "8006": 18,
          "8017": 18, "8018": 18, "8026": 18}
_MAX_VAR = {"10": 20, "21": 20, "22": 20, "30": 8, "37": 8, "235": 28, "240": 30, "241": 30, "242": 6, "243": 20,
            "250": 30, "251": 30, "253": 30, "254": 20, "255": 25, "400": 30, "401": 30, "403": 30, "420": 20,
            "421": 12, "423": 15, "425": 15, "427": 3, "8004": 30, "8008": 12, "8020": 25, "8200": 70}
_DATE_AIS = {"11", "12", "13", "15", "16", "17"}


def _ai_digits(two: str) -> int:
    return 3 if two in _AI3 else 4 if two in _AI4 else 2


def _fixed_len(ai: str) -> Optional[int]:
    if ai in _FIXED:
        return _FIXED[ai]
    if len(ai) == 4 and ai[:2] in {"31", "32", "33", "34", "35", "36"}:
        return 6
    return None


def _valid_ai(ai: str) -> bool:
    if not ai.isdigit():
        return False
    two = ai[:2]
    # 05-09, 14, 18-19, 23 (except 235), 26-29, 38, 44-69, 73-79, 83-89 are not assigned
    unassigned = {"05", "06", "07", "08", "09", "14", "18", "19", "26", "27", "28", "29", "38"}
    if two in unassigned or 44 <= int(two) <= 69 or 73 <= int(two) <= 79 or 83 <= int(two) <= 89:
        return False
    return True


def normalize(code: Optional[str]) -> str:
    """Trim scanner noise: surrounding whitespace / CR / LF and a trailing GS."""
    return (code or "").strip().strip(GS).strip()


def _strip_aim(s: str) -> tuple[str, bool]:
    for prefix in _AIM_GS1:
        if s.startswith(prefix):
            return s[len(prefix):], True
    if _AIM_OTHER.match(s):
        return s[3:], False
    return s, False


def parse_gs1_strict(code: str) -> Optional[dict[str, str]]:
    """Parse a GS1 element string; None unless the whole string is valid GS1 AIs."""
    s, _ = _strip_aim(normalize(code))
    s = s.replace(FNC1, GS).lstrip(GS)
    if not s:
        return None
    out: dict[str, str] = {}
    if s.startswith("("):
        parts = re.split(r"\((\d{2,4})\)", s)
        if parts[0].strip():
            return None
        for ai, val in zip(parts[1::2], parts[2::2]):
            val = val.replace(GS, "").strip()
            fixed = _fixed_len(ai)
            if not _valid_ai(ai) or not val or (fixed is not None and len(val) != fixed):
                return None
            out[ai] = val
        return out or None
    pos = 0
    while pos < len(s):
        if s[pos] == GS:
            pos += 1
            continue
        two = s[pos:pos + 2]
        ai = s[pos:pos + _ai_digits(two)]
        if not _valid_ai(ai) or len(ai) != _ai_digits(two):
            return None
        pos += len(ai)
        fixed = _fixed_len(ai)
        if fixed is not None:
            val = s[pos:pos + fixed]
            if len(val) != fixed or GS in val:
                return None
            pos += fixed
        else:
            end = s.find(GS, pos)
            val = s[pos:] if end == -1 else s[pos:end]
            pos = len(s) if end == -1 else end + 1
            if not val or len(val) > _MAX_VAR.get(ai, 90):
                return None
        out[ai] = val
    return out or None


def parse_gs1(code: str) -> dict[str, str]:
    """Lenient form for display/decoding screens: {} when the string is not GS1."""
    return parse_gs1_strict(code) or {}


def looks_gs1(code: str) -> bool:
    s = normalize(code)
    if s.startswith(_AIM_GS1) or GS in s or s.startswith("("):
        return True
    # unbracketed: an SSCC (00 + 18) or a GTIN AI (01/02 + 14) followed by anything
    return bool(re.fullmatch(r"(00\d{18}|0[12]\d{14}).*", s, re.S))


def gs1_date(value: Optional[str]) -> Optional[date]:
    """YYMMDD with GS1's century window (-49 … +50 years around today); DD=00 is the last day of the month."""
    if not value or len(value) != 6 or not value.isdigit():
        return None
    yy, mm, dd = int(value[:2]), int(value[2:4]), int(value[4:])
    this = date.today().year
    year = this - this % 100 + yy
    if year - this > 50:
        year -= 100
    elif this - year > 49:
        year += 100
    if not 1 <= mm <= 12:
        return None
    if dd == 0:
        import calendar
        dd = calendar.monthrange(year, mm)[1]
    try:
        return date(year, mm, dd)
    except ValueError:
        return None


def gs1_quantity(ai: dict[str, str]) -> Optional[Decimal]:
    """Net weight in kg (310n), else count of units (37) or variable count (30)."""
    for n in range(6):
        raw = ai.get(f"310{n}")
        if raw and raw.isdigit():
            return Decimal(raw) / (Decimal(10) ** n)
    for key in ("37", "30"):
        raw = ai.get(key)
        if raw and raw.isdigit():
            return Decimal(raw)
    return None


def gs1_check_digit(digits: str) -> int:
    total = sum(int(ch) * (3 if i % 2 == 0 else 1) for i, ch in enumerate(reversed(digits)))
    return (10 - total % 10) % 10


def valid_check_digit(number: str) -> bool:
    return number.isdigit() and len(number) >= 2 and gs1_check_digit(number[:-1]) == int(number[-1])


def gtin_forms(gtin: str) -> list[str]:
    """The same GTIN as stored in different places: 14-digit, 13 (EAN), 12 (UPC), 8 digits."""
    g14 = gtin.zfill(14)
    forms = [g14, g14[1:], g14[2:], g14.lstrip("0")]
    if g14.startswith("000000"):
        forms.append(g14[6:])
    return list(dict.fromkeys(f for f in forms if f))


def element_string(ai: dict[str, str], *, separator: str = FNC1) -> str:
    """Raw GS1 data for a symbol: AIs in order, `separator` after every variable-length field but the last."""
    out: list[str] = []
    keys = list(ai)
    for i, key in enumerate(keys):
        out.append(key + ai[key])
        if _fixed_len(key) is None and i < len(keys) - 1:
            out.append(separator)
    return "".join(out)


# ── Resolution ────────────────────────────────────────────────────────────────

def _lot_info(lot) -> dict[str, Any]:
    if lot is None:
        return {}
    return {
        "lot_id": str(lot.id), "lot_number": lot.lot_number, "batch_number": lot.batch_number,
        "expiry_date": lot.expiry_date.isoformat() if lot.expiry_date else None,
        "is_quarantine": bool(lot.is_quarantine),
        "is_expired": bool(lot.expiry_date and lot.expiry_date < date.today()),
        "supplier_id": str(lot.supplier_id) if lot.supplier_id else None,
        **({"product_id": str(lot.product_id)} if lot.product_id else {}),
    }


def _enum(v) -> Optional[str]:
    return None if v is None else getattr(v, "value", str(v))


async def _material_info(db: AsyncSession, material_id) -> dict[str, Any]:
    from app.models.master import Material
    if material_id is None:
        return {}
    material = await db.get(Material, material_id)
    if material is None:
        return {"material_id": str(material_id)}
    return {"material_id": str(material.id), "material_code": material.code, "material_name": material.name,
            "uom": _enum(material.uom)}


async def _product_info(db: AsyncSession, product_id) -> dict[str, Any]:
    from app.models.master import Product
    if product_id is None:
        return {}
    product = await db.get(Product, product_id)
    if product is None:
        return {"product_id": str(product_id)}
    return {"product_id": str(product.id), "product_name": product.name, "sku": product.sku,
            "product_barcode": product.barcode, "product_uom": _enum(product.uom)}


async def _item_info(db: AsyncSession, *, product_id=None, material_id=None) -> dict[str, Any]:
    return {**await _product_info(db, product_id), **await _material_info(db, material_id)}


async def _lot_full(db: AsyncSession, lot) -> dict[str, Any]:
    if lot is None:
        return {}
    return {**await _item_info(db, product_id=lot.product_id, material_id=lot.material_id), **_lot_info(lot)}


async def find_lot(
    db: AsyncSession, lot_number: str, *,
    material_ids: Optional[Iterable[uuid.UUID]] = None, product_ids: Optional[Iterable[uuid.UUID]] = None,
):
    """The one lot with this number, narrowed to the caller's items; None when unknown or ambiguous."""
    from app.models.inventory import Lot
    lots = list((await db.execute(select(Lot).where(Lot.lot_number == lot_number))).scalars().all())
    mids, pids = set(material_ids or ()), set(product_ids or ())
    if mids or pids:
        lots = [lot for lot in lots if (lot.material_id in mids) or (lot.product_id in pids)]
    return lots[0] if len(lots) == 1 else None


async def find_product_by_gtin(db: AsyncSession, gtin: str):
    """Product whose GS1 config (unit, carton or pallet GTIN) or own barcode is this GTIN; returns (product, level)."""
    from app.models.gs1 import ProductGS1Config
    from app.models.master import Product
    forms = gtin_forms(gtin)
    for column, level in ((ProductGS1Config.gtin, "EACH"), (ProductGS1Config.carton_gtin, "CARTON"),
                          (ProductGS1Config.pallet_gtin, "PALLET")):
        product = (await db.execute(select(Product).join(ProductGS1Config, ProductGS1Config.product_id == Product.id)
                                    .where(column.in_(forms)).limit(1))).scalar_one_or_none()
        if product is not None:
            return product, level
    product = (await db.execute(select(Product).where(Product.barcode.in_(forms)).limit(1))).scalar_one_or_none()
    return (product, "EACH") if product is not None else (None, None)


async def find_locations(db: AsyncSession, code: str, warehouse_id=None) -> list:
    """Active storage locations whose barcode (or, within a warehouse, code) is this scan."""
    from app.models.wms import StorageLocation, WarehouseZone
    c = normalize(code)
    q = select(StorageLocation).join(WarehouseZone, WarehouseZone.id == StorageLocation.zone_id).where(
        StorageLocation.is_active.is_(True))
    if warehouse_id is not None:
        q = q.where(WarehouseZone.warehouse_id == warehouse_id,
                    or_(StorageLocation.barcode == c, func.upper(StorageLocation.code) == c.upper()))
    else:
        q = q.where(StorageLocation.barcode == c)
    return list((await db.execute(q)).scalars().all())


async def _location_info(db: AsyncSession, loc) -> dict[str, Any]:
    from app.models.wms import WarehouseZone
    zone = await db.get(WarehouseZone, loc.zone_id)
    return {"location_id": str(loc.id), "location_code": loc.code, "location_name": loc.name,
            "location_barcode": loc.barcode, "warehouse_id": str(zone.warehouse_id) if zone else None,
            "is_blocked": bool(getattr(loc, "is_blocked", False))}


async def _resolve_gs1(db, code, ai, material_ids, product_ids) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "type": "GS1", "gs1": ai}
    if "00" in ai:
        from app.models.gs1 import LotBarcodeRecord, SSCCPallet, SSCCPalletLot
        result.update(type="SSCC", sscc=ai["00"], check_digit_valid=valid_check_digit(ai["00"]))
        pallet = (await db.execute(select(SSCCPallet).where(SSCCPallet.sscc_code == ai["00"]))).scalar_one_or_none()
        if pallet is not None:
            rows = (await db.execute(select(LotBarcodeRecord, SSCCPalletLot.quantity)
                                     .join(SSCCPalletLot, SSCCPalletLot.lot_barcode_id == LotBarcodeRecord.id)
                                     .where(SSCCPalletLot.sscc_id == pallet.id))).all()
            result.update(sscc_id=str(pallet.id), pallet_id=pallet.pallet_id, pallet_status=_enum(pallet.status),
                          shipment_reference=pallet.shipment_reference,
                          contents=[{"gtin": r.gtin, "lot_number": r.lot_number,
                                     "quantity": str(q) if q is not None else None} for r, q in rows])
    gtin = ai.get("01") or ai.get("02")
    if gtin:
        result.update(gtin=gtin, check_digit_valid=valid_check_digit(gtin))
        product, level = await find_product_by_gtin(db, gtin)
        if product is not None:
            result.update(await _product_info(db, product.id))
            result["packaging_level"] = level
            product_ids = {product.id}
    lot_no = ai.get("10")
    if lot_no:
        lot = await find_lot(db, lot_no, material_ids=material_ids, product_ids=product_ids)
        if lot is not None and (not result.get("product_id") or str(lot.product_id) == result["product_id"]):
            result.update(await _lot_full(db, lot))
        else:
            result["lot_number"] = lot_no
    if "17" in ai and not result.get("expiry_date"):
        d = gs1_date(ai["17"])
        result["expiry_date"] = d.isoformat() if d else None
        result["is_expired"] = bool(d and d < date.today())
    if "11" in ai:
        d = gs1_date(ai["11"])
        result["production_date"] = d.isoformat() if d else None
    if "21" in ai:
        result["serial_number"] = ai["21"]
    qty = gs1_quantity(ai)
    if qty is not None:
        result["quantity"] = str(qty)
    return result


async def resolve(
    db: AsyncSession, code: str, *,
    material_ids: Optional[Iterable[uuid.UUID]] = None,
    product_ids: Optional[Iterable[uuid.UUID]] = None,
    warehouse_id: Optional[uuid.UUID] = None,
) -> Optional[dict[str, Any]]:
    """Everything the system knows about a scanned code, or None.

    Order: prepared-lot label → registered barcode label → GS1 (SSCC / GTIN + lot / weight) → lot number →
    material code → product barcode / SKU / GTIN → storage location. `material_ids` / `product_ids` narrow an
    ambiguous lot number to the caller's items; `warehouse_id` lets a bare location code match inside that warehouse.
    """
    from app.models.integrations import BarcodeLabel
    from app.models.inventory import Lot
    from app.models.master import Material, Product
    from app.models.material_flow import PreparedLot

    code = normalize(code)
    stripped, gs1_aim = _strip_aim(code)
    if not gs1_aim:
        code = stripped   # "]E0…" (EAN-13), "]C0…" (plain Code 128): the data without the symbology identifier
    if not code:
        return None

    prepared = (await db.execute(select(PreparedLot).where(PreparedLot.prepared_lot_no == code))).scalar_one_or_none()
    if prepared is not None:
        lot = await db.get(Lot, prepared.source_lot_id) if prepared.source_lot_id else None
        return {
            "code": code, "type": "PREPARED_LOT",
            "prepared_lot_id": str(prepared.id), "prepared_lot_no": prepared.prepared_lot_no,
            "quantity": str(prepared.actual_quantity) if prepared.actual_quantity is not None else None,
            "target_quantity": str(prepared.target_quantity), "prepared_uom": prepared.uom,
            "consumed": prepared.consumed, "quality_status": prepared.quality_status.value,
            "over_weigh": prepared.over_weigh, "under_weigh": prepared.under_weigh,
            "weighed_at": prepared.weighed_at.isoformat() if prepared.weighed_at else None,
            **await _material_info(db, prepared.material_id), **_lot_info(lot),
        }

    label = (await db.execute(select(BarcodeLabel).where(BarcodeLabel.barcode_value == code))).scalar_one_or_none()
    if label is not None:
        base = {"code": code, "type": label.entity_type, "entity_id": str(label.entity_id), "entity_name": label.entity_name}
        if label.entity_type == "LOT":
            return {**base, **await _lot_full(db, await db.get(Lot, label.entity_id))}
        if label.entity_type == "MATERIAL":
            return {**base, **await _material_info(db, label.entity_id)}
        if label.entity_type == "PRODUCT":
            return {**base, **await _product_info(db, label.entity_id)}
        if label.entity_type == "LOCATION":
            from app.models.master import Warehouse
            wh = await db.get(Warehouse, label.entity_id)
            return {**base, "warehouse_id": str(wh.id) if wh else None}
        return base

    if looks_gs1(code):
        ai = parse_gs1_strict(code)
        if ai:
            return await _resolve_gs1(db, code, ai, material_ids, product_ids)

    lot = await find_lot(db, code, material_ids=material_ids, product_ids=product_ids)
    if lot is not None:
        return {"code": code, "type": "LOT", **await _lot_full(db, lot)}

    material = (await db.execute(select(Material).where(Material.code == code))).scalar_one_or_none()
    if material is None:   # typed by hand: case-insensitive, only when unambiguous
        found = (await db.execute(select(Material).where(func.upper(Material.code) == code.upper()).limit(2))).scalars().all()
        material = found[0] if len(found) == 1 else None
    if material is not None:
        return {"code": code, "type": "MATERIAL", **await _material_info(db, material.id)}

    product = (await db.execute(select(Product).where((Product.barcode == code) | (Product.sku == code)))).scalars().first()
    if product is None:
        found = (await db.execute(select(Product).where(
            (func.upper(Product.barcode) == code.upper()) | (func.upper(Product.sku) == code.upper())).limit(2))).scalars().all()
        product = found[0] if len(found) == 1 else None
    level = "EACH"
    if product is None and code.isdigit() and len(code) in (8, 12, 13, 14):
        product, level = await find_product_by_gtin(db, code)
    if product is not None:
        return {"code": code, "type": "PRODUCT", **await _product_info(db, product.id), "packaging_level": level}

    locations = await find_locations(db, code, warehouse_id)
    if len(locations) == 1:
        return {"code": code, "type": "LOCATION", **await _location_info(db, locations[0])}
    return None


def same_item(resolved: Optional[dict[str, Any]], *, product_id=None, material_id=None) -> bool:
    """Is the resolved scan the given product / material?"""
    if not resolved:
        return False
    if product_id is not None and resolved.get("product_id") == str(product_id):
        return True
    return material_id is not None and resolved.get("material_id") == str(material_id)
