"""M60 INT-018: an approved bom.propose_draft creates a real DRAFT BOM (never released) and returns its id as record_id.

bom_kind packaging -> BOM type PACKAGING (lines are packaging items); product -> FORMULA. The parent is the ERP product (id and SKU
must both match), every line an ERP material/packaging item (id and code must both match; packaging_item must be a PACKAGING
material). Line quantities are converted exactly into the item's ERP unit (422 unit_mismatch across dimensions). The source system
and revision are kept in the BOM notes so the DRAFT stays traceable to the proposal.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

ERP_BASE_UOM = {"pcs": "PCS", "kg": "KG", "g": "G", "L": "L", "mL": "ML", "t": "T", "mg": "MG"}


def _bad(code: str, message: str) -> HTTPException:
    return HTTPException(422, detail={"code": code, "message": message})


async def create_draft(db: AsyncSession, cmd, user_id) -> uuid.UUID:
    from app.models.bom import (AdvancedBOM, AdvancedBOMLine, BOMLifecycle, BOMType, BasisType, ComponentType, ItemLinkType)
    from app.models.master import Material, MaterialType, Product
    from app.services import ecosystem_stock as es
    from app.services.ecosystem_contract import validate
    p = cmd.payload
    try:
        validate("bom_propose_draft_payload", p)
    except HTTPException:
        raise _bad("invalid_bom", "The proposal is not a valid contract BOM draft.")
    parent = await db.get(Product, uuid.UUID(p["parent"]["id"]))
    if parent is None or parent.sku != p["parent"]["code"]:
        raise _bad("erp_record_mismatch", "No ERP product has exactly this parent id and code.")
    nos = [ln["line_no"] for ln in p["lines"]]
    if len(set(nos)) != len(nos):
        raise _bad("invalid_bom", "BOM line numbers must be unique.")
    packaging = p["bom_kind"] == "packaging"
    lines = []
    for ln in p["lines"]:
        mat = await db.get(Material, uuid.UUID(ln["item"]["id"]))
        if mat is None or mat.code != ln["item"]["code"]:
            raise _bad("erp_record_mismatch", f"Line {ln['line_no']}: no ERP material has exactly this id and code.")
        is_pack = mat.material_type == MaterialType.PACKAGING
        if (ln["item_kind"] == "packaging_item") != is_pack:
            raise _bad("invalid_bom", f"Line {ln['line_no']}: item_kind does not match the ERP material type.")
        try:
            qty = es.convert_exact(Decimal(ln["quantity"]["value"]), ln["quantity"]["unit"], mat.uom)
        except Exception as exc:                       # CommandError (unit_mismatch) -> a staff-facing refusal
            raise _bad("unit_mismatch", getattr(exc, "detail", str(exc))) from exc
        lines.append((ln, mat, qty, is_pack))
    base = p["basis"]
    code = f"{parent.sku}-{'PK' if packaging else 'FM'}-{str(cmd.id)[:8].upper()}"
    note = (f"Proposed by {p['source']['system']} revision {p['source']['revision_id']}"
            + (f" (release {p['source']['release_id']})" if p["source"].get("release_id") else "") + f"; command {cmd.id}."
            + (f" {p['notes']}" if p.get("notes") else ""))
    bom = AdvancedBOM(id=uuid.uuid4(), bom_code=code[:80], bom_name=f"{parent.name} {'packaging' if packaging else 'formula'} (proposal)"[:255],
                      bom_type=BOMType.PACKAGING if packaging else BOMType.FORMULA, product_id=parent.id, product_name=parent.name,
                      base_qty=Decimal(base["value"]), base_uom=ERP_BASE_UOM.get(base["unit"], base["unit"].upper())[:20],
                      lifecycle=BOMLifecycle.DRAFT, is_default=False, created_by_id=user_id, notes=note)
    db.add(bom)
    await db.flush()
    for ln, mat, qty, is_pack in lines:
        db.add(AdvancedBOMLine(bom_id=bom.id, line_no=ln["line_no"], component_type=ComponentType.PACKAGING if is_pack else ComponentType.RAW,
                               item_type=ItemLinkType.MATERIAL, item_id=mat.id, item_name=mat.name, item_code=mat.code,
                               required_qty=qty, required_uom=getattr(mat.uom, "value", str(mat.uom)), basis_type=BasisType.PER_BATCH,
                               wastage_pct=Decimal(ln.get("scrap_percent") or 0), notes=ln.get("source_ref")))
    await db.flush()
    return bom.id
