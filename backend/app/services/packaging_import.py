"""M57.S03.T006 PackLab adapter: a validated packaging_spec_release (contract 1.2.x) becomes a DRAFT ERP packaging specification.

- valid contract payload (estimated/unknown geometry and undocumented `designed` dimensions are refused by the contract schema);
- the digest is recomputed with the 1.2.0/1.2.1 rule (the release without release_id, released_at, approval and content_sha256,
  artifacts as the sorted list of their digests, `"artifacts": []` when none) and must equal the sent and the approval digest;
- approver = IdP subject linked to an ERP user; packaging item = ERP material UUID + code; idempotent on release_id.
- ERP gate: approval by another person than the PackLab approver, with a fresh second factor; a spec with a `designed` dimension
  cannot be approved for production before first-article QC evidence measures every designed dimension metric_verified.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.ecosystem_contract import canonical_sha256, validate
from app.services.formula_import import _err, _ref, _ts, approver_user_id

_NOT_DIGESTED = ("release_id", "released_at", "approval", "content_sha256")


def release_digest(doc: dict) -> tuple[dict, str]:
    body = {k: v for k, v in doc.items() if k not in _NOT_DIGESTED}
    body["artifacts"] = sorted(a["content_sha256"] for a in doc.get("artifacts") or [])
    return body, canonical_sha256(body)


async def import_release(db: AsyncSession, doc: dict, service) -> tuple[dict, bool]:
    from app.models.ecosystem_packaging import PackagingSpec
    from app.models.master import Material

    validate("packaging_spec_release", doc)
    if uuid.UUID(doc["company_id"]) != service.company_id:
        raise _err(403, "company_mismatch", "The release belongs to another company than this service account.")
    body, digest = release_digest(doc)
    if digest != doc["content_sha256"] or digest != doc["approval"]["content_sha256"]:
        raise _err(409, "digest_mismatch", "The release content digest does not match its content.")
    if doc["approval"]["decision"] != "approved":
        raise _err(422, "not_approved", "Only an approved packaging release can be imported.")
    existing = (await db.execute(select(PackagingSpec).where(PackagingSpec.release_id == uuid.UUID(doc["release_id"])))).scalar_one_or_none()
    if existing is not None:
        if existing.content_sha256 != digest:
            raise _err(409, "release_conflict", "This release id was already imported with different content.")
        return out(existing), False
    from app.services.ecosystem_artifacts import require_ready
    await require_ready(db, doc.get("artifacts"), service.company_id)
    approver = await approver_user_id(db, doc["approval"]["approver"]["user_id"])
    item = await _ref(db, Material, doc["packaging_item"], "packaging item")
    designed = sum(1 for d in doc["dimensions"] if d["evidence"]["provenance"] == "designed")
    spec = PackagingSpec(release_id=uuid.UUID(doc["release_id"]), material_id=item.id, source_asset_id=doc["source"]["asset_id"],
                         source_revision_id=doc["source"]["revision_id"], family=doc["family"], dimensions=doc["dimensions"],
                         release_body=body, content_sha256=digest, status="DRAFT", needs_first_article=designed,
                         approver_subject=doc["approval"]["approver"]["user_id"], source_approver_user_id=approver,
                         released_at=_ts(doc["released_at"]), service_account_id=service.id)
    db.add(spec)
    await db.flush()
    return out(spec), True


def out(s) -> dict:
    return {"id": str(s.id), "release_id": str(s.release_id), "material_id": str(s.material_id), "status": s.status,
            "family": s.family, "content_sha256": s.content_sha256, "source_revision_id": s.source_revision_id,
            "designed_dimensions": s.needs_first_article, "first_article_recorded": s.first_article is not None,
            "approved_by": str(s.approved_by) if s.approved_by else None}


def _in_tolerance(dim: dict, measured: Decimal) -> bool:
    nominal = Decimal(dim["nominal"]["value"])
    minus = Decimal(dim.get("tolerance_minus", {}).get("value", "0"))
    plus = Decimal(dim.get("tolerance_plus", {}).get("value", "0"))
    return nominal - minus <= measured <= nominal + plus


def record_first_article(spec, measurements: list[dict], user_id, reference: str) -> None:
    """Every designed dimension measured metric_verified (calibrated instrument) and inside its design tolerance."""
    if spec.status != "DRAFT":
        raise _err(409, "spec_not_draft", "First-article evidence is recorded before the specification is approved.")
    by_name = {m["name"]: m for m in measurements}
    for dim in (d for d in spec.dimensions if d["evidence"]["provenance"] == "designed"):
        m = by_name.get(dim["name"])
        if m is None or m.get("scale_state") != "metric_verified" or not m.get("calibration_ref"):
            raise _err(422, "first_article_incomplete",
                       "Every designed dimension needs a metric_verified measurement with a calibration reference.")
        if m.get("unit") != dim["nominal"]["unit"] or not _in_tolerance(dim, Decimal(str(m["value"]))):
            raise _err(422, "first_article_out_of_tolerance", "A first-article measurement is outside the design tolerance.")
    spec.first_article = {"reference": reference, "measurements": measurements}
    spec.first_article_by, spec.first_article_at = user_id, datetime.now(timezone.utc)


def approve(spec, user_id) -> None:
    if spec.status != "DRAFT":
        raise _err(409, "spec_not_draft", "Only a DRAFT packaging specification can be approved.")
    if user_id == spec.source_approver_user_id:
        raise _err(403, "independent_approval_required", "The PackLab approver cannot also approve the ERP specification.")
    if spec.needs_first_article and spec.first_article is None:
        raise _err(409, "first_article_required",
                   "Designed dimensions need first-article metric_verified QC evidence before production approval.")
    spec.status, spec.approved_by, spec.approved_at = "APPROVED", user_id, datetime.now(timezone.utc)
