"""One scan endpoint for every screen: GET /barcodes/resolve?code=… (the shared barcode resolver).

Older routes stay for their callers and resolve through the same service: /shop-floor/barcodes/resolve,
/wms/scan/*, /pos/scan, /integrations/barcode/scan, /gs1/scan/*.
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.core.access_control import has_any_permission
from app.services import barcode_resolver

router = APIRouter()

# anyone who works with stock, production, sales or labels may ask what a scanned code is (pickers hold only
# inventory.dispatch_all / receive_all, shop-floor operators only shop_floor / production own-scope view)
_SCOPES = ("", "_all", "_own_scope", "_own_region")
SCAN_VIEW_PERMISSIONS = tuple(
    [f"{m}.view{x}" for m in ("shop_floor", "production", "inventory", "materials", "products", "wms", "procurement",
                              "sales", "quality", "gs1", "cycle_count") for x in _SCOPES]
    + [f"inventory.{a}{x}" for a in ("receive", "dispatch", "transfer") for x in _SCOPES]
)


class BarcodeResolveOut(BaseModel):
    code: str
    type: str
    data: dict


@router.get("/resolve", response_model=BarcodeResolveOut, summary="Resolve any scanned code")
async def resolve_barcode(
    code: str = Query(..., min_length=1, max_length=200),
    warehouse_id: Optional[UUID] = Query(None, description="lets a bare location code match inside this warehouse"),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not (getattr(current_user, "is_superuser", False) or has_any_permission(current_user, SCAN_VIEW_PERMISSIONS)):
        raise HTTPException(403, "A stock, production, sales or label view right is required to resolve barcodes.")
    result = await barcode_resolver.resolve(db, code, warehouse_id=warehouse_id)
    if result is None:
        raise HTTPException(404, "Unknown barcode")
    return BarcodeResolveOut(code=result["code"], type=result["type"], data=result)
