"""M60 Brand Vault — unauthenticated routes. Prefix /api/v1/public/brand-vault.

POST /webhook      the Vault's signed events (X-Vault-Signature, HMAC-SHA256 over "<t>.<body>", 5-minute window); any other caller gets 401.
GET  /media/{id}   the bytes of a version a manager made ACTIVE (Shop / CONNECT product cards); every other state is a plain 404."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.models.m60_brand_vault import VaultAssetVersion
from app.services import brand_vault_service as S

router = APIRouter()


@router.post("/webhook")
async def webhook(request: Request, db: AsyncSession = Depends(get_db)):
    body = await request.body()
    if len(body) > 2_000_000:
        raise HTTPException(413, "Too large")
    out = await S.handle_webhook(db, body, request.headers.get("x-vault-signature", ""))
    await db.commit()
    return {"result": out}


@router.get("/media/{vid}")
async def media(vid: uuid.UUID, db: AsyncSession = Depends(get_db)):
    v = (await db.execute(select(VaultAssetVersion).where(VaultAssetVersion.id == vid, VaultAssetVersion.erp_status == "active"))).scalar_one_or_none()
    if v is None or not v.storage_key:
        raise HTTPException(404, "Not found")
    p = S.blob_path(v.storage_key)
    if not p.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(p, media_type=v.mime, headers={"X-Content-SHA256": v.sha256, "X-Content-Type-Options": "nosniff",
                                                       "Cache-Control": "public, max-age=3600", "Content-Security-Policy": "default-src 'none'; sandbox"})
