"""Live van map in POVU CONNECT on a disposable PostgreSQL (owner 2026-12-07): the van's driver reports the van's position from
the phone, nobody else's van; a shop signed in to CONNECT sees on-duty vans that reported in the last 15 minutes, with van code and
position only (no driver name or phone); stale, inactive and never-reported vans stay off the map."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_driver_reports_position_and_shop_sees_live_vans(monkeypatch):
    from app.api.v1.endpoints import connect_push_public as cp
    from app.core.deps import get_current_user
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    from app.models.van_sales import Van

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        drv, other = (User(email=f"{k}-{s}@example.com", username=f"{k}{s}", full_name=f"Juma {k}", hashed_password="x") for k in ("drv", "oth"))
        shop = Customer(code=f"DUKA-{s}", name=f"Duka Bora {s}", channel=CustomerChannel.RETAIL, currency="KES")
        db.add_all([drv, other, shop])
        await db.flush()
        live, stale = Van(van_code=f"VAN-L-{s}", driver_id=drv.id), Van(van_code=f"VAN-S-{s}", driver_id=other.id)
        off = Van(van_code=f"VAN-O-{s}", status="INACTIVE", last_lat=-1.29, last_lng=36.82, last_seen_at=datetime.now(timezone.utc))
        silent = Van(van_code=f"VAN-N-{s}")
        acc = PortalAccount(account_code=f"PA-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(shop.id),
                            portal_status=PortalAccountStatus.ACTIVE)
        db.add_all([live, stale, off, silent, acc])
        await db.flush()
        buyer = PortalUser(portal_account_id=acc.id, full_name="Amina", email=f"amina-{s}@example.com",
                           password_hash=hash_password("unused-" + s), role_type=PortalUserRole.BUYER, is_active=True)
        db.add(buyer)
        await db.commit()
        ids = SimpleNamespace(live=live.id, stale=stale.id, drv=drv.id, oth=other.id, buyer=buyer.id)

    staff = {k: SimpleNamespace(id=getattr(ids, k), is_superuser=False, is_active=True, access_scopes=[], roles=[]) for k in ("drv", "oth")}
    tokens = {"tok-buyer": f"@p-{ids.buyer.hex}:connect.povu-demo.test"}

    async def who(authorization):
        mx = tokens.get((authorization or "").removeprefix("Bearer "))
        if mx is None:
            raise HTTPException(401, "Sign in to POVU CONNECT first.")
        return mx
    monkeypatch.setattr(cp, "_matrix_user", who)
    V, P = "/api/v1/van-sales/vans", "/api/v1/portal-self/vans/live"
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            app.dependency_overrides[get_current_user] = lambda: staff["drv"]
            assert (await c.post(f"{V}/{ids.live}/position", json={"lat": -1.2921, "lng": 36.8219})).status_code == 204
            assert (await c.post(f"{V}/{ids.stale}/position", json={"lat": 0, "lng": 0})).status_code == 403   # not their van
            assert (await c.post(f"{V}/{ids.live}/position", json={"lat": 91, "lng": 0})).status_code == 422
            app.dependency_overrides[get_current_user] = lambda: staff["oth"]
            assert (await c.post(f"{V}/{ids.stale}/position", json={"lat": -4.04, "lng": 39.67})).status_code == 204
            app.dependency_overrides.pop(get_current_user, None)
            async with AsyncSessionLocal() as db:   # the second van last reported 20 minutes ago
                (await db.get(Van, ids.stale)).last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=20)
                await db.commit()

            assert (await c.get(P)).status_code == 401
            r = await c.get(P, headers={"Authorization": "Bearer tok-buyer"})
            assert r.status_code == 200, r.text
            mine = [v for v in r.json()["vans"] if v["van_code"].endswith(s)]
            assert [(v["van_code"], v["lat"], v["lng"]) for v in mine] == [(f"VAN-L-{s}", -1.2921, 36.8219)]
            assert set(mine[0]) == {"van_code", "lat", "lng", "last_seen_at"}   # no driver name, phone or id
    finally:
        app.dependency_overrides.pop(get_current_user, None)
