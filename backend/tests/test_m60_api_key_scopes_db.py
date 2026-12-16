"""M60 INT-035: module/action API key scopes are enforced on Bearer requests through the real app (ECO_DB=1)."""
import hashlib
import os
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_scoped_keys_reach_only_their_module_and_action():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.api_portal import ApiKey
    from app.models.company import Company, UserCompanyAccess
    from app.models.user import User

    s = uuid4().hex[:8]
    keys = {name: "erp_" + uuid4().hex for name in ("eco_read", "sales_write", "eco_write", "legacy_read", "eco_commands")}
    scopes = {"eco_read": "ecosystem:read", "sales_write": "sales_orders:write", "eco_write": "ecosystem:write",
              "legacy_read": "read", "eco_commands": "ecosystem:commands"}
    async with AsyncSessionLocal() as db:
        u = User(email=f"sc-{s}@povu.example", username=f"sc{s}", full_name="POVU BI integrator", hashed_password="x")
        db.add(u)
        await db.flush()
        company = (await db.execute(select(Company).order_by(Company.created_at).limit(1))).scalar_one()
        db.add(UserCompanyAccess(user_id=u.id, company_id=company.id))
        for name, raw in keys.items():
            db.add(ApiKey(user_id=str(u.id), key_name=f"POVU {name}", key_prefix=raw[:12], key_hash=hashlib.sha256(raw.encode()).hexdigest(),
                          scopes=scopes[name], rate_limit_per_min=600))
        await db.commit()

    def h(name):
        return {"Authorization": f"Bearer {keys[name]}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/identity/devices", headers=h("eco_read"))).status_code == 200            # its module, read
        r = await c.get("/api/v1/recipes/", headers=h("eco_read"))                                             # another module
        assert r.status_code == 403 and "lacks the scope" in r.text
        r = await c.post("/api/v1/identity/devices", headers=h("eco_read"), json={"app": "packlab", "name": "x"})
        assert r.status_code == 403 and "read-only" in r.text                                                   # no write power at all
        r = await c.get("/api/v1/identity/devices", headers=h("sales_write"))
        assert r.status_code == 403 and "lacks the scope" in r.text                                             # write in sales is not ecosystem
        r = await c.post("/api/v1/identity/devices", headers=h("eco_write"), json={"app": "packlab", "name": "x"})
        assert "lacks the scope" not in r.text and "read-only" not in r.text                                    # allowed through the scope gate
        r = await c.post("/api/v1/identity/devices", headers=h("eco_commands"), json={"app": "packlab", "name": "x"})
        assert r.status_code == 403 and "lacks the scope" in r.text                                             # commands is not the devices action
        assert (await c.get("/api/v1/identity/devices", headers=h("legacy_read"))).status_code == 200           # old read keys unchanged
        r = await c.get("/api/v1/identity/devices", headers=h("eco_commands"))
        assert r.status_code == 403 and "lacks the scope" in r.text                                             # a named action is not a read right
