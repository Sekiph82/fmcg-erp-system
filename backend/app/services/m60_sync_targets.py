"""M60.G4 data-sync targets for INT-061..075: supplier prices, packaging, recipes, BOMs, production orders, machines,
maintenance orders, QC, warehouses/zones/locations, lots/serials, employees, shipments, distributors, utility readings.

Owner decisions (2026-12-16):
  read      ERP -> outside only (inbound refused when defined and when run): packaging_specs, recipes, recipe_items, boms,
            bom_lines, production_orders, qc_specs, qc_results, lots, serial_numbers, supplier_price_revs, employees.
  write     direct upsert, still through the domain's own rule where one exists: machines, warehouses, warehouse_zones,
            storage_locations, distributors (like customers), utility_readings (meter readings go through the reading
            service: duplicate/anomaly checks; a reading is append-only).
  propose   inbound rows are only STAGED; a second person with the domain right approves, and the change is applied through
            the domain function: supplier_prices (supplier-item price; the revision trigger keeps the history),
            maintenance_orders (a PENDING PM work order through crud.create_work_order), shipments (courier tracking
            data only; status/stock/POD stay in the dispatch and delivery flows). Each of them can also be read.
  employees personal data (Kenya Data Protection Act): read only, needs an HR right, and OFF until an administrator switches
            it on (system config data_sync.employees_enabled). No bank, M-Pesa, salary or ID fields exist in the target.
  not a target: brand/product images (INT-074): Brand Vault owns them.

Tenancy: every table touched is a company tenant table (row-level security); a sync runs inside the caller's company context, so
rows of other companies are neither read nor written. Imports of models are lazy so the registry can import this module.
"""
from __future__ import annotations

import importlib
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from sqlalchemy import func, select

EXTRA_ENUM_MODULES = ("app.models.machine_operator", "app.models.distribution", "app.models.wms", "app.models.utility_management",
                      "app.models.maintenance", "app.models.inventory", "app.models.quality")
EMPLOYEES_FLAG = "data_sync.employees_enabled"


def _cls(mod: str, name: str):
    return getattr(importlib.import_module(mod), name)


def _after(q, ts, idcol, since):
    """M60 INT-008 (G3 cursor): keep rows strictly after the (timestamp, id) cursor. A legacy timestamp-only cursor means
    strictly after the timestamp."""
    if since is None:
        return q
    from sqlalchemy import and_, or_
    from app.services.m50_sync import as_cursor
    c = as_cursor(since)
    if c.id is None:
        return q.where(ts > c.ts)
    return q.where(or_(ts > c.ts, and_(ts == c.ts, idcol > uuid.UUID(str(c.id)))))


def _cur(ts_val, id_val):
    from app.services.m50_sync import Cursor
    return Cursor(ts_val, str(id_val))


# ── generic read-only exporter ───────────────────────────────────────────────

def reader(model: tuple, plain: list[str], rels: Optional[list[tuple]] = None, compute: Optional[dict] = None, *,
           order_by: Optional[str] = None, gate=None):
    """exporter(db, since, limit) -> [(Cursor(timestamp, id), row)].  plain: columns copied as they are.  rels: (field, fk column, (module, class),
    key attribute) -> the related record's natural key instead of its id.  compute: field -> fn(obj, maps) for derived values."""
    rels = rels or []
    compute = compute or {}

    async def run(db, since, limit):
        if gate is not None:
            await gate(db)
        M = _cls(*model)
        ts = getattr(M, order_by or ("updated_at" if hasattr(M, "updated_at") else "created_at"), None)
        q = select(M)
        if ts is not None:
            q = q.order_by(ts, M.id)
            q = _after(q, ts, M.id, since)
        objs = list((await db.execute(q.limit(limit))).scalars())
        maps: dict[str, dict] = {}
        for field, col, rmodel, keyattr in rels:
            ids = {getattr(o, col) for o in objs if getattr(o, col, None) is not None}
            R = _cls(*rmodel)
            maps[field] = ({i: k for i, k in (await db.execute(select(R.id, getattr(R, keyattr)).where(R.id.in_(ids)))).all()}
                           if ids else {})
        out = []
        for o in objs:
            row = {f: getattr(o, f, None) for f in plain}
            for field, col, _rm, _k in rels:
                row[field] = maps[field].get(getattr(o, col, None))
            for field, fn in compute.items():
                row[field] = fn(o, maps)
            out.append((_cur(getattr(o, ts.key), o.id) if ts is not None else None, row))
        return out
    return run


def _val(x):
    return getattr(x, "value", x)


MAT = ("app.models.master", "Material")
PROD = ("app.models.master", "Product")
SUP = ("app.models.master", "Supplier")
WH = ("app.models.master", "Warehouse")


# ── employees gate (disabled by default) ─────────────────────────────────────

async def employees_enabled(db) -> bool:
    from app.models.utilities import SystemConfig
    v = (await db.execute(select(SystemConfig.value).where(SystemConfig.key == EMPLOYEES_FLAG))).scalars().first()
    return str(v or "").lower() in ("1", "true", "yes", "on")


async def set_employees_enabled(db, enabled: bool) -> None:
    from app.models.utilities import SystemConfig
    row = (await db.execute(select(SystemConfig).where(SystemConfig.key == EMPLOYEES_FLAG))).scalars().first()
    if row is None:
        db.add(SystemConfig(key=EMPLOYEES_FLAG, value="true" if enabled else "false",
                            description="Allow a data sync to export the employee directory (personal data, KDPA)."))
    else:
        row.value = "true" if enabled else "false"
    await db.flush()


async def _employees_gate(db):
    from app.services.data_sync_service import SyncError
    if not await employees_enabled(db):
        raise SyncError(403, "Employee data is personal data (Kenya Data Protection Act): the employee sync is switched off. "
                             "An administrator must enable it first.")


# ── adapters (write targets with domain rules) ───────────────────────────────

def _adapters():
    from app.services.m50_sync import ModelAdapter

    class ZoneAdapter(ModelAdapter):
        """Zones are matched by code, which must be unique across warehouses for a sync; the warehouse is named by warehouse_code."""
        async def find(self, key, vals=None):
            obj = await super().find(key, vals)
            wh = (vals or {}).get("warehouse_id")
            if obj is not None and wh is not None and obj.warehouse_id != wh:
                raise ValueError(f"zone {key!r} already exists in another warehouse: zone codes must be unique across warehouses for a sync")
            return obj

    class LocationAdapter(ModelAdapter):
        async def find(self, key, vals=None):
            obj = await super().find(key, vals)
            zone = (vals or {}).get("zone_id")
            if obj is not None and zone is not None and obj.zone_id != zone:
                raise ValueError(f"location {key!r} already exists in another zone: location codes must be unique across zones for a sync")
            return obj

    class ReadingAdapter(ModelAdapter):
        """Meter readings are appended through the reading service (duplicate, range and jump checks); an existing reading_no
        is never changed."""
        immutable = True

        def __init__(self, db, spec, actor=None, **_):
            super().__init__(db, spec)
            self.actor = actor

        async def create(self, vals):
            from app.schemas.utility_management import UtilityReadingCreate
            from app.services.utility_reading_service import ingest_reading
            data = dict(vals)
            data["device_id"] = data.pop("device_id")
            try:
                payload = UtilityReadingCreate(**{k: v for k, v in data.items() if v is not None})
                read = await ingest_reading(self.db, payload, user_id=getattr(self.actor, "id", None))
            except Exception as e:
                raise ValueError(str(e)[:300])
            return await self.db.get(self.M, read.id)

        def deactivate(self, obj):
            return None

    return {"zone": ZoneAdapter, "location": LocationAdapter, "reading": ReadingAdapter}


_ADAPTERS: dict = {}


def adapter_for(kind: str, db, spec, actor=None):
    if not _ADAPTERS:
        _ADAPTERS.update(_adapters())
    return _ADAPTERS[kind](db, spec, actor=actor)


# ── propose targets: validation and application ──────────────────────────────

def _dec(v, what, positive=True):
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise ValueError(f"{what} {v!r} is not a number")
    if positive and d <= 0:
        raise ValueError(f"{what} must be greater than zero")
    return d


def _date(v, what):
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise ValueError(f"{what} {v!r} is not a date")


async def _one(db, model: tuple, attr: str, value, what: str):
    M = _cls(*model)
    obj = (await db.execute(select(M).where(getattr(M, attr) == str(value)))).scalars().first()
    if obj is None:
        raise ValueError(f"{what} {value!r} not found: synchronise it first")
    return obj


async def validate_supplier_price(db, head: dict):
    await _one(db, SUP, "code", head["supplier_code"], "supplier")
    await _one(db, MAT, "code", head["material_code"], "material")
    _dec(head["unit_price"], "unit_price")
    if head.get("moq") is not None:
        _dec(head["moq"], "moq")
    vf, vt = _date(head.get("valid_from"), "valid_from"), _date(head.get("valid_to"), "valid_to")
    if vf and vt and vt < vf:
        raise ValueError("valid_to is before valid_from")


async def apply_supplier_price(db, p, approver):
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.schemas.procurement_suggestion import SupplierItemPriceCreate, SupplierItemPriceUpdate
    from app.services import procurement_suggestion_service as svc
    h = p.payload["head"]
    sup = await _one(db, SUP, "code", h["supplier_code"], "supplier")
    mat = await _one(db, MAT, "code", h["material_code"], "material")
    fields = {"unit_price": _dec(h["unit_price"], "unit_price"), "currency": (h.get("currency") or "KES").upper()}
    if h.get("uom"):
        fields["uom"] = h["uom"]
    if h.get("moq") is not None:
        fields["moq"] = _dec(h["moq"], "moq")
    if h.get("lead_time_days") is not None:
        fields["lead_time_days"] = int(h["lead_time_days"])
    if h.get("contract_no"):
        fields["contract_no"] = h["contract_no"]
    for f in ("valid_from", "valid_to"):
        if h.get(f):
            fields[f] = _date(h[f], f)
    existing = (await db.execute(select(SupplierItemPrice).where(SupplierItemPrice.supplier_id == sup.id,
                                                                   SupplierItemPrice.material_id == mat.id))).scalars().first()
    if existing is not None:
        await svc.update_supplier_price(db, existing.id, SupplierItemPriceUpdate(**fields), approver.id)
        return existing.id
    return (await svc.create_supplier_price(db, SupplierItemPriceCreate(supplier_id=sup.id, material_id=mat.id, **fields), approver.id)).id


async def validate_maintenance_order(db, head: dict):
    from app.models.maintenance import Asset, PMPlan, PMWorkOrder
    asset = await _one(db, ("app.models.maintenance", "Asset"), "asset_no", head["asset_no"], "asset")
    plan = (await db.execute(select(PMPlan).where(PMPlan.asset_id == asset.id, PMPlan.name == head["plan_name"]))).scalars().first()
    if plan is None:
        raise ValueError(f"maintenance plan {head['plan_name']!r} of asset {head['asset_no']!r} not found")
    _date(head["scheduled_date"], "scheduled_date")
    if (await db.execute(select(PMWorkOrder.id).where(PMWorkOrder.wo_no == head["wo_no"]))).first():
        raise ValueError(f"work order {head['wo_no']!r} already exists in the ERP")


async def apply_maintenance_order(db, p, approver):
    from app.crud import maintenance as crud
    from app.models.maintenance import PMPlan
    h = p.payload["head"]
    asset = await _one(db, ("app.models.maintenance", "Asset"), "asset_no", h["asset_no"], "asset")
    plan = (await db.execute(select(PMPlan).where(PMPlan.asset_id == asset.id, PMPlan.name == h["plan_name"]))).scalars().first()
    if plan is None:
        raise ValueError(f"maintenance plan {h['plan_name']!r} not found")
    data = {"plan_id": plan.id, "scheduled_date": _date(h["scheduled_date"], "scheduled_date")}
    if h.get("technician"):
        data["technician"] = h["technician"]
    try:
        wo = await crud.create_work_order(db, data, h["wo_no"])        # PENDING; starting/completing stay maintenance flows
    except LookupError as e:
        raise ValueError(str(e))
    except Exception as e:                                             # spare-part shortage etc.: the domain's own refusal
        detail = getattr(e, "args", [""])[0]
        raise ValueError(str(detail)[:300] if detail else type(e).__name__)
    return wo.id


COURIER_STATES = {"IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "FAILED", "RETURNED", "DISPATCHED"}


async def validate_shipment(db, head: dict):
    from app.models.sales import Shipment
    s = (await db.execute(select(Shipment).where(Shipment.shipment_no == head["shipment_no"]))).scalars().first()
    if s is None:
        raise ValueError(f"shipment {head['shipment_no']!r} not found")
    st = str(head.get("courier_status") or "").upper().replace(" ", "_")
    if st and st not in COURIER_STATES:
        raise ValueError(f"courier_status must be one of {', '.join(sorted(COURIER_STATES))}")
    if not (head.get("tracking_number") or st):
        raise ValueError("give a tracking_number or a courier_status")


async def apply_shipment(db, p, approver):
    """Courier data only: carrier, tracking number and a dated status note. The shipment's own status, stock and proof of
    delivery stay in the dispatch and delivery flows."""
    from app.models.sales import Shipment
    h = p.payload["head"]
    s = (await db.execute(select(Shipment).where(Shipment.shipment_no == h["shipment_no"]).with_for_update())).scalars().first()
    if s is None:
        raise ValueError(f"shipment {h['shipment_no']!r} not found")
    if h.get("carrier"):
        s.carrier = str(h["carrier"])[:100]
    if h.get("tracking_number"):
        s.tracking_number = str(h["tracking_number"])[:100]
    st = str(h.get("courier_status") or "").upper().replace(" ", "_")
    if st:
        note = f"[courier {datetime.now().date().isoformat()}] {st}" + (f" - {h['note']}" if h.get("note") else "")
        s.delivery_notes = ((s.delivery_notes + "\n") if s.delivery_notes else "") + note
    await db.flush()
    return s.id


# ── targets ──────────────────────────────────────────────────────────────────

def _view(*p):
    return tuple(p)


def _build() -> tuple[dict, dict]:
    ro = {"mode": "read_only", "perm": (), "defaults": {}, "required": []}
    T: dict[str, dict] = {}

    # 061 supplier price lists / revisions
    T["supplier_prices"] = {
        "mode": "propose", "flat": True, "model": ("app.models.procurement_suggestion", "SupplierItemPrice"), "key": "price_key",
        "perm": ("procurement.create",), "view_perm": ("procurement.view_all", "procurement.view"),
        "fields": {"price_key": "text", "supplier_code": "ref", "material_code": "text", "unit_price": "number", "currency": "text",
                   "uom": "text", "moq": "number", "lead_time_days": "integer", "contract_no": "text", "valid_from": "date",
                   "valid_to": "date", "is_active": "bool"},
        "refs": {"supplier_code": ("supplier_id", "suppliers")},
        "required": ["supplier_code", "material_code", "unit_price"], "defaults": {},
        "derive_key": lambda h: f"{h['supplier_code']}|{h['material_code']}",
        "validate": validate_supplier_price, "apply": apply_supplier_price,
        "exporter": reader(("app.models.procurement_suggestion", "SupplierItemPrice"),
                           ["unit_price", "currency", "uom", "moq", "lead_time_days", "contract_no", "valid_from", "valid_to", "is_active"],
                           [("supplier_code", "supplier_id", SUP, "code"), ("material_code", "material_id", MAT, "code")],
                           {"price_key": lambda o, m: f"{m['supplier_code'].get(o.supplier_id)}|{m['material_code'].get(o.material_id)}"}),
        "why": "Supplier prices are proposals: a second procurement user approves, and the price history keeps every revision."}
    T["supplier_price_revs"] = {**ro, "model": ("app.models.procurement_suggestion", "SupplierItemPriceRevision"), "key": "revision_key",
        "view_perm": ("procurement.view_all", "procurement.view"),
        "fields": {"revision_key": "text", "supplier_code": "text", "material_code": "text", "revision_no": "integer",
                   "unit_price": "number", "currency": "text", "uom": "text", "moq": "number", "valid_from": "date", "valid_to": "date"},
        "exporter": reader(("app.models.procurement_suggestion", "SupplierItemPriceRevision"),
                           ["revision_no", "unit_price", "currency", "uom", "moq", "valid_from", "valid_to"],
                           [("supplier_code", "supplier_id", SUP, "code"), ("material_code", "material_id", MAT, "code")],
                           {"revision_key": lambda o, m: f"{m['supplier_code'].get(o.supplier_id)}|{m['material_code'].get(o.material_id)}|{o.revision_no}"},
                           order_by="created_at"),
        "why": "Price revisions are an immutable history written by the database."}
    # 062 packaging specs
    T["packaging_specs"] = {**ro, "model": ("app.models.ecosystem_packaging", "PackagingSpec"), "key": "spec_key",
        "view_perm": ("quality.view", "inventory.view"),
        "fields": {"spec_key": "text", "material_code": "text", "family": "text", "status": "text", "source_asset_id": "text",
                   "source_revision_id": "text", "content_sha256": "text", "released_at": "date", "approved_at": "date"},
        "exporter": reader(("app.models.ecosystem_packaging", "PackagingSpec"),
                           ["family", "status", "source_asset_id", "source_revision_id", "content_sha256", "released_at", "approved_at"],
                           [("material_code", "material_id", MAT, "code")],
                           {"spec_key": lambda o, m: f"{m['material_code'].get(o.material_id)}|{o.source_revision_id}"}, order_by="imported_at"),
        "why": "Packaging specs are released by the packaging specialist and approved in the ERP quality flow."}
    # 063 / 064 recipes and BOMs
    T["recipes"] = {**ro, "model": ("app.models.recipe", "Recipe"), "key": "recipe_key", "view_perm": ("recipe.view", "production.view"),
        "fields": {"recipe_key": "text", "sku": "text", "version": "text", "name": "text", "status": "text", "is_active": "bool",
                   "valid_from": "date", "valid_to": "date", "bom_code": "text"},
        "exporter": reader(("app.models.recipe", "Recipe"), ["version", "name", "is_active", "valid_from", "valid_to"],
                           [("sku", "product_id", PROD, "sku"), ("bom_code", "bom_id", ("app.models.bom", "AdvancedBOM"), "bom_code")],
                           {"recipe_key": lambda o, m: f"{m['sku'].get(o.product_id)}|{o.version}", "status": lambda o, m: _val(o.status)}),
        "why": "Recipes are approved and versioned in the recipe flow (formula know-how stays under its own right)."}
    T["recipe_items"] = {**ro, "model": ("app.models.recipe", "RecipeItem"), "key": "item_key", "view_perm": ("recipe.view",),
        "fields": {"item_key": "text", "recipe_key": "text", "line_no": "integer", "material_code": "text", "quantity": "number",
                   "unit": "text", "loss_percentage": "number", "is_optional": "bool"},
        "exporter": _recipe_items_exporter(), "why": "Recipe lines change only with the recipe's own version flow."}
    T["boms"] = {**ro, "model": ("app.models.bom", "AdvancedBOM"), "key": "bom_code", "view_perm": ("bom.view", "production.view"),
        "fields": {"bom_code": "text", "bom_name": "text", "bom_type": "text", "sku": "text", "base_qty": "number", "base_uom": "text",
                   "version_no": "text", "revision_no": "text", "is_default": "bool", "lifecycle": "text", "effective_from": "date",
                   "effective_to": "date"},
        "exporter": reader(("app.models.bom", "AdvancedBOM"),
                           ["bom_code", "bom_name", "base_qty", "base_uom", "version_no", "revision_no", "is_default", "effective_from", "effective_to"],
                           [("sku", "product_id", PROD, "sku")],
                           {"bom_type": lambda o, m: _val(o.bom_type), "lifecycle": lambda o, m: _val(o.lifecycle)}),
        "why": "BOMs are released through the BOM lifecycle."}
    T["bom_lines"] = {**ro, "model": ("app.models.bom", "AdvancedBOMLine"), "key": "line_key", "view_perm": ("bom.view",),
        "fields": {"line_key": "text", "bom_code": "text", "line_no": "integer", "component_type": "text", "item_code": "text",
                   "item_name": "text", "required_qty": "number", "required_uom": "text", "wastage_pct": "number",
                   "is_optional": "bool", "critical_component": "bool"},
        "exporter": _bom_lines_exporter(), "why": "BOM lines change only with the BOM's own lifecycle."}
    # 065 production orders
    T["production_orders"] = {**ro, "model": ("app.models.production", "ProductionOrder"), "key": "order_no",
        "view_perm": ("production.view", "production.view_all"),
        "fields": {"order_no": "text", "sku": "text", "recipe_version": "text", "bom_code": "text", "planned_quantity": "number",
                   "actual_quantity": "number", "uom": "text", "status": "text", "batch_no": "text", "target_warehouse_code": "text",
                   "scheduled_start": "date", "scheduled_end": "date", "actual_start": "date", "actual_end": "date"},
        "exporter": reader(("app.models.production", "ProductionOrder"),
                           ["order_no", "planned_quantity", "actual_quantity", "uom", "batch_no", "scheduled_start", "scheduled_end",
                            "actual_start", "actual_end"],
                           [("sku", "product_id", PROD, "sku"), ("bom_code", "bom_id", ("app.models.bom", "AdvancedBOM"), "bom_code"),
                            ("recipe_version", "recipe_id", ("app.models.recipe", "Recipe"), "version"),
                            ("target_warehouse_code", "target_warehouse_id", WH, "code")],
                           {"status": lambda o, m: _val(o.status)}),
        "why": "Production orders are planned, released, issued and closed only through the production flow (stock and cost follow)."}
    # 066 machines (read + write)
    T["machines"] = {"model": ("app.models.machine_operator", "Machine"), "key": "machine_code", "perm": ("production.edit", "maintenance.edit"),
        "view_perm": ("production.view", "maintenance.view"),
        "fields": {"machine_code": "text", "machine_name": "text", "machine_type": "text", "machine_family": "enum:MachineFamily",
                   "status": "enum:MachineStatus", "manufacturer": "text", "model_no": "text", "serial_no": "text",
                   "commission_date": "date", "rated_capacity_per_hour": "number", "capacity_uom": "text", "plant_id": "text",
                   "line_id": "text", "active_flag": "bool"},
        "required": ["machine_code", "machine_name", "machine_family"], "defaults": {}}
    # 067 maintenance orders (read + propose)
    T["maintenance_orders"] = {
        "mode": "propose", "flat": True, "model": ("app.models.maintenance", "PMWorkOrder"), "key": "wo_no",
        "perm": ("maintenance.create",), "view_perm": ("maintenance.view", "production.view"),
        "fields": {"wo_no": "text", "asset_no": "text", "plan_name": "text", "scheduled_date": "date", "status": "text",
                   "technician": "text", "started_at": "date", "completed_at": "date"},
        "required": ["wo_no", "asset_no", "plan_name", "scheduled_date"], "defaults": {},
        "validate": validate_maintenance_order, "apply": apply_maintenance_order,
        "exporter": _maintenance_exporter(),
        "why": "A maintenance order proposed from an external CMMS becomes a PENDING work order only after a second person approves."}
    # 068 QC
    T["qc_specs"] = {**ro, "model": ("app.models.quality", "QCSpecification"), "key": "spec_key", "view_perm": ("quality.view",),
        "fields": {"spec_key": "text", "spec_code": "text", "version": "integer", "name": "text", "scope_type": "text", "sku": "text",
                   "material_code": "text", "process_stage": "text", "status": "text", "effective_from": "date", "effective_to": "date"},
        "exporter": reader(("app.models.quality", "QCSpecification"),
                           ["spec_code", "version", "name", "scope_type", "process_stage", "status", "effective_from", "effective_to"],
                           [("sku", "product_id", PROD, "sku"), ("material_code", "material_id", MAT, "code")],
                           {"spec_key": lambda o, m: f"{o.spec_code}|{o.version}"}),
        "why": "QC specifications are versioned and approved in the quality flow."}
    T["qc_results"] = {**ro, "model": ("app.models.quality", "QCTestResult"), "key": "result_key", "view_perm": ("quality.view",),
        "fields": {"result_key": "text", "inspection_no": "text", "inspection_date": "date", "qc_type": "text", "decision": "text",
                   "lot_number": "text", "parameter_name": "text", "unit": "text", "numeric_value": "number", "text_value": "text",
                   "min_spec": "number", "max_spec": "number", "is_passed": "bool", "is_critical": "bool"},
        "exporter": _qc_results_exporter(), "why": "QC results are recorded in inspections; a verdict is the ERP's own."}
    # 069 warehouses, zones, locations (read + write)
    T["warehouses"] = {"model": WH, "key": "code", "perm": ("warehouses.edit", "warehouses.create"),
        "view_perm": ("inventory.view", "warehouses.view"),
        "fields": {"code": "text", "name": "text", "warehouse_type": "enum:WarehouseType", "address": "text", "city": "text",
                   "country": "text", "capacity_sqm": "number", "is_active": "bool"},
        "required": ["code", "name", "warehouse_type"], "defaults": {}}
    T["warehouse_zones"] = {"model": ("app.models.wms", "WarehouseZone"), "key": "code", "adapter_kind": "zone",
        "perm": ("warehouses.edit", "warehouses.create"), "view_perm": ("inventory.view", "warehouses.view"),
        "fields": {"code": "text", "warehouse_code": "ref", "name": "text", "zone_type": "enum:ZoneType", "description": "text",
                   "is_active": "bool"},
        "refs": {"warehouse_code": ("warehouse_id", "warehouses")}, "required": ["code", "warehouse_code", "name", "zone_type"], "defaults": {},
        "exporter": reader(("app.models.wms", "WarehouseZone"), ["code", "name", "description", "is_active"],
                           [("warehouse_code", "warehouse_id", WH, "code")], {"zone_type": lambda o, m: _val(o.zone_type)})}
    T["storage_locations"] = {"model": ("app.models.wms", "StorageLocation"), "key": "code", "adapter_kind": "location",
        "perm": ("warehouses.edit", "warehouses.create"), "view_perm": ("inventory.view", "warehouses.view"),
        "fields": {"code": "text", "zone_code": "ref", "name": "text", "barcode": "text", "location_type": "enum:LocationType",
                   "max_weight_kg": "number", "max_volume_m3": "number", "is_active": "bool", "is_blocked": "bool"},
        "refs": {"zone_code": ("zone_id", "warehouse_zones")}, "required": ["code", "zone_code", "name"], "defaults": {},
        "exporter": reader(("app.models.wms", "StorageLocation"),
                           ["code", "name", "barcode", "max_weight_kg", "max_volume_m3", "is_active", "is_blocked"],
                           [("zone_code", "zone_id", ("app.models.wms", "WarehouseZone"), "code")],
                           {"location_type": lambda o, m: _val(o.location_type)})}
    # 070 lots / serials (read)
    T["lots"] = {**ro, "model": ("app.models.inventory", "Lot"), "key": "lot_key", "view_perm": ("inventory.view", "inventory.view_all"),
        "fields": {"lot_key": "text", "lot_number": "text", "batch_number": "text", "sku": "text", "material_code": "text",
                   "supplier_code": "text", "manufacture_date": "date", "expiry_date": "date", "is_quarantine": "bool"},
        "exporter": reader(("app.models.inventory", "Lot"), ["lot_number", "batch_number", "manufacture_date", "expiry_date", "is_quarantine"],
                           [("sku", "product_id", PROD, "sku"), ("material_code", "material_id", MAT, "code"),
                            ("supplier_code", "supplier_id", SUP, "code")],
                           {"lot_key": lambda o, m: f"{m['sku'].get(o.product_id) or m['material_code'].get(o.material_id)}|{o.lot_number}"}),
        "why": "Lots are created by receipts and production; quarantine and release are quality decisions."}
    T["serial_numbers"] = {**ro, "model": ("app.models.inventory", "SerialNumber"), "key": "serial_no", "view_perm": ("inventory.view",),
        "fields": {"serial_no": "text", "sku": "text", "lot_number": "text", "warehouse_code": "text", "status": "text",
                   "warranty_expiry": "date"},
        "exporter": reader(("app.models.inventory", "SerialNumber"), ["serial_no", "warranty_expiry"],
                           [("sku", "product_id", PROD, "sku"), ("lot_number", "lot_id", ("app.models.inventory", "Lot"), "lot_number"),
                            ("warehouse_code", "warehouse_id", WH, "code")], {"status": lambda o, m: _val(o.status)}),
        "why": "Serial numbers move only with inventory documents."}
    # 071 employees (read only, HR right, switched off by default)
    T["employees"] = {**ro, "model": ("app.models.hr", "Employee"), "key": "employee_code", "view_perm": ("hr.approve", "hr.view_all"),
        "fields": {"employee_code": "text", "full_name": "text", "department": "text", "role": "text", "status": "text",
                   "hire_date": "date"},
        "exporter": reader(("app.models.hr", "Employee"), ["employee_code", "full_name", "department", "role", "hire_date"],
                           compute={"status": lambda o, m: _val(o.status)}, order_by="created_at", gate=_employees_gate),
        "gated": True, "default_enabled": False,
        "why": "Employee data is personal data (Kenya Data Protection Act): read-only, HR right, off by default, no pay or bank fields."}
    # 072 shipments (read + propose courier data)
    T["shipments"] = {
        "mode": "propose", "flat": True, "model": ("app.models.sales", "Shipment"), "key": "shipment_no",
        "perm": ("logistics.edit", "sales.edit"), "view_perm": ("logistics.view", "sales.view_all", "sales.view"),
        "fields": {"shipment_no": "text", "order_no": "text", "warehouse_code": "text", "status": "text", "scheduled_date": "date",
                   "dispatched_date": "date", "carrier": "text", "tracking_number": "text", "courier_status": "text", "note": "text"},
        "required": ["shipment_no"], "defaults": {}, "validate": validate_shipment, "apply": apply_shipment,
        "exporter": _shipment_exporter(),
        "why": "A courier update only adds carrier, tracking number and a status note after approval; dispatch, stock and proof of delivery stay in their flows."}
    # 073 distributors (read + write, like customers)
    T["distributors"] = {"model": ("app.models.distribution", "Distributor"), "key": "code", "perm": ("sales.edit", "sales.create"),
        "view_perm": ("sales.view_all", "sales.view"),
        "fields": {"code": "text", "name": "text", "contact_person": "text", "email": "email", "phone": "phone", "address": "text",
                   "city": "text", "region": "text", "territory": "text", "credit_limit": "number", "payment_terms_days": "integer",
                   "currency": "text", "status": "enum:DistributorStatus", "notes": "text"},
        "required": ["code", "name"], "defaults": {"currency": "KES"}}
    # 075 utility readings (read + write meter readings in)
    T["utility_readings"] = {"model": ("app.models.utility_management", "UtilityReading"), "key": "reading_no", "adapter_kind": "reading",
        "perm": ("utility_management.create",), "view_perm": ("utility_management.view",),
        "fields": {"reading_no": "text", "device_code": "ref", "reading_datetime": "text", "raw_value": "number",
                   "unit_of_measure": "text", "cumulative_value": "number", "source_reference": "text", "department": "text",
                   "building_area": "text", "shift_ref": "text", "batch_id": "text", "notes": "text"},
        "refs": {"device_code": ("device_id", "utility_devices")}, "required": ["reading_no", "device_code", "reading_datetime", "raw_value"],
        "defaults": {},
        "exporter": reader(("app.models.utility_management", "UtilityReading"),
                           ["reading_no", "reading_datetime", "raw_value", "unit_of_measure", "cumulative_value", "interval_consumption",
                            "is_anomaly", "source_reference"],
                           [("device_code", "device_id", ("app.models.utility_management", "UtilityDevice"), "device_code")],
                           {"quality": lambda o, m: _val(o.quality), "validated_status": lambda o, m: _val(o.validated_status)},
                           order_by="reading_datetime")}
    T["utility_devices"] = {**ro, "model": ("app.models.utility_management", "UtilityDevice"), "key": "device_code",
        "view_perm": ("utility_management.view",),
        "fields": {"device_code": "text", "name": "text", "utility_type": "text", "unit_of_measure": "text", "location": "text",
                   "is_active": "bool"},
        "exporter": reader(("app.models.utility_management", "UtilityDevice"),
                           ["device_code", "name", "unit_of_measure", "location", "is_active"],
                           compute={"utility_type": lambda o, m: _val(o.utility_type)}),
        "why": "Devices are configured in utility management; readings are what a sync adds."}

    depends = {"supplier_prices": ["suppliers", "materials"], "supplier_price_revs": ["supplier_prices"],
               "packaging_specs": ["materials"], "recipes": ["products", "boms"], "recipe_items": ["recipes", "materials"],
               "boms": ["products"], "bom_lines": ["boms"], "production_orders": ["products", "recipes", "warehouses"],
               "machines": [], "maintenance_orders": ["machines"], "qc_specs": ["products", "materials"],
               "qc_results": ["qc_specs"], "warehouses": [], "warehouse_zones": ["warehouses"],
               "storage_locations": ["warehouse_zones"], "lots": ["products", "materials", "suppliers"],
               "serial_numbers": ["products", "lots", "warehouses"], "employees": [], "shipments": ["sales_orders", "warehouses"],
               "distributors": [], "utility_devices": [], "utility_readings": ["utility_devices"]}
    return T, depends


def _recipe_items_exporter():
    async def run(db, since, limit):
        from app.models.master import Material, Product
        from app.models.recipe import Recipe, RecipeItem
        q = (select(RecipeItem, Recipe.version, Product.sku, Material.code).join(Recipe, Recipe.id == RecipeItem.recipe_id)
             .join(Product, Product.id == Recipe.product_id).join(Material, Material.id == RecipeItem.material_id)
             .order_by(RecipeItem.updated_at, RecipeItem.id))
        q = _after(q, RecipeItem.updated_at, RecipeItem.id, since)
        return [(_cur(i.updated_at, i.id), {"item_key": f"{sku}|{ver}|{i.line_no}", "recipe_key": f"{sku}|{ver}", "line_no": i.line_no,
                                "material_code": mc, "quantity": i.quantity, "unit": i.unit, "loss_percentage": i.loss_percentage,
                                "is_optional": i.is_optional}) for i, ver, sku, mc in (await db.execute(q.limit(limit))).all()]
    return run


def _bom_lines_exporter():
    async def run(db, since, limit):
        from app.models.bom import AdvancedBOM, AdvancedBOMLine
        q = (select(AdvancedBOMLine, AdvancedBOM.bom_code).join(AdvancedBOM, AdvancedBOM.id == AdvancedBOMLine.bom_id)
             .order_by(AdvancedBOMLine.updated_at, AdvancedBOMLine.id))
        q = _after(q, AdvancedBOMLine.updated_at, AdvancedBOMLine.id, since)
        return [(_cur(i.updated_at, i.id), {"line_key": f"{code}|{i.line_no}", "bom_code": code, "line_no": i.line_no,
                                "component_type": _val(i.component_type), "item_code": i.item_code, "item_name": i.item_name,
                                "required_qty": i.required_qty, "required_uom": i.required_uom, "wastage_pct": i.wastage_pct,
                                "is_optional": i.is_optional, "critical_component": i.critical_component})
                for i, code in (await db.execute(q.limit(limit))).all()]
    return run


def _maintenance_exporter():
    async def run(db, since, limit):
        from app.models.maintenance import Asset, PMPlan, PMWorkOrder
        q = (select(PMWorkOrder, PMPlan.name, Asset.asset_no).join(PMPlan, PMPlan.id == PMWorkOrder.plan_id)
             .join(Asset, Asset.id == PMPlan.asset_id).order_by(PMWorkOrder.updated_at, PMWorkOrder.id))
        q = _after(q, PMWorkOrder.updated_at, PMWorkOrder.id, since)
        return [(_cur(w.updated_at, w.id), {"wo_no": w.wo_no, "asset_no": a, "plan_name": pn, "scheduled_date": w.scheduled_date,
                                "status": _val(w.status), "technician": w.technician, "started_at": w.started_at,
                                "completed_at": w.completed_at}) for w, pn, a in (await db.execute(q.limit(limit))).all()]
    return run


def _qc_results_exporter():
    async def run(db, since, limit):
        from app.models.quality import QCInspection, QCTestResult
        q = (select(QCTestResult, QCInspection).join(QCInspection, QCInspection.id == QCTestResult.inspection_id)
             .order_by(QCTestResult.updated_at, QCTestResult.id))
        q = _after(q, QCTestResult.updated_at, QCTestResult.id, since)
        return [(_cur(r.updated_at, r.id), {"result_key": f"{i.inspection_no}|{r.parameter_name}", "inspection_no": i.inspection_no,
                                "inspection_date": i.inspection_date, "qc_type": _val(i.qc_type), "decision": _val(i.decision),
                                "lot_number": i.lot_number, "parameter_name": r.parameter_name, "unit": r.unit,
                                "numeric_value": r.numeric_value, "text_value": r.text_value, "min_spec": r.min_spec,
                                "max_spec": r.max_spec, "is_passed": r.is_passed, "is_critical": r.is_critical})
                for r, i in (await db.execute(q.limit(limit))).all()]
    return run


def _shipment_exporter():
    async def run(db, since, limit):
        from app.models.master import Warehouse
        from app.models.sales import SalesOrder, Shipment
        q = (select(Shipment, SalesOrder.order_no, Warehouse.code).join(SalesOrder, SalesOrder.id == Shipment.so_id)
             .join(Warehouse, Warehouse.id == Shipment.warehouse_id).order_by(Shipment.updated_at, Shipment.id))
        q = _after(q, Shipment.updated_at, Shipment.id, since)
        return [(_cur(s.updated_at, s.id), {"shipment_no": s.shipment_no, "order_no": o, "warehouse_code": w, "status": _val(s.status),
                                "scheduled_date": s.scheduled_date, "dispatched_date": s.dispatched_date, "carrier": s.carrier,
                                "tracking_number": s.tracking_number}) for s, o, w in (await db.execute(q.limit(limit))).all()]
    return run


SPECS, DEPENDS = _build()


# ── flat staging (propose targets that carry one row per change) ─────────────

async def stage_flat(db, sync, spec: dict, rows: list[dict], *, dry_run: bool, user: str, run, proposer: Optional[str] = None) -> dict:
    from app.models.m50_data_sso import SyncProposal
    from app.services import m50_sync as m50
    from app.services.data_sync_service import _jsonable, map_row
    user = proposer or await m50.accountable(db, sync, user)
    counts = {"propose": 0, "duplicate": 0, "error": 0, "create": 0, "update": 0, "unchanged": 0, "skip": 0, "delete": 0}
    diff, errors, seen = [], [], set()
    for i, raw in enumerate(rows, start=1):
        try:
            vals = map_row(sync, raw, spec)
            head = {k: _jsonable(v) for k, v in vals.items() if v is not None}
            cache: dict = {}
            await m50.resolve(db, {"refs": spec.get("refs") or {}}, dict(head), cache)
            await spec["validate"](db, head)
        except (ValueError, TypeError, InvalidOperation) as e:
            counts["error"] += 1
            errors.append({"row": i, "error": str(e)})
            continue
        key = str(head.get(spec["key"]) or spec["derive_key"](head))
        head[spec["key"]] = key
        if key in seen:
            counts["error"] += 1
            errors.append({"row": i, "key": key, "error": f"{key} appears twice in this file"})
            continue
        seen.add(key)
        payload = {"head": head, "lines": []}
        existing = (await db.execute(select(SyncProposal).where(SyncProposal.sync_id == sync.id, SyncProposal.key == key))).scalar_one_or_none()
        if existing is not None and existing.status in ("APPLIED", "PENDING") and existing.payload == payload:
            counts["duplicate"] += 1
            diff.append({"key": key, "action": "skip-staged", "status": existing.status})
            continue
        counts["propose"] += 1
        diff.append({"key": key, "action": "propose"})
        if not dry_run:
            if existing is None:
                db.add(SyncProposal(sync_id=sync.id, run_id=run.id, target=sync.target, key=key, payload=payload, proposed_by=user[:100]))
            else:               # a changed payload re-opens the proposal (new hash: an old approval is refused)
                existing.payload, existing.status, existing.run_id, existing.error = payload, "PENDING", run.id, None
                existing.proposed_by, existing.decided_by, existing.decided_at = user[:100], None, None
    await db.flush()
    return {"counts": counts, "diff": diff, "errors": errors}
