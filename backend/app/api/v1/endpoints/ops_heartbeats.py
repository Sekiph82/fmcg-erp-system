"""M56.S05.T001 GET /api/v1/ops/job-heartbeats for the Uptime Kuma sidecar (pull-only JSON-query monitor on `$.stale_count`).

Service token: `Authorization: Bearer <OPS_HEARTBEAT_TOKEN>` (constant-time compare). No token configured, a missing or a wrong token all
answer the same 404, so the endpoint does not reveal itself. The answer holds job names and timestamps only."""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db
from app.services import job_heartbeats

router = APIRouter()


@router.get("/job-heartbeats")
async def job_heartbeats_view(request: Request, db: AsyncSession = Depends(get_db)):
    token = settings.OPS_HEARTBEAT_TOKEN
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(404, "Not Found")
    return await job_heartbeats.snapshot(db)
