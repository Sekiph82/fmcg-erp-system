"""M60 (INT-122 / C3): approved claims of a product, routed to every place a claim can be shown or written.

The product master keeps the claims of the LATEST FormuLab release (`approved_claim_details`, or the plain `approved_claims`
strings). Same for every market. A claim a later release no longer lists, or lists in `revoked_claims`, is withdrawn. Uses:
(a) Shop / CONNECT product text shows only approved claims (`public_text`); (b) marketing AI copy gets the approved claims as the only
allowed claims and a guard blocks claim sentences that are not on the list or that use a withdrawn claim (`review_findings`);
(c) a claims change asks for a label text update (Brand Vault `request_label_text_update` hook, else an internal flag + notice);
(d) sales sheets / catalogue read `approved_texts`. Withdrawal flags every active use to the brand manager."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.product_claims import ClaimUseFlag, ProductClaim

_WS = re.compile(r"\s+")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
NUMBER_CLAIM = re.compile(r"\d+\s*(%|percent|x\b|times)|#1|number one|best|cheapest|healthiest|guarantee", re.I)


def norm(text: str) -> str:
    return _WS.sub(" ", (text or "").strip().lower()).strip(" .!")[:300]


def _details(doc: dict) -> list[dict]:
    d = doc.get("approved_claim_details")
    if d:
        return [{"claim": x["claim"].strip(), "status": x["status"], "conditions": x.get("conditions") or []} for x in d]
    return [{"claim": c.strip(), "status": "supported", "conditions": []} for c in doc.get("approved_claims") or [] if c.strip()]


async def apply_release(db: AsyncSession, product_id, release_id, doc: dict, released_at: datetime) -> dict:
    """Make this release's claims the product's claims (only when it is the latest release of the product by released_at)."""
    from app.models.ecosystem_imports import FormulaReleaseImport
    newest = (await db.execute(select(FormulaReleaseImport.released_at).where(FormulaReleaseImport.product_id == product_id)
                               .order_by(FormulaReleaseImport.released_at.desc()).limit(1))).scalar_one_or_none()
    if newest is not None and released_at < newest:
        return {"applied": False, "reason": "older_release"}
    listed = {norm(d["claim"]): d for d in _details(doc)}
    for rev in doc.get("revoked_claims") or []:
        listed.pop(norm(rev), None)
    rows = {r.claim_key: r for r in (await db.execute(select(ProductClaim).where(ProductClaim.product_id == product_id))).scalars()}
    added, changed, withdrawn = [], [], []
    now = datetime.now(timezone.utc)
    for key, d in listed.items():
        row = rows.get(key)
        if row is None:
            db.add(ProductClaim(product_id=product_id, claim_key=key, claim_text=d["claim"][:300], status_detail=d["status"],
                                conditions=d["conditions"], first_release_id=release_id, last_release_id=release_id))
            added.append(d["claim"])
        else:
            if row.status == "withdrawn" or row.status_detail != d["status"] or (row.conditions or []) != d["conditions"]:
                row.version += 1
                changed.append(d["claim"])
            row.status, row.status_detail, row.conditions, row.withdrawn_at, row.last_release_id = "approved", d["status"], d["conditions"], None, release_id
    for key, row in rows.items():
        if key not in listed and row.status == "approved":
            row.status, row.withdrawn_at, row.version = "withdrawn", now, row.version + 1
            withdrawn.append(row.claim_text)
    await db.flush()
    out = {"applied": True, "added": added, "changed": changed, "withdrawn": withdrawn}
    if added or changed or withdrawn:
        await _on_change(db, product_id, out)
    return out


async def _on_change(db: AsyncSession, product_id, change: dict) -> None:
    from app.models.master import Product
    product = await db.get(Product, product_id)
    name = product.name if product else str(product_id)
    for text in change["withdrawn"]:
        await flag_active_uses(db, product_id, text)
    if change["added"] or change["changed"] or change["withdrawn"]:
        await request_label_text_update(db, product_id, name, change)


async def request_label_text_update(db: AsyncSession, product_id, product_name: str, change: dict) -> None:
    """Hook for Brand Vault (G6): `app.services.brand_vault_service.request_label_text_update(db, product_id, change)` when that
    module exists; otherwise an internal label_text_update flag and a notice to the brand manager."""
    try:
        from app.services import brand_vault_service as bv      # noqa: F401  (merged later; no hard dependency)
        fn = getattr(bv, "request_label_text_update", None)
    except ImportError:
        fn = None
    if fn is not None:
        await fn(db, product_id, change)
        return
    db.add(ClaimUseFlag(product_id=product_id, claim_key="*", kind="label_text_update", surface="label",
                        reference_type="product", reference_id=str(product_id),
                        detail=f"Claims changed for {product_name}: added {change['added']}; changed {change['changed']}; "
                               f"withdrawn {change['withdrawn']}. Update the label / packaging text."))
    await _notify(db, f"Label text update needed: {product_name}",
                  f"The approved claims of {product_name} changed (added {len(change['added'])}, changed {len(change['changed'])}, "
                  f"withdrawn {len(change['withdrawn'])}). The label / packaging text must be updated.", f"label:{product_id}")


async def _notify(db: AsyncSession, title: str, message: str, ref: str) -> None:
    from app.services.notifications_service import notify_permission_holders
    try:
        await notify_permission_holders(db, "marketing.approve", title, message, reference_type="product_claim", reference_id=ref,
                                        module="marketing")
    except Exception:
        import logging
        logging.getLogger(__name__).exception("claim notification failed")


async def flag_active_uses(db: AsyncSession, product_id, claim_text: str) -> int:
    """Every active use of a withdrawn claim: product text (shop / CONNECT), approved marketing drafts, label."""
    from app.models.cms import CsDraft
    from app.models.master import Product
    key, n = norm(claim_text), 0
    product = await db.get(Product, product_id)
    if product is not None and key in norm(product.description or ""):
        db.add(ClaimUseFlag(product_id=product_id, claim_key=key, kind="withdrawn_use", surface="shop", reference_type="product",
                            reference_id=str(product_id), detail=f"Product text still contains the withdrawn claim: {claim_text}"))
        n += 1
    drafts = (await db.execute(select(CsDraft).where(CsDraft.status.in_(("APPROVED", "IN_REVIEW", "DRAFT"))))).scalars().all()
    for d in drafts:
        if key in norm(d.body or "") or key in _WS.sub(" ", (d.body or "").lower()):
            db.add(ClaimUseFlag(product_id=product_id, claim_key=key, kind="withdrawn_use", surface=d.channel, reference_type="cs_draft",
                                reference_id=str(d.id), detail=f"{d.channel} draft uses the withdrawn claim: {claim_text}"))
            n += 1
    db.add(ClaimUseFlag(product_id=product_id, claim_key=key, kind="withdrawn_use", surface="label", reference_type="product",
                        reference_id=str(product_id), detail=f"Check label / packaging / sales sheets for the withdrawn claim: {claim_text}"))
    await db.flush()
    await _notify(db, "Claim withdrawn", f"The claim “{claim_text}” was withdrawn; {n} active use(s) are flagged.", f"withdrawn:{product_id}:{key}")
    return n + 1


# ── read side ────────────────────────────────────────────────────────────────────────────────────────────────────

async def approved_texts(db: AsyncSession, product_ids: Optional[Iterable] = None) -> list[str]:
    q = select(ProductClaim.claim_text).where(ProductClaim.status == "approved")
    if product_ids is not None:
        q = q.where(ProductClaim.product_id.in_(list(product_ids)))
    return sorted((await db.execute(q)).scalars().all())


async def guard_sets(db: AsyncSession, product_ids: Optional[Iterable] = None) -> dict:
    rows = (await db.execute(select(ProductClaim.claim_key, ProductClaim.status)
                             .where(ProductClaim.product_id.in_(list(product_ids))) if product_ids is not None
                             else select(ProductClaim.claim_key, ProductClaim.status))).all()
    return {"approved": sorted({k for k, s in rows if s == "approved"}), "withdrawn": sorted({k for k, s in rows if s == "withdrawn"})}


async def approved_by_product(db: AsyncSession, product_ids: Iterable) -> dict:
    out: dict = {}
    for pid, text, detail, cond in (await db.execute(
            select(ProductClaim.product_id, ProductClaim.claim_text, ProductClaim.status_detail, ProductClaim.conditions)
            .where(ProductClaim.status == "approved", ProductClaim.product_id.in_(list(product_ids))).order_by(ProductClaim.claim_text))).all():
        out.setdefault(pid, []).append({"claim": text, "conditions": cond or []} if detail == "supported_with_conditions" else {"claim": text})
    return out


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(text or "") if s.strip()]


def review_findings(text: str, claims: dict, claim_terms: Iterable[str] = (), cite=None) -> list[dict]:
    """Findings (level error) for marketing copy: a withdrawn claim used, or a claim sentence that is neither an approved claim
    nor cited evidence. Same claim heuristic as the content studio (numbers / superlatives / profile claim words)."""
    out: list[dict] = []
    words = [w.lower() for w in claim_terms]
    for s in split_sentences(text):
        n = norm(s)
        if any(w and w in n for w in claims["withdrawn"]):
            out.append({"level": "error", "code": "withdrawn_claim", "message": f"Uses a withdrawn claim: “{s[:120]}”."})
            continue
        stripped = cite.sub("", s) if cite else s
        is_claim = bool(NUMBER_CLAIM.search(stripped)) or any(w in n for w in words)
        if is_claim and not (cite and cite.findall(s)) and not any(a in n for a in claims["approved"]):
            out.append({"level": "error", "code": "unapproved_claim",
                        "message": f"Claim is not on the approved claims list: “{s[:120]}”."})
    return out


def public_text(text: str, claims: dict) -> str:
    """Shop / CONNECT product text: sentences that make a claim keep only if they are an approved claim; withdrawn ones go."""
    keep = []
    for s in split_sentences(text):
        n = norm(s)
        if any(w and w in n for w in claims["withdrawn"]):
            continue
        if NUMBER_CLAIM.search(s):
            rest = n
            for a in claims["approved"]:
                rest = rest.replace(a, " ")
            if NUMBER_CLAIM.search(rest) or rest == n:     # nothing approved in it, or a further claim next to the approved one
                continue
        keep.append(s)
    return " ".join(keep)
