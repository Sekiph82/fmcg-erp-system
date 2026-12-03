"""M57.S01.T020 (audit E4, E5, E6, E10) through the database (every writer) and the real app. Needs ECO_DB=1 (task-owned disposable
PostgreSQL). Synthetic POVU data only.

E4: field daily targets, commission targets and CRM quotas are mirrored into the canonical sales_targets; the reconciliation view
shows a person's conflicting period targets. E5: a fleet trip and a delivery trip of the same vehicle plate and date are linked (either
order), ambiguous ones are not. E6: a fleet vehicle is a CMMS asset and its maintenance records carry the asset. E10: a spare part is a
stock item in MAINT-STORE; usage is an ISSUE movement; current_stock follows the ledger and cannot be overwritten. Backfill: a
populated database (downgrade/upgrade) gets every link.
"""
import os
import subprocess
import sys
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
BACKEND = Path(__file__).resolve().parents[1]


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _staff(*codes, uid=None):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uid or uuid.uuid4(), username="ops", email="ops@povu.example", full_name="POVU operations",
                           is_superuser=False, is_active=True, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


def _alembic(*args):
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, capture_output=True, text=True, env=os.environ.copy())
    assert r.returncode == 0, r.stderr[-2000:]


@DB
@pytest.mark.asyncio
async def test_targets_trips_vehicles_and_spares_are_linked():
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal, engine
    from app.main import app

    s = uuid.uuid4().hex[:8]
    d1 = date(2026, 11, 20)
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))   # synthetic people (no HR/user master rows needed)
        uid = (await db.execute(text(
            "INSERT INTO users (id, email, username, hashed_password, full_name, is_active, is_superuser, must_change_password, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :e, :u, 'x', 'POVU rep', true, false, false, now(), now()) RETURNING id"),
            {"e": f"rep-{s}@povu.example", "u": f"rep{s}"})).scalar_one()
        rep = (await db.execute(text(
            "INSERT INTO sales_reps (id, code, name, user_id, is_active, vehicle_type, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :c, 'POVU rep', :u, true, 'MOTORBIKE', now(), now()) RETURNING id"), {"c": f"REP-{s}", "u": uid})).scalar_one()
        await db.execute(text("SET session_replication_role = origin"))
        await db.commit()

    async with AsyncSessionLocal() as db:   # E4: three stores, plain SQL writers
        await db.execute(text(
            "INSERT INTO daily_targets (id, rep_id, target_date, target_amount, target_orders, currency, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :r, :d, 10000, 4, 'KES', now(), now()), (gen_random_uuid(), :r, :d2, 12000, 5, 'KES', now(), now())"),
            {"r": rep, "d": d1, "d2": date(2026, 11, 21)})
        await db.execute(text(
            "INSERT INTO commission_targets (id, entity_id, applies_to, period, target_value, actual_value, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :u, 'SALES_REP', '2026-11', 300000, 0, now(), now())"), {"u": uid})
        await db.execute(text(
            "INSERT INTO sales_quotas (id, scope_type, scope_ref, period_type, period_start, period_end, currency, target_amount, "
            " created_at, updated_at) VALUES (gen_random_uuid(), 'REP', :u, 'MONTH', '2026-11-01', '2026-11-30', 'KES', 250000, now(), now())"),
            {"u": str(uid)})
        await db.commit()
        rows = (await db.execute(text("SELECT source, period_start, period_end, target_value FROM sales_targets WHERE user_id = :u "
                                      "ORDER BY source, period_start"), {"u": uid})).all()
        assert [r[0] for r in rows] == ["commission", "crm_quota", "field_daily", "field_daily"]
        assert rows[0][1] == date(2026, 11, 1) and rows[0][2] == date(2026, 11, 30)

    async with AsyncSessionLocal() as db:   # E5/E6: vehicle -> asset; trips linked whichever side comes first
        await db.execute(text("SET session_replication_role = replica"))
        await db.execute(text(
            "INSERT INTO fleet_drivers (id, driver_code, full_name, license_number, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :c, 'POVU driver', 'DL-SYN-1', 'AVAILABLE', now(), now())"), {"c": f"DRV-{s}"})
        await db.execute(text("SET session_replication_role = origin"))
        veh = (await db.execute(text(
            "INSERT INTO fleet_vehicles (id, vehicle_code, plate_number, vehicle_type, make, model, fuel_type, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :c, :p, 'TRUCK', 'Isuzu', 'NQR', 'DIESEL', 'ACTIVE', now(), now()) RETURNING id"),
            {"c": f"V{s}", "p": f"KSY {s[:3].upper()}"})).scalar_one()
        asset = (await db.execute(text("SELECT id, asset_no, asset_type, status::text FROM assets WHERE fleet_vehicle_id = :v"),
                                  {"v": veh})).one()
        assert asset[1] == f"VEH-V{s}" and asset[2] == "VEHICLE" and asset[3] == "ACTIVE"
        await db.execute(text("UPDATE fleet_vehicles SET status = 'MAINTENANCE' WHERE id = :v"), {"v": veh})
        assert (await db.execute(text("SELECT status::text FROM assets WHERE id = :a"), {"a": asset[0]})).scalar() == "UNDER_MAINTENANCE"
        mr = (await db.execute(text(
            "INSERT INTO fleet_maintenance_records (id, vehicle_id, maintenance_type, maintenance_date, cost, completed, created_at, "
            " updated_at) VALUES (gen_random_uuid(), :v, 'SERVICE', :d, 18500, true, now(), now()) RETURNING asset_id"),
            {"v": veh, "d": d1})).scalar_one()
        assert mr == asset[0]
        # delivery trip first, fleet trip second (plate written differently)
        dt1 = (await db.execute(text(
            "INSERT INTO delivery_trips (id, trip_no, trip_date, vehicle_plate, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :n, :d, :p, 'PLANNED', now(), now()) RETURNING id"),
            {"n": f"DT-{s}-1", "d": d1, "p": f"ksy-{s[:3]}"})).scalar_one()
        ft1 = (await db.execute(text(
            "INSERT INTO fleet_trips (id, trip_no, vehicle_id, trip_date, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :n, :v, :d, 'PLANNED', now(), now()) RETURNING delivery_trip_id"),
            {"n": f"FT-{s}-1", "v": veh, "d": d1})).scalar_one()
        assert ft1 == dt1
        # fleet trip first, delivery trip second
        ft2 = (await db.execute(text(
            "INSERT INTO fleet_trips (id, trip_no, vehicle_id, trip_date, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :n, :v, :d, 'PLANNED', now(), now()) RETURNING id"),
            {"n": f"FT-{s}-2", "v": veh, "d": date(2026, 11, 22)})).scalar_one()
        dt2 = (await db.execute(text(
            "INSERT INTO delivery_trips (id, trip_no, trip_date, vehicle_plate, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :n, :d, :p, 'PLANNED', now(), now()) RETURNING id"),
            {"n": f"DT-{s}-2", "d": date(2026, 11, 22), "p": f"KSY {s[:3].upper()}"})).scalar_one()
        assert (await db.execute(text("SELECT delivery_trip_id FROM fleet_trips WHERE id = :i"), {"i": ft2})).scalar() == dt2
        # ambiguous: two delivery trips of the same plate and day -> not linked
        for n in (3, 4):
            await db.execute(text(
                "INSERT INTO delivery_trips (id, trip_no, trip_date, vehicle_plate, status, created_at, updated_at) "
                "VALUES (gen_random_uuid(), :n, :d, :p, 'PLANNED', now(), now())"),
                {"n": f"DT-{s}-{n}", "d": date(2026, 11, 23), "p": f"KSY {s[:3].upper()}"})
        ft3 = (await db.execute(text(
            "INSERT INTO fleet_trips (id, trip_no, vehicle_id, trip_date, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :n, :v, :d, 'PLANNED', now(), now()) RETURNING delivery_trip_id"),
            {"n": f"FT-{s}-3", "v": veh, "d": date(2026, 11, 23)})).scalar_one()
        assert ft3 is None
        await db.commit()
    ids = {"veh": veh, "asset": asset[0], "ft2": ft2, "dt2": dt2}

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            app.dependency_overrides[get_current_user] = lambda: _staff("maintenance.view", "maintenance.create", "maintenance.edit",
                                                                         "inventory.view", uid=uid)
            # E10: a new spare part becomes a stock item; its opening stock is a ledger movement
            r = await c.post("/api/v1/maintenance/spare-parts/", json={"part_no": f"SP{s}", "name": "POVU filler nozzle seal",
                                                                      "unit": "pcs", "current_stock": 10, "unit_cost": 450})
            assert r.status_code in (200, 201), r.text
            sp = r.json()
            assert sp["current_stock"] == 10
            async with AsyncSessionLocal() as db:
                mat, wh = (await db.execute(text(
                    "SELECT sp.material_id, w.id FROM spare_parts sp JOIN warehouses w ON w.code = 'MAINT-STORE' "
                    "AND w.company_id = sp.company_id WHERE sp.id = :i"), {"i": sp["id"]})).one()
                assert mat is not None
                assert (await db.execute(text("SELECT quantity_on_hand FROM stocks WHERE material_id = :m AND warehouse_id = :w"),
                                         {"m": mat, "w": wh})).scalar() == Decimal("10")
                with pytest.raises(DBAPIError, match="spare_stock_is_ledger_owned"):
                    await db.execute(text("UPDATE spare_parts SET current_stock = 99 WHERE id = :i"), {"i": sp["id"]})
            # a stock count through the API is a ledger ADJUSTMENT, not an overwrite
            r = await c.patch(f"/api/v1/maintenance/spare-parts/{sp['id']}", json={"current_stock": 8})
            assert r.status_code == 200 and r.json()["current_stock"] == 8, r.text
            # usage = ISSUE movement from MAINT-STORE
            r = await c.post("/api/v1/maintenance/spare-parts/usage", json={"spare_part_id": sp["id"], "asset_id": str(ids["asset"]),
                                                                       "quantity_used": 3})
            assert r.status_code in (200, 201), r.text
            async with AsyncSessionLocal() as db:
                kinds = (await db.execute(text(
                    "SELECT movement_type::text, quantity FROM stock_movements WHERE material_id = :m ORDER BY created_at"),
                    {"m": mat})).all()
                assert [k for k, _ in kinds] == ["ADJUSTMENT", "ADJUSTMENT", "ISSUE"] and [q for _, q in kinds] == [10, -2, 3]
                assert (await db.execute(text("SELECT current_stock FROM spare_parts WHERE id = :i"), {"i": sp["id"]})).scalar() == 5
                # a part written outside the service (plain SQL, no stock item): its balance enters the ledger on first use
                legacy = (await db.execute(text(
                    "INSERT INTO spare_parts (id, part_no, name, unit, current_stock, is_active, created_at, updated_at) "
                    "VALUES (gen_random_uuid(), :p, 'POVU capper O-ring', 'pcs', 7, true, now(), now()) RETURNING id"),
                    {"p": f"SPL{s}"})).scalar_one()
                await db.commit()
            r = await c.post("/api/v1/maintenance/spare-parts/usage", json={"spare_part_id": str(legacy), "asset_id": str(ids["asset"]),
                                                                           "quantity_used": 2})
            assert r.status_code in (200, 201), r.text
            async with AsyncSessionLocal() as db:
                assert (await db.execute(text("SELECT current_stock FROM spare_parts WHERE id = :i"), {"i": legacy})).scalar() == 5
                assert (await db.execute(text(
                    "SELECT count(*) FROM stock_movements m JOIN spare_parts sp ON sp.material_id = m.material_id "
                    "WHERE sp.id = :i AND m.reference_number LIKE 'SP-OPEN-%'"), {"i": legacy})).scalar() == 1

            app.dependency_overrides[get_current_user] = lambda: _staff("maintenance.view", "fleet.view", "sales.view")
            rec = (await c.get("/api/v1/maintenance/reconciliation")).json()
            assert rec["spare_parts_without_stock_item"] == 0 and rec["vehicles_without_asset"] == 0
            v = {x["vehicle_id"]: x for x in rec["vehicle_maintenance"]}
            assert float(v[str(ids["veh"])]["maintenance_cost"]) == 18500.0
            trips = (await c.get("/api/v1/fleet/reconciliation/trips")).json()
            assert f"FT-{s}-3" in {t["trip_no"] for t in trips["unlinked_fleet_trips"]}
            tg = (await c.get("/api/v1/commissions/target-reconciliation", params={"user_id": str(uid)})).json()
            conflict = tg["period_conflicts"][0]
            assert {conflict["source"], conflict["other_source"]} == {"commission", "crm_quota"}
            daily = tg["daily_vs_period"][0]
            assert float(daily["daily_total"]) == 22000.0
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # backfill on a populated database: links and mirrors come back from the stores
    await engine.dispose()
    _alembic("downgrade", "20261219_0110")
    async with AsyncSessionLocal() as db:
        await db.execute(text("UPDATE fleet_trips SET delivery_trip_id = NULL WHERE id = :i"), {"i": ids["ft2"]})
        await db.commit()
    await engine.dispose()
    _alembic("upgrade", "head")
    async with AsyncSessionLocal() as db:
        assert (await db.execute(text("SELECT delivery_trip_id FROM fleet_trips WHERE id = :i"), {"i": ids["ft2"]})).scalar() == ids["dt2"]
        assert (await db.execute(text("SELECT count(*) FROM sales_targets WHERE user_id = :u"), {"u": uid})).scalar() == 4
        assert (await db.execute(text("SELECT id FROM assets WHERE fleet_vehicle_id = :v"), {"v": ids["veh"]})).scalar() == ids["asset"]
