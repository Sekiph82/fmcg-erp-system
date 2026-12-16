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


async def _packaging_spec_link(db: AsyncSession, ln: dict, mat) -> str | None:
    """M60 INT-125: a packaging BOM line is tied to the ERP-approved PackLab spec of its packaging item.

    source_ref names a spec revision -> that revision must be imported and APPROVED for this item. Without source_ref the latest
    APPROVED spec of the item is used. An item that has PackLab specs but none approved is refused; an item with no PackLab spec at
    all (e.g. a bought-in label) stays unlinked. The line notes keep the spec revision and its content sha256."""
    from app.models.ecosystem_packaging import PackagingSpec
    specs = (await db.execute(select(PackagingSpec).where(PackagingSpec.material_id == mat.id)
                              .order_by(PackagingSpec.approved_at.desc().nulls_last(), PackagingSpec.imported_at.desc()))).scalars().all()
    ref = ln.get("source_ref")
    if ref:
        spec = next((x for x in specs if x.source_revision_id == ref), None)
    else:
        spec = next((x for x in specs if x.status == "APPROVED"), None)
        if spec is None and not specs:
            return None
    if spec is None or spec.status != "APPROVED":
        raise _bad("packaging_spec_not_approved",
                   f"Line {ln['line_no']}: {mat.code} has no ERP-approved PackLab packaging spec"
                   + (f" for revision {ref}." if ref else "."))
    return f"PackLab spec {spec.source_revision_id}; sha256 {spec.content_sha256}"


# contract error code for each ERP refusal of a BOM proposal (at submit time and at approval time)
CONTRACT_CODES = {"invalid_bom": "validation_failed", "erp_record_mismatch": "not_found", "unit_mismatch": "unit_mismatch",
                  "packaging_spec_not_approved": "packaging_spec_not_approved"}


async def check_draft(db: AsyncSession, p: dict):
    """Every check the DRAFT BOM needs, without writing anything. Runs when the proposal arrives (so the proposer learns at once)
    and again at approval (the ERP may have changed in between)."""
    from app.models.master import Material, MaterialType, Product
    from app.services import ecosystem_stock as es
    from app.services.ecosystem_contract import validate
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
        spec_note = await _packaging_spec_link(db, ln, mat) if (packaging and is_pack) else None
        lines.append((ln, mat, qty, is_pack, spec_note))
    return parent, packaging, lines


async def create_draft(db: AsyncSession, cmd, user_id) -> uuid.UUID:
    from app.models.bom import (AdvancedBOM, AdvancedBOMLine, BOMLifecycle, BOMType, BasisType, ComponentType, ItemLinkType)
    p = cmd.payload
    parent, packaging, lines = await check_draft(db, p)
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
    for ln, mat, qty, is_pack, spec_note in lines:
        db.add(AdvancedBOMLine(bom_id=bom.id, line_no=ln["line_no"], component_type=ComponentType.PACKAGING if is_pack else ComponentType.RAW,
                               item_type=ItemLinkType.MATERIAL, item_id=mat.id, item_name=mat.name, item_code=mat.code,
                               required_qty=qty, required_uom=getattr(mat.uom, "value", str(mat.uom)), basis_type=BasisType.PER_BATCH,
                               wastage_pct=Decimal(ln.get("scrap_percent") or 0), notes=spec_note or ln.get("source_ref")))
    await db.flush()
    return bom.id
