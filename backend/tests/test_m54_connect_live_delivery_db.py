"""Live delivery tracking on a disposable PostgreSQL (owner 2026-12-07): while the trip is on the road the driver's phone reports the
vehicle's position (own trip only, only in transit); the shop following its order in POVU CONNECT sees that position and an arrival
time from it; another shop's order shows no vehicle; a position older than 15 minutes is not shown and the estimate falls back to the
last delivery. No driver name or phone in the tracking answer."""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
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
async def test_driver_position_drives_the_shops_tracking(monkeypatch):
    from app.api.v1.endpoints import connect_push_public as cp
    from app.core.deps import get_current_user
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.delivery import DeliveryTrip, ProofOfDelivery, TripOrder, TripOrderStatus, TripStatus
    from app.models.master import Warehouse, WarehouseType
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.sales import Customer, CustomerChannel, SalesOrder, Shipment, ShipmentStatus, SOStatus
    from app.models.user import User

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        drv, other_drv = (User(email=f"{k}-{s}@example.com", username=f"{k}{s}", full_name=f"Juma {k}", hashed_password="x") for k in ("drv", "odrv"))
        shop = Customer(code=f"SH-{s}", name=f"Duka {s}", channel=CustomerChannel.RETAIL, currency="KES",
                        gps_lat=Decimal("-1.2800"), gps_lng=Decimal("36.8950"))
        first = Customer(code=f"FI-{s}", name=f"First {s}", channel=CustomerChannel.RETAIL, currency="KES",
                         gps_lat=Decimal("-1.2833"), gps_lng=Decimal("36.8833"))
        wh = Warehouse(code=f"W-{s}", name="WH", warehouse_type=WarehouseType.FINISHED_GOODS)
        db.add_all([drv, other_drv, shop, first, wh])
        await db.flush()
        so_mine, so_first = (SalesOrder(order_no=f"{k}-{s}", customer_id=c.id, order_date=date.today(), requested_delivery_date=date.today(),
                                        currency="KES", status=SOStatus.SHIPPED) for k, c in (("MY", shop), ("FI", first)))
        db.add_all([so_mine, so_first])
        await db.flush()
        sh_mine, sh_first = (Shipment(shipment_no=f"S{k}-{s}", so_id=o.id, warehouse_id=wh.id, status=ShipmentStatus.DISPATCHED,
                                      scheduled_date=date.today()) for k, o in (("M", so_mine), ("F", so_first)))
        db.add_all([sh_mine, sh_first])
        await db.flush()
        dep = datetime.now(timezone.utc) - timedelta(minutes=40)
        trip = DeliveryTrip(trip_no=f"T-{s}", trip_date=date.today(), vehicle_type="MOTORBIKE", driver_user_id=drv.id,
                            driver_name="Juma Driver", driver_phone="+254700000009", status=TripStatus.PLANNED)
        db.add(trip)
        await db.flush()
        stop1 = TripOrder(trip_id=trip.id, shipment_id=sh_first.id, delivery_sequence=1, status=TripOrderStatus.DELIVERED)
        db.add_all([stop1, TripOrder(trip_id=trip.id, shipment_id=sh_mine.id, delivery_sequence=2)])
        await db.flush()
        db.add(ProofOfDelivery(shipment_id=sh_first.id, trip_order_id=stop1.id, delivered_at=dep, received_by="x"))
        accs = {}
        for key, cust in (("mine", shop), ("first", first)):
            acc = PortalAccount(account_code=f"PA-{key}-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(cust.id),
                                portal_status=PortalAccountStatus.ACTIVE)
            db.add(acc)
            await db.flush()
            u = PortalUser(portal_account_id=acc.id, full_name=f"Amina {key}", email=f"{key}-{s}@example.com",
                           password_hash=hash_password("unused-" + s), role_type=PortalUserRole.BUYER, is_active=True)
            db.add(u)
            await db.flush()
            accs[key] = u.id
        await db.commit()
        ids = SimpleNamespace(trip=trip.id, mine=so_mine.id, first=so_first.id, drv=drv.id, odrv=other_drv.id)

    staff = {k: SimpleNamespace(id=getattr(ids, k), is_superuser=False, is_active=True, access_scopes=[], roles=[]) for k in ("drv", "odrv")}
    tokens = {f"tok-{k}": f"@p-{v.hex}:connect.povu-demo.test" for k, v in accs.items()}

    async def who(authorization):
        mx = tokens.get((authorization or "").removeprefix("Bearer "))
        if mx is None:
            raise HTTPException(401, "Sign in to POVU CONNECT first.")
        return mx
    monkeypatch.setattr(cp, "_matrix_user", who)
    F, P = f"/api/v1/field/trips/{ids.trip}/position", "/api/v1/portal-self/orders"
    far = {"lat": -1.4000, "lng": 36.8000}   # ~15 km from the shop: the vehicle is stuck far away
    track = lambda c, k, oid: c.get(f"{P}/{oid}", headers={"Authorization": f"Bearer tok-{k}"})   # noqa: E731
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            app.dependency_overrides[get_current_user] = lambda: staff["drv"]
            assert (await c.post(F, json=far)).status_code == 409            # trip not started yet
            async with AsyncSessionLocal() as db:
                t = await db.get(DeliveryTrip, ids.trip)
                t.status, t.departed_at = TripStatus.IN_TRANSIT, dep
                await db.commit()
            r0 = (await track(c, "mine", ids.mine)).json()["tracking"]
            assert r0["stage"] == "on_the_way" and r0["vehicle_position"] is None
            eta_without = datetime.fromisoformat(r0["eta"])                  # from stop 1 (delivered 40 min ago): due now
            assert (await c.post(F, json={"lat": 91, "lng": 0})).status_code == 422
            assert (await c.post(F, json=far)).status_code == 204
            app.dependency_overrides[get_current_user] = lambda: staff["odrv"]
            assert (await c.post(F, json={"lat": 0, "lng": 0})).status_code == 404   # not this driver's trip
            app.dependency_overrides.pop(get_current_user, None)

            r = (await track(c, "mine", ids.mine)).json()["tracking"]
            assert (r["vehicle_position"]["lat"], r["vehicle_position"]["lng"]) == (far["lat"], far["lng"]), r
            assert set(r["vehicle_position"]) == {"lat", "lng", "at"} and "Juma" not in str(r) and "+254" not in str(r)
            assert datetime.fromisoformat(r["eta"]) - eta_without > timedelta(minutes=30), r   # live: ~20 road km away on a motorbike
            assert (await track(c, "first", ids.first)).json()["tracking"]["vehicle_position"] is None   # delivered: no vehicle shown

            async with AsyncSessionLocal() as db:   # the phone went quiet 20 minutes ago
                (await db.get(DeliveryTrip, ids.trip)).last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=20)
                await db.commit()
            r = (await track(c, "mine", ids.mine)).json()["tracking"]
            assert r["vehicle_position"] is None and datetime.fromisoformat(r["eta"]) - eta_without < timedelta(minutes=2)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
