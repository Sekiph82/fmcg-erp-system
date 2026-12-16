"""M57.S03.T005 FormuLab adapter: an approved formula_release (contract v1.2.x) becomes a DRAFT ERP recipe.

Checks, in order (nothing is written unless all pass):
1. the payload is a valid contract `formula_release`, for the service account's own company;
2. `content_sha256` is recomputed over canonical {product, source, basis, lines} and must equal the sent digest and the approval's;
3. the approver is an IdP subject linked to an active ERP user (not a FormuLab-local id);
4. product and every material are ERP UUID + code that exist and agree (crosswalk: never by name);
5. idempotent on release_id: the same release again returns the first import; a different digest under that id is refused.
The recipe is DRAFT (version "FL<version_number>"); its composition is restricted (recipe.composition) and it needs an independent
ERP approval: the FormuLab approver cannot approve it, and approval needs a fresh second factor.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ecosystem_contract import canonical_sha256, validate


def _ts(v: str) -> datetime:
    return datetime.fromisoformat(v.replace("Z", "+00:00"))


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


async def approver_user_id(db: AsyncSession, subject: str) -> uuid.UUID:
    """The ERP user linked to an IdP subject of the company IdP (contract: approver.user_id is the IdP subject)."""
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    from app.services.ecosystem_identity import _issuer
    issuer = await _issuer(db)
    link = (await db.execute(select(IdentityLink).where(IdentityLink.issuer == issuer, IdentityLink.subject == subject))).scalar_one_or_none()
    user = await db.get(User, link.user_id) if link else None
    if user is None or not user.is_active:
        raise _err(422, "approver_not_linked", "The approver is not an IdP identity linked to an active ERP user.")
    return user.id


async def _ref(db: AsyncSession, model, ref: dict, what: str):
    row = await db.get(model, uuid.UUID(ref["id"]))
    if row is None or getattr(row, "is_active", True) is False:
        raise _err(422, "unknown_reference", f"Unknown {what}.")
    code = getattr(row, "sku", None) if model.__name__ == "Product" else getattr(row, "code", None)
    if code != ref["code"]:
        raise _err(422, "reference_code_mismatch", f"The {what} code does not match its ERP id.")
    return row


async def import_release(db: AsyncSession, doc: dict, service) -> tuple[dict, bool]:
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.master import Material, Product
    from app.models.recipe import Recipe, RecipeItem, RecipeStatus

    validate("formula_release", doc)
    if uuid.UUID(doc["company_id"]) != service.company_id:
        raise _err(403, "company_mismatch", "The release belongs to another company than this service account.")
    digest = canonical_sha256({k: doc[k] for k in ("product", "source", "basis", "lines")})
    if digest != doc["content_sha256"] or digest != doc["approval"]["content_sha256"]:
        raise _err(409, "digest_mismatch", "The release content digest does not match its content.")
    if doc["approval"]["decision"] != "approved":
        raise _err(422, "not_approved", "Only an approved formula release can be imported.")

    existing = (await db.execute(select(FormulaReleaseImport)
                                 .where(FormulaReleaseImport.release_id == uuid.UUID(doc["release_id"])))).scalar_one_or_none()
    if existing is not None:
        if existing.content_sha256 != digest:
            raise _err(409, "release_conflict", "This release id was already imported with different content.")
        return _out(existing), False

    from app.services.ecosystem_artifacts import require_ready
    await require_ready(db, doc.get("artifacts"), service.company_id)
    approver = await approver_user_id(db, doc["approval"]["approver"]["user_id"])
    product = await _ref(db, Product, doc["product"], "product")
    basis, unit = Decimal(doc["basis"]["value"]), doc["basis"]["unit"]
    total = sum(Decimal(line["percent"]) for line in doc["lines"])
    if abs(total - 100) > Decimal("0.01"):
        raise _err(422, "composition_total", "The formula lines must add up to 100 %.")
    src = doc["source"]
    version = f"FL{src['version_number']}"
    if (await db.execute(select(Recipe).where(Recipe.product_id == product.id, Recipe.version == version))).scalar_one_or_none():
        raise _err(409, "recipe_version_exists", "A recipe with this FormuLab version already exists for the product.")
    recipe = Recipe(product_id=product.id, version=version, name=f"{src['formula_code']} v{src['version_number']} (FormuLab)",
                    description=f"Imported FormuLab release {doc['release_id']} ({src['version_id']}), digest {digest}",
                    status=RecipeStatus.DRAFT, is_active=True)
    db.add(recipe)
    await db.flush()
    for n, line in enumerate(sorted(doc["lines"], key=lambda x: x.get("sequence", 0)), start=1):
        material = await _ref(db, Material, line["material"], "material")
        db.add(RecipeItem(recipe_id=recipe.id, material_id=material.id, line_no=n, unit=unit,
                          quantity=(basis * Decimal(line["percent"]) / 100).quantize(Decimal("0.0001"))))
    record = FormulaReleaseImport(
        release_id=uuid.UUID(doc["release_id"]), recipe_id=recipe.id, product_id=product.id, formula_id=src["formula_id"],
        formula_code=src["formula_code"], version_id=src["version_id"], version_number=src["version_number"],
        version_content_sha256=src.get("version_content_sha256"), content_sha256=digest,
        approver_subject=doc["approval"]["approver"]["user_id"], approver_user_id=approver,
        approved_at=_ts(doc["approval"]["decided_at"]), released_at=_ts(doc["released_at"]), service_account_id=service.id,
        shelf_life_days=doc.get("shelf_life_days"), approved_claims=doc.get("approved_claims"))
    db.add(record)
    await db.flush()
    from app.services.formulab_reconciliation import composition_fingerprint   # C5: what was released = what is produced
    record.composition_sha256 = composition_fingerprint((await db.execute(select(RecipeItem).where(RecipeItem.recipe_id == recipe.id))).scalars().all())
    await _link_sds(db, doc, product, record)
    from app.services import claims_service   # M60 C3: the product's approved claims follow the latest release
    await claims_service.apply_release(db, product.id, record.release_id, doc, record.released_at)
    return _out(record), True


async def _link_sds(db: AsyncSession, doc: dict, product, record) -> None:
    """M60 (INT-120): the release's artifact of kind `sds` is the final finished-product SDS PDF: it becomes the product's SDS
    record (source formulab). The same file or an older revision than the current one is skipped, not an import failure."""
    from app.services.sds_service import SdsError, register_sds
    for art in doc.get("artifacts") or []:
        if art.get("kind") != "sds":
            continue
        try:
            await register_sds(db, product_id=product.id, source="formulab", language=art.get("language") or "en",
                               revision_date=date.fromisoformat(art.get("revision_date") or doc["released_at"][:10]),
                               artifact_id=uuid.UUID(art["artifact_id"]), content_sha256=art["content_sha256"],
                               file_name=art["file_name"], formula_release_import_id=record.id, commit=False)
        except SdsError as exc:
            if exc.status != 409:
                raise _err(422, "sds_artifact_refused", str(exc))


def _out(r) -> dict:
    return {"release_id": str(r.release_id), "recipe_id": str(r.recipe_id), "status": "DRAFT", "content_sha256": r.content_sha256,
            "source_version_id": r.version_id, "approver_user_id": str(r.approver_user_id)}


async def imported_formula(db: AsyncSession, recipe_id):
    from app.models.ecosystem_imports import FormulaReleaseImport
    return (await db.execute(select(FormulaReleaseImport).where(FormulaReleaseImport.recipe_id == recipe_id))).scalar_one_or_none()
