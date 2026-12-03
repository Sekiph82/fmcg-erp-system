"""M57.S03.T008 client of the shared load optimizer (services/load-optimizer, PackingSolver). The optimizer only PROPOSES a load
plan; the ERP keeps WMS, picking, dispatch and the load decision. Staff call it through POST /api/v1/logistics/load-plans/solve,
PackLab (service scope load_plan.solve) through POST /api/v1/sync/load-plans/solve; the service itself is reachable only from the
ERP network (it has no users, no audit and no company)."""
from __future__ import annotations

import httpx
from fastapi import HTTPException

from app.core.config import settings


async def solve(plan_request: dict) -> dict:
    base = (settings.LOAD_OPTIMIZER_URL or "").rstrip("/")
    if not base:
        raise HTTPException(503, detail={"code": "load_optimizer_not_configured",
                                         "message": "The load optimizer is not deployed (LOAD_OPTIMIZER_URL is empty)."})
    headers = {"Authorization": f"Bearer {settings.LOAD_OPTIMIZER_TOKEN}"} if settings.LOAD_OPTIMIZER_TOKEN else {}
    timeout = min(max(int(plan_request.get("time_limit_s", 5) or 5), 1), 60) + 15 if isinstance(plan_request, dict) else 20
    from app.core.provider_http import EgressBlocked, provider_client
    try:   # the one configured internal origin (egress guard: loopback only outside production)
        async with provider_client(timeout=timeout, allow_endpoint=base, allow_plain_http=True) as client:
            r = await client.post(f"{base}/v1/solve", json=plan_request, headers=headers)
    except (httpx.HTTPError, EgressBlocked):
        raise HTTPException(502, detail={"code": "load_optimizer_unreachable", "message": "The load optimizer did not answer."})
    if r.status_code == 422:
        raise HTTPException(422, detail={"code": "invalid_load_request", "message": r.json().get("message", "invalid request")})
    if r.status_code != 200:
        raise HTTPException(502, detail={"code": "load_optimizer_error", "message": f"The load optimizer answered {r.status_code}."})
    return r.json()
