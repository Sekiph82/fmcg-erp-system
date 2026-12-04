"""M54.S01.T002 CSRF origin check: a cross-origin unsafe request is still blocked when it can carry ambient cookies, and allowed when
it authenticates only with its own Authorization header (the POVU CONNECT app's Matrix token), which a browser never adds by itself."""
import httpx
import pytest
from fastapi import FastAPI

from app.core.csrf import CSRFOriginMiddleware

app = FastAPI()
app.add_middleware(CSRFOriginMiddleware, allowed_origins=["http://localhost:3000"])


@app.post("/x")
async def x():
    return {"ok": True}


@pytest.mark.asyncio
async def test_bearer_without_cookies_passes_cookie_requests_checked():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        other = {"Origin": "http://localhost:8448"}
        assert (await c.post("/x", headers=other)).status_code == 403
        assert (await c.post("/x", headers={**other, "Cookie": "erp_portal_token=t", "Authorization": "Bearer m"})).status_code == 403
        assert (await c.post("/x", headers={**other, "Authorization": "Bearer m"})).status_code == 200
        assert (await c.post("/x", headers={"Origin": "http://localhost:3000", "Cookie": "a=b"})).status_code == 200
