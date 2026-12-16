"""M60 (INT-123 / C4): pilot production of a FormuLab release in the ERP.

A PILOT production order (order_type) runs the imported DRAFT recipe in a small batch; its output lot is quarantined (never sellable).
Measurements (actual yield, pH, viscosity, density, appearance, scrap ...) are recorded with units and limits; the QA approver closes
the pilot with a verdict, which publishes the immutable `pilot_batch_result` (feed entity, FormuLab reads it). Precondition: the
ERP's own approval of the imported recipe for regular production needs a passed pilot, or a QA waiver with a mandatory reason
(only when the formula content equals an already approved recipe of the product: e.g. an equivalent-spec supplier swap), audited.
Missing measurement = absent, never 0."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

VERDICTS = ("passed", "passed_with_deviations", "failed")
PASS_VERDICTS = ("passed", "passed_with_deviations")
ATTR = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MIN_WAIVER_REASON = 20


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


def _z(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _dec(v) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def clean_measurement(m: dict) -> dict:
    """One measurement: attribute, value (decimal string or text), unit, limits; in_spec computed from numeric limits."""
    attr = str(m.get("attribute") or "").strip().lower()
    if not ATTR.match(attr):
        raise _err(422, "bad_attribute", "attribute must be a lower-case code such as ph, viscosity, density, appearance.")
    value = m.get("value")
    if value is None or str(value).strip() == "":
        raise _err(422, "missing_value", f"{attr}: a measurement without a value is not recorded (absent, never 0).")
    out = {"attribute": attr, "value": str(value).strip()}
    for k in ("unit", "method", "spindle", "speed"):
        if m.get(k) not in (None, ""):
            out[k] = str(m[k])
    for k in ("temperature_c", "spec_min", "spec_max"):
        if m.get(k) not in (None, ""):
            d = _dec(m[k])
            if d is None:
                raise _err(422, "bad_number", f"{attr}.{k} must be a number.")
            out[k] = str(d)
    num = _dec(out["value"])
    lo, hi = _dec(out.get("spec_min")), _dec(out.get("spec_max"))
    if lo is not None and hi is not None and lo > hi:
        raise _err(422, "bad_limits", f"{attr}: spec_min is above spec_max.")
    if (lo is not None or hi is not None):
        if num is None:
            raise _err(422, "bad_value", f"{attr}: a value with numeric limits must be a number.")
        if not out.get("unit"):
            raise _err(422, "unit_required", f"{attr}: a unit is required with limits.")
        out["in_spec"] = (lo is None or num >= lo) and (hi is None or num <= hi)
    elif m.get("in_spec") is not None:
        out["in_spec"] = bool(m["in_spec"])
    if num is not None and not out.get("unit") and out["attribute"] != "appearance":
        raise _err(422, "unit_required", f"{attr}: a numeric measurement needs a unit.")
    return out


async def release_import_of(db: AsyncSession, recipe_id):
    from app.services.formula_import import imported_formula
    return await imported_formula(db, recipe_id)


DEFAULT_MAX_KG = Decimal("250")
DEFAULT_MAX_PCS = Decimal("2000")
_TO_KG = {"KG": Decimal("1"), "G": Decimal("0.001")}
_TO_LITRE = {"L": Decimal("1"), "ML": Decimal("0.001")}


async def get_limits(db: AsyncSession) -> dict:
    """The company's pilot batch maximum (owner default 250 kg or 2000 pcs when the company set none)."""
    from app.models.formula_chain import PilotBatchLimit
    row = (await db.execute(select(PilotBatchLimit))).scalars().first()
    return {"max_mass_kg": row.max_mass_kg if row else DEFAULT_MAX_KG, "max_count_pcs": row.max_count_pcs if row else DEFAULT_MAX_PCS,
            "is_default": row is None}


async def set_limits(db: AsyncSession, user_id, max_mass_kg, max_count_pcs) -> dict:
    from app.models.formula_chain import PilotBatchLimit
    kg, pcs = _dec(max_mass_kg), _dec(max_count_pcs)
    if kg is None or pcs is None or kg <= 0 or pcs <= 0:
        raise _err(422, "bad_pilot_limit", "The pilot limits must be positive numbers.")
    row = (await db.execute(select(PilotBatchLimit).with_for_update())).scalars().first()
    if row is None:
        row = PilotBatchLimit(max_mass_kg=kg, max_count_pcs=pcs, updated_by_id=user_id)
        db.add(row)
    else:
        row.max_mass_kg, row.max_count_pcs, row.updated_by_id = kg, pcs, user_id
    await db.flush()
    return await get_limits(db)


async def _density_kg_per_l(db: AsyncSession, product_id) -> Decimal:
    """kg per litre of the product: its active conversion profile density (g/mL = kg/L), else 1 (1 L counts as 1 kg)."""
    from app.models.bom import BOMConversionProfile as C
    row = (await db.execute(select(C.density_g_per_ml).where(
        C.is_active.is_(True), C.density_g_per_ml.is_not(None), C.density_g_per_ml > 0,
        (C.target_product_id == product_id) | (C.source_product_id == product_id)).order_by(C.created_at.desc()))).first()
    return Decimal(row[0]) if row else Decimal("1")


async def check_batch_size(db: AsyncSession, data) -> None:
    """A pilot is a small development batch: above the company limit (mass in kg, or a count in pieces) it is refused."""
    from app.models.master import Product
    uom = str(getattr(data.uom, "value", data.uom)).strip().upper()
    qty = Decimal(str(data.planned_quantity))
    limits = await get_limits(db)
    if uom in _TO_KG or uom in _TO_LITRE:
        kg = qty * _TO_KG[uom] if uom in _TO_KG else qty * _TO_LITRE[uom] * await _density_kg_per_l(db, data.product_id)
        if kg > limits["max_mass_kg"]:
            raise _err(422, "pilot_batch_too_large",
                       f"A pilot batch may not exceed {limits['max_mass_kg'].normalize():f} kg: this order is {kg.normalize():f} kg.")
        return
    pcs = qty
    if uom == "CARTON":
        pcs = qty * ((await db.get(Product, data.product_id)).units_per_carton or 1)
    elif uom != "PCS":
        raise _err(422, "pilot_uom_unsupported", "A pilot order is planned in kg, g, L, mL, pcs or cartons.")
    if pcs > limits["max_count_pcs"]:
        raise _err(422, "pilot_batch_too_large",
                   f"A pilot batch may not exceed {limits['max_count_pcs'].normalize():f} pcs: this order is {pcs.normalize():f} pcs.")


async def validate_pilot_order(db: AsyncSession, data) -> None:
    """PILOT creation: the recipe must be an imported FormuLab release recipe (DRAFT, or already approved) of the same product."""
    from app.models.recipe import Recipe, RecipeStatus
    recipe = await db.get(Recipe, data.recipe_id)
    if recipe is None or recipe.product_id != data.product_id:
        raise _err(422, "recipe_mismatch", "The recipe does not exist or belongs to another product.")
    if await release_import_of(db, recipe.id) is None:
        raise _err(422, "not_a_release_recipe", "A pilot order needs the recipe imported from a FormuLab release.")
    if recipe.status == RecipeStatus.OBSOLETE:
        raise _err(422, "recipe_obsolete", "An obsolete recipe cannot be piloted.")
    await check_batch_size(db, data)


async def _order(db: AsyncSession, order_id, lock: bool = False):
    from app.models.production import ProductionOrder
    q = select(ProductionOrder).where(ProductionOrder.id == order_id)
    row = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if row is None:
        raise _err(404, "order_not_found", "Production order not found.")
    if row.order_type != "PILOT":
        raise _err(422, "not_a_pilot_order", "This production order is not a PILOT order.")
    return row


async def _record(db: AsyncSession, order, user_id, create: bool = True):
    from app.models.formula_chain import PilotBatchRecord
    rec = (await db.execute(select(PilotBatchRecord).where(PilotBatchRecord.production_order_id == order.id).with_for_update())
           ).scalar_one_or_none()
    if rec is None and create:
        imp = await release_import_of(db, order.recipe_id)
        if imp is None:
            raise _err(422, "not_a_release_recipe", "The order's recipe is not an imported FormuLab release.")
        rec = PilotBatchRecord(production_order_id=order.id, release_import_id=imp.id, measurements=[], created_by_id=user_id)
        db.add(rec)
        await db.flush()
    return rec


async def record_measurements(db: AsyncSession, order_id, measurements: list[dict], user_id, *, scrap_qty=None, scrap_uom=None,
                              scrap_reason=None, notes=None) -> dict:
    """Replace the batch's measurements (all with units and limits) and scrap; allowed while the pilot is running or finished,
    until the QA approval closes it."""
    from app.models.production import ProductionOrderStatus
    order = await _order(db, order_id, lock=True)
    if order.status not in (ProductionOrderStatus.IN_PROGRESS, ProductionOrderStatus.COMPLETED):
        raise _err(409, "pilot_not_running", "Measurements are recorded once the pilot order has started.")
    rec = await _record(db, order, user_id)
    if rec.status != "open":
        raise _err(409, "pilot_closed", "The pilot is approved and closed; its result is immutable.")
    cleaned = [clean_measurement(m) for m in measurements]
    names = [m["attribute"] + "|" + m.get("method", "") + "|" + m.get("temperature_c", "") for m in cleaned]
    if len(set(names)) != len(names):
        raise _err(422, "duplicate_measurement", "The same attribute (method/temperature) is listed twice.")
    rec.measurements = cleaned
    if scrap_qty is not None:
        d = _dec(scrap_qty)
        if d is None or d < 0 or not scrap_uom:
            raise _err(422, "bad_scrap", "Scrap needs a non-negative quantity and a unit.")
        rec.scrap_qty, rec.scrap_uom = d, scrap_uom
    if scrap_reason is not None:
        rec.scrap_reason = scrap_reason
    if notes is not None:
        rec.notes = notes
    await db.flush()
    return view(rec)


def view(rec) -> dict:
    return {"production_order_id": str(rec.production_order_id), "release_import_id": str(rec.release_import_id),
            "status": rec.status, "measurements": rec.measurements or [],
            "scrap": {"value": str(rec.scrap_qty), "unit": rec.scrap_uom} if rec.scrap_qty is not None else None,
            "scrap_reason": rec.scrap_reason, "notes": rec.notes}


async def _approver_identity(db: AsyncSession, user) -> dict:
    from app.models.ecosystem_identity import IdentityLink
    from app.services.ecosystem_identity import _issuer
    try:
        issuer = await _issuer(db)
    except HTTPException:          # no company IdP configured: the person is identified by the ERP user id
        issuer = None
    link = (await db.execute(select(IdentityLink).where(IdentityLink.user_id == user.id, IdentityLink.issuer == issuer)
                             )).scalars().first() if issuer else None
    roles = sorted(r.name for r in (getattr(user, "roles", None) or []))
    return {"subject": link.subject if link else f"erp-user:{user.id}", "name": user.full_name,
            "role": roles[0] if roles else ("superuser" if user.is_superuser else "user")}


async def approve_pilot(db: AsyncSession, order_id, verdict: str, user, *, notes: Optional[str] = None) -> dict:
    """The QA approver closes the pilot: verdict + measurements become the immutable published result."""
    from app.models.formula_chain import PilotBatchResult
    from app.models.production import ProductionOrderStatus
    if verdict not in VERDICTS:
        raise _err(422, "bad_verdict", f"verdict must be one of {', '.join(VERDICTS)}.")
    order = await _order(db, order_id, lock=True)
    if order.status != ProductionOrderStatus.COMPLETED or order.actual_quantity is None:
        raise _err(409, "pilot_not_completed", "The pilot order must be completed (actual quantity booked) before approval.")
    if order.created_by == user.id:
        raise _err(403, "independent_approval_required", "The person who created the pilot order cannot approve its result.")
    rec = await _record(db, order, user.id, create=False)
    if rec is None or not rec.measurements:
        raise _err(422, "no_measurements", "Record the pilot measurements before approval.")
    if rec.status != "open":
        raise _err(409, "pilot_closed", "The pilot is already approved.")
    out_of_spec = [m["attribute"] for m in rec.measurements if m.get("in_spec") is False]
    if out_of_spec and verdict == "passed":
        raise _err(422, "verdict_contradicts_measurements",
                   f"Measurements out of specification ({', '.join(out_of_spec)}): the verdict cannot be 'passed'.")
    if verdict == "passed_with_deviations" and not (notes or rec.notes):
        raise _err(422, "deviation_note_required", "passed_with_deviations needs a note describing the deviations.")
    planned, actual = Decimal(order.planned_quantity), Decimal(order.actual_quantity)
    from app.models.ecosystem_imports import FormulaReleaseImport
    imp = await db.get(FormulaReleaseImport, rec.release_import_id)
    result = PilotBatchResult(
        record_id=rec.id, release_id=imp.release_id, release_import_id=imp.id, production_order_id=order.id,
        production_order_no=order.order_no, batch_no=order.batch_no,
        planned={"value": str(planned.normalize() if planned == planned.to_integral() else planned), "unit": order.uom},
        actual={"value": str(actual), "unit": order.uom},
        yield_pct=str((actual / planned * 100).quantize(Decimal("0.01"))) if planned else "0.00",
        scrap={"value": str(rec.scrap_qty), "unit": rec.scrap_uom} if rec.scrap_qty is not None else None,
        scrap_reason=rec.scrap_reason, measurements=rec.measurements, verdict=verdict, notes=notes or rec.notes,
        approver=await _approver_identity(db, user), approver_user_id=user.id, approved_at=_z())
    db.add(result)
    rec.status = "approved"
    from app.crud.audit import log_event
    await log_event(db, event_type="PILOT_BATCH_APPROVED", actor_id=user.id, module="production", target_type="production_order",
                    target_id=str(order.id), target_name=order.order_no,
                    after_value={"release_id": str(imp.release_id), "verdict": verdict})
    await db.flush()
    return result_view(result)


def result_view(r) -> dict:
    return {"id": str(r.id), "release_id": str(r.release_id), "production_order_id": str(r.production_order_id),
            "production_order_no": r.production_order_no, "batch_no": r.batch_no, "planned": r.planned, "actual": r.actual,
            "yield_pct": r.yield_pct, "scrap": r.scrap, "scrap_reason": r.scrap_reason, "measurements": r.measurements,
            "verdict": r.verdict, "notes": r.notes, "approver": r.approver, "approved_at": r.approved_at}


# ── the precondition for approving the recipe for regular production ─────────────────────────────────────────────

async def gate_status(db: AsyncSession, imp) -> dict:
    from app.models.formula_chain import PilotBatchResult
    res = (await db.execute(select(PilotBatchResult).where(PilotBatchResult.release_import_id == imp.id)
                            .order_by(PilotBatchResult.created_at.desc()))).scalars().all()
    passed = next((r for r in res if r.verdict in PASS_VERDICTS), None)
    return {"release_id": str(imp.release_id), "pilot_passed": passed is not None,
            "pilot_results": [{"production_order_no": r.production_order_no, "verdict": r.verdict, "approved_at": r.approved_at} for r in res],
            "waiver": imp.pilot_waiver, "satisfied": passed is not None or bool(imp.pilot_waiver)}


async def require_pilot(db: AsyncSession, imp) -> None:
    g = await gate_status(db, imp)
    if not g["satisfied"]:
        raise _err(409, "pilot_required", "Approve this release for regular production only after a passed pilot batch "
                                           "(or a QA waiver with a reason for a minor change).")


async def _composition(db: AsyncSession, recipe_id) -> dict:
    from app.models.recipe import RecipeItem
    rows = (await db.execute(select(RecipeItem.material_id, RecipeItem.quantity, RecipeItem.unit).where(RecipeItem.recipe_id == recipe_id))).all()
    return {str(m): (Decimal(q).quantize(Decimal("0.0001")), u) for m, q, u in rows}


async def waive_pilot(db: AsyncSession, recipe_id, user, reason: str) -> dict:
    """QA manager waives the pilot for a minor change: only when the composition equals an already approved recipe of the same
    product (same materials, same quantities); a reason is mandatory; audited."""
    from app.models.recipe import Recipe, RecipeStatus
    reason = (reason or "").strip()
    if len(reason) < MIN_WAIVER_REASON:
        raise _err(422, "reason_required", f"A waiver reason of at least {MIN_WAIVER_REASON} characters is mandatory.")
    recipe = await db.get(Recipe, recipe_id)
    imp = await release_import_of(db, recipe_id) if recipe else None
    if imp is None:
        raise _err(404, "not_a_release_recipe", "No imported FormuLab release for this recipe.")
    if recipe.status != RecipeStatus.DRAFT:
        raise _err(409, "recipe_not_draft", "Only a DRAFT release recipe needs a pilot decision.")
    if imp.pilot_waiver:
        raise _err(409, "already_waived", "The pilot is already waived for this release.")
    mine = await _composition(db, recipe_id)
    peers = (await db.execute(select(Recipe.id).where(Recipe.product_id == recipe.product_id, Recipe.status == RecipeStatus.APPROVED,
                                                      Recipe.id != recipe_id))).scalars().all()
    if not any([await _composition(db, p) == mine for p in peers]):
        raise _err(409, "waiver_not_allowed", "A waiver is only possible when the formula content equals an approved recipe of "
                                              "this product; a changed formula needs a pilot batch.")
    who = await _approver_identity(db, user)
    imp.pilot_waiver = {"by": who["subject"], "name": who["name"], "role": who["role"], "reason": reason, "at": _z()}
    from app.crud.audit import log_event
    await log_event(db, event_type="PILOT_WAIVED", actor_id=user.id, module="production", target_type="formula_release",
                    target_id=str(imp.release_id), target_name=imp.formula_code, after_value=imp.pilot_waiver)
    await db.flush()
    return imp.pilot_waiver


async def record_decision(db: AsyncSession, imp, status: str, user, reason: Optional[str] = None) -> None:
    """Release decision for the feed entity formula_release_decision (imported -> approved | rejected)."""
    who = await _approver_identity(db, user)
    imp.status, imp.decided_by, imp.decided_at, imp.reason = status, who["subject"], _z(), reason
    await db.flush()
