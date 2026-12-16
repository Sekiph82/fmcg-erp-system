"""M60 Brand Vault connector — staff API. Prefix /api/v1/brand-vault.

marketing.view reads; marketing.edit creates requests, runs sync/reconciliation, accepts or rejects delivered work;
marketing.approve (the responsible marketing / brand manager) approves or rejects Vault assets before they become active in
ERP / CONNECT / Shop and decides reconciliation differences. Nothing is deleted; every decision keeps who and when."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission, require_any_permission
from app.core.deps import get_current_user, get_db
from app.models.m60_brand_vault import VaultAssetVersion, VaultMismatch, VaultRequest
from app.services import brand_vault_service as S

router = APIRouter(dependencies=[Depends(require_any_permission(("marketing.view",)))])


def _who(u) -> str:
    return (getattr(u, "full_name", None) or getattr(u, "username", None) or str(u.id))[:120]


def _need(u, perm: str) -> None:
    if not has_permission(u, perm):
        raise HTTPException(403, f"Needs {perm}")


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=400)


class RequestIn(BaseModel):
    type: str
    sku: Optional[str] = Field(default=None, max_length=100)
    due_date: Optional[date] = None
    notes: str = Field(default="", max_length=2000)


class RequestDecisionIn(BaseModel):
    reason: str = Field(default="", max_length=400)


class MismatchDecisionIn(BaseModel):
    decision: str
    note: str = Field(default="", max_length=400)


class CardsIn(BaseModel):
    source: str
    cards: list[dict] = Field(max_length=5000)


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db)):
    st = await S.state(db)
    await db.commit()
    counts = {}
    for k in ("pending_approval", "active", "checksum_failed"):
        counts[k] = len((await db.execute(select(VaultAssetVersion.id).where(VaultAssetVersion.erp_status == k))).all())
    open_diff = len((await db.execute(select(VaultMismatch.id).where(VaultMismatch.status == "open"))).all())
    open_req = len((await db.execute(select(VaultRequest.id).where(VaultRequest.status.in_(("open", "in_progress", "delivered"))))).all())
    return {"configured": S.configured(), "feed_cursor": st.feed_cursor, "last_poll_at": st.last_poll_at, "last_ok_at": st.last_ok_at,
            "last_sku_push_at": st.last_sku_push_at, "last_error": st.last_error, "pending_approval": counts["pending_approval"],
            "active": counts["active"], "checksum_failed": counts["checksum_failed"], "open_differences": open_diff,
            "open_requests": open_req}


@router.post("/sync")
async def sync(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.edit")
    out = await S.run_cycle(db)
    await db.commit()
    return out


@router.get("/versions")
async def versions(erp_status: Optional[str] = None, sku: Optional[str] = None, kind: Optional[str] = None, limit: int = 200,
                   offset: int = 0, db: AsyncSession = Depends(get_db)):
    q = select(VaultAssetVersion).order_by(VaultAssetVersion.created_at.desc(), VaultAssetVersion.revision.desc())
    for col, val in (("erp_status", erp_status), ("sku", sku), ("kind", kind)):
        if val:
            q = q.where(getattr(VaultAssetVersion, col) == val)
    rows = (await db.execute(q.limit(min(limit, 1000)).offset(offset))).scalars().all()
    return [S.version_out(v) for v in rows]


@router.get("/versions/{vid}/history")
async def history(vid: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Every revision of the same asset slot, newest first (full history; nothing is ever deleted)."""
    v = await S.get_version(db, vid)
    rows = (await db.execute(select(VaultAssetVersion).where(VaultAssetVersion.vault_asset_id == v.vault_asset_id)
                             .order_by(VaultAssetVersion.revision.desc()))).scalars().all()
    return [S.version_out(x) for x in rows]


@router.get("/versions/{vid}/content")
async def content(vid: uuid.UUID, db: AsyncSession = Depends(get_db)):
    v = await S.get_version(db, vid)
    if not v.storage_key:
        raise HTTPException(409, "The file is not downloaded and verified yet")
    p = S.blob_path(v.storage_key)
    if not p.is_file() or S._sha_file(p) != v.sha256:
        raise HTTPException(409, "The stored file does not match its checksum")
    return FileResponse(p, media_type=v.mime, headers={"X-Content-SHA256": v.sha256, "X-Content-Type-Options": "nosniff",
                                                       "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.post("/versions/{vid}/approve")
async def approve(vid: uuid.UUID, body: DecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.approve")
    v = await S.approve_version(db, vid, _who(user), body.note)
    await db.commit()
    return S.version_out(v)


@router.post("/versions/{vid}/reject")
async def reject(vid: uuid.UUID, body: DecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.approve")
    v = await S.reject_version(db, vid, _who(user), body.note)
    await db.commit()
    return S.version_out(v)


@router.get("/products/{sku}/media")
async def product_media(sku: str, db: AsyncSession = Depends(get_db)):
    """Product card images: only manager-approved (active) Vault versions. Name/price/stock stay ERP, claims stay FormuLab."""
    rows = await S.active_media(db, sku)
    return [{**S.version_out(v), "url": f"/api/v1/public/brand-vault/media/{v.id}"} for v in rows]


@router.get("/brand-media")
async def brand_media(db: AsyncSession = Depends(get_db)):
    """INT-136 brand file distribution: active brand-level assets (logo, icons, characters; no SKU)."""
    rows = (await db.execute(select(VaultAssetVersion).where(VaultAssetVersion.erp_status == "active", VaultAssetVersion.sku.is_(None))
                             .order_by(VaultAssetVersion.kind, VaultAssetVersion.slot))).scalars().all()
    return [{**S.version_out(v), "url": f"/api/v1/public/brand-vault/media/{v.id}"} for v in rows]


@router.get("/requests")
async def requests(status: Optional[str] = None, sku: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    q = select(VaultRequest).order_by(VaultRequest.created_at.desc())
    if status:
        q = q.where(VaultRequest.status == status)
    if sku:
        q = q.where(VaultRequest.sku == sku)
    rows = (await db.execute(q.limit(500))).scalars().all()
    ids = [r.delivered_vault_version_id for r in rows if r.delivered_vault_version_id]
    vs = {v.vault_version_id: v for v in (await db.execute(select(VaultAssetVersion).where(VaultAssetVersion.vault_version_id.in_(ids)))).scalars()} if ids else {}
    return [S.request_out(r, vs) for r in rows]


@router.get("/request-types")
async def request_types():
    return list(S.REQUEST_TYPES)


@router.post("/requests", status_code=201)
async def create_request(body: RequestIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.edit")
    r = await S.create_request(db, type=body.type, sku=body.sku, due_date=body.due_date, requester=_who(user), notes=body.notes)
    await db.commit()
    return S.request_out(r)


@router.post("/requests/{rid}/accept")
async def accept_request(rid: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.edit")
    r = await S.decide_request(db, rid, "accepted")
    await db.commit()
    return S.request_out(r)


@router.post("/requests/{rid}/reject")
async def reject_request(rid: uuid.UUID, body: RequestDecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.edit")
    r = await S.decide_request(db, rid, "rejected", body.reason)
    await db.commit()
    return S.request_out(r)


@router.get("/differences")
async def differences(status: Optional[str] = "open", db: AsyncSession = Depends(get_db)):
    q = select(VaultMismatch).order_by(VaultMismatch.created_at.desc())
    if status:
        q = q.where(VaultMismatch.status == status)
    return [S.mismatch_out(m) for m in (await db.execute(q.limit(1000))).scalars()]


@router.post("/differences/{mid}/decide")
async def decide(mid: uuid.UUID, body: MismatchDecisionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """The responsible manager decides; nothing is changed automatically in ERP, the Vault or the card."""
    _need(user, "marketing.approve")
    m = await S.decide_mismatch(db, mid, body.decision, body.note, _who(user))
    await db.commit()
    return S.mismatch_out(m)


@router.post("/reconcile")
async def reconcile(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _need(user, "marketing.edit")
    out = await S.reconcile(db)
    await db.commit()
    return out


@router.post("/reconcile/published")
async def reconcile_published(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """INT-163 on demand: compare the product cards the ERP publishes (CONNECT dealer catalogue, Shopify / WooCommerce / Jumia listings)
    with ERP and the Vault, for the current company. The same comparison also runs every few hours in the Brand Vault sync loop."""
    _need(user, "marketing.edit")
    out = await S.reconcile_published(db)
    await db.commit()
    return out


@router.post("/reconcile/cards")
async def reconcile_cards(body: CardsIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """CONNECT / Shop push their product cards [{sku, name, price, image_sha256}] for comparison with ERP and the Vault."""
    _need(user, "marketing.edit")
    out = await S.reconcile_cards(db, body.source, body.cards)
    await db.commit()
    return out
