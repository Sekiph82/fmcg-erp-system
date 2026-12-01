"""M57.S01.T019 (audit E2 + E3): one canonical downtime model over the five capture stores, and execution orders linked to the
production-order ledger. Needs ECO_DB=1 (task-owned disposable PostgreSQL). Synthetic POVU data only.

Every store write (here plain SQL = any writer) is mirrored into downtime_records in the same transaction; order OEE reads the
canonical records with overlaps counted once; the reconciliation view proves one canonical row per store row and lists cross-store
overlaps, unlinked and over-planned execution orders; the migration backfills a populated database (downgrade, upgrade).
"""
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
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


def _viewer(*codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uuid.uuid4(), username="prod", email="production@povu.example", full_name="POVU production",
                           is_superuser=False, is_active=True, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


def t(hm):
    return datetime(2026, 11, 20, int(hm[:2]), int(hm[3:]), tzinfo=timezone.utc)


def _alembic(*args):
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, capture_output=True, text=True, env=os.environ.copy())
    assert r.returncode == 0, r.stderr[-2000:]


@DB
@pytest.mark.asyncio
async def test_canonical_downtime_oee_reconciliation_and_exec_link():
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal, engine
    from app.main import app
    from app.services import production_execution_service as xsvc

    s = uuid.uuid4().hex[:8]
    ids = {k: uuid.uuid4() for k in ("po", "po2", "wc", "wo", "machine", "asset", "x1", "x2", "log", "ev", "sf1", "sf2", "intel", "bd")}
    async with AsyncSessionLocal() as db:   # synthetic parents (their own master references are not needed here)
        await db.execute(text("SET session_replication_role = replica"))
        prod = (await db.execute(text("SELECT id FROM products ORDER BY created_at LIMIT 1"))).scalar_one()
        other = uuid.uuid4()
        await db.execute(text(
            "INSERT INTO production_orders (id, order_no, product_id, recipe_id, target_warehouse_id, planned_quantity, uom, status, "
            " scheduled_start, scheduled_end, actual_start, actual_end, created_at, updated_at) VALUES "
            "(:po, :no1, :p, gen_random_uuid(), gen_random_uuid(), 1000, 'PCS', 'COMPLETED', :a, :b, :a, :b, now(), now()), "
            "(:po2, :no2, :o, gen_random_uuid(), gen_random_uuid(), 500, 'PCS', 'PLANNED', :a, :b, NULL, NULL, now(), now())"),
            {"po": ids["po"], "po2": ids["po2"], "no1": f"PO-POVU-{s}", "no2": f"PO-POVU-{s}B", "p": prod, "o": other,
             "a": t("08:00"), "b": t("12:00")})
        await db.execute(text(
            "INSERT INTO work_centers (id, work_center_id, name, type, status, created_at, updated_at) "
            "VALUES (:wc, :code, 'POVU filling line 1', 'LINE', 'ACTIVE', now(), now())"), {"wc": ids["wc"], "code": f"WC-{s}"})
        await db.execute(text(
            "INSERT INTO work_orders (id, work_order_id, production_order_id, work_center_id, operation, status, created_at, updated_at) "
            "VALUES (:wo, :code, :po, :wc, 'Fill POVU AllClean 1 L', 'COMPLETED', now(), now())"),
            {"wo": ids["wo"], "code": f"WO-{s}", "po": ids["po"], "wc": ids["wc"]})
        await db.execute(text(
            "INSERT INTO machines (id, machine_code, machine_name, machine_family, status, active_flag, oee_tracking_enabled, "
            " created_at, updated_at) VALUES (:m, :code, 'POVU filler', 'FILLING', 'ACTIVE', true, true, now(), now())"),
            {"m": ids["machine"], "code": f"MC-{s}"})
        await db.execute(text(
            "INSERT INTO assets (id, asset_no, name, status, created_at, updated_at) "
            "VALUES (:a, :no, 'POVU filler asset', 'ACTIVE', now(), now())"), {"a": ids["asset"], "no": f"FIL-{s}"})
        await db.execute(text("SET session_replication_role = origin"))
        await db.commit()

    async with AsyncSessionLocal() as db:   # E3: the link trigger fills the planning order from source_document_id
        await db.execute(text(
            "INSERT INTO exec_production_orders (id, order_no, product_id, planned_qty, uom, source_type, source_document_id, status, "
            " is_rework, created_at, updated_at) VALUES "
            "(:x1, :n1, :p, 600, 'PCS', 'PRODUCTION_ORDER', :po, 'COMPLETED', false, now(), now()), "
            "(:x2, :n2, :p, 500, 'PCS', 'MANUAL', NULL, 'PLANNED', false, now(), now())"),
            {"x1": ids["x1"], "x2": ids["x2"], "n1": f"EPO-{s}1", "n2": f"EPO-{s}2", "p": prod, "po": ids["po"]})
        # five stores, plain SQL writers; 08:30+30 and 08:45-09:15 overlap -> 08:30-09:15 counted once
        await db.execute(text(
            "INSERT INTO downtime_logs (id, production_order_id, machine_id, reason, start_time, duration_minutes, created_at, updated_at) "
            "VALUES (:i, :po, :mref, 'BREAKDOWN', :t, 30, now(), now())"),
            {"i": ids["log"], "po": ids["po"], "mref": f"FIL-{s}", "t": t("08:30")})
        await db.execute(text(
            "INSERT INTO downtime_events (id, downtime_id, work_center_id, work_order_id, start_time, end_time, reason, category, "
            " created_at, updated_at) VALUES (:i, :code, :wc, :wo, :a, :b, 'Capper jam', 'UNPLANNED', now(), now())"),
            {"i": ids["ev"], "code": f"DT-{s}", "wc": ids["wc"], "wo": ids["wo"], "a": t("08:45"), "b": t("09:15")})
        await db.execute(text(
            "INSERT INTO sf_downtime_logs (id, production_order_id, machine_name, line_id, start_time, end_time, duration_minutes, "
            " is_closed, downtime_category) VALUES (:i, :x, 'POVU filler', 'L1', :a, :b, 20, true, 'MATERIAL'), "
            "(:i2, :x2, 'POVU filler', 'L1', :c, NULL, NULL, false, 'MATERIAL')"),
            {"i": ids["sf1"], "x": ids["x1"], "a": t("10:00"), "b": t("10:20"), "i2": ids["sf2"], "x2": ids["x2"],
             "c": t("13:00")})
        await db.execute(text(
            "INSERT INTO downtime_intelligence (id, machine_id, production_order_id, downtime_class, start_time, duration_minutes, "
            " repeat_occurrence, maintenance_escalated, created_at, updated_at) "
            "VALUES (:i, :m, :po, 'CHANGEOVER_DELAY', :t, 10, false, false, now(), now())"),
            {"i": ids["intel"], "m": ids["machine"], "po": ids["po"], "t": t("11:00")})
        await db.execute(text(
            "INSERT INTO breakdown_records (id, breakdown_no, asset_id, production_order_id, start_time, end_time, reason, severity, "
            " status, created_at, updated_at) VALUES (:i, :no, :a, :po, :s, :e, 'Seal failure', 'HIGH', 'RESOLVED', now(), now())"),
            {"i": ids["bd"], "no": f"BD-{s}", "a": ids["asset"], "po": ids["po"], "s": t("11:30"), "e": t("11:40")})
        await db.commit()

    async with AsyncSessionLocal() as db:
        rows = {r.source: r for r in (await db.execute(text(
            "SELECT * FROM downtime_records WHERE source_id = ANY(:ids)"),
            {"ids": [ids[k] for k in ("log", "ev", "sf1", "intel", "bd")]})).mappings()}
        assert set(rows) == {"production_log", "work_center_event", "shop_floor", "machine_intelligence", "breakdown"}
        assert all(r["production_order_id"] == ids["po"] for r in rows.values())        # events via work order, sf via E3 link
        assert rows["work_center_event"]["duration_minutes"] == 30                      # computed from start/end
        assert rows["breakdown"]["machine_ref"] == f"FIL-{s}" and rows["breakdown"]["asset_id"] == ids["asset"]
        assert rows["machine_intelligence"]["machine_ref"] == f"MC-{s}"
        assert rows["shop_floor"]["exec_production_order_id"] == ids["x1"]
        x = dict((await db.execute(text("SELECT id, production_order_id FROM exec_production_orders WHERE id = ANY(:i)"),
                                   {"i": [ids["x1"], ids["x2"]]})).all())
        assert x[ids["x1"]] == ids["po"] and x[ids["x2"]] is None
        sf2 = (await db.execute(text("SELECT production_order_id FROM downtime_records WHERE source_id = :i"), {"i": ids["sf2"]})).scalar()
        assert sf2 is None

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            app.dependency_overrides[get_current_user] = lambda: _viewer("sales.view")
            assert (await c.get("/api/v1/production/downtime/reconciliation")).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: _viewer("production.view")
            oee = (await c.get(f"/api/v1/production/orders/{ids['po']}/oee")).json()
            assert oee["downtime_minutes"] == 85.0, oee          # 45 + 20 + 10 + 10 (was 30: downtime_logs only)
            rec = (await c.get("/api/v1/production/downtime/reconciliation")).json()
            assert rec["consistent"] is True and all(st["missing"] == 0 and st["orphaned"] == 0 for st in rec["stores"])
            pairs = {frozenset((o["source"], o["other_source"])) for o in rec["cross_store_overlaps"]
                     if o["production_order_id"] == str(ids["po"])}
            assert frozenset(("production_log", "work_center_event")) in pairs
            assert str(ids["x2"]) in {r["id"] for r in rec["unlinked_execution_orders"]["rows"]}
            canon = (await c.get("/api/v1/production/downtime/canonical", params={"order_id": str(ids["po"])})).json()
            assert len(canon) == 5

            async with AsyncSessionLocal() as db:   # readable refusals (service) and the DB rule for every other writer
                with pytest.raises(ValueError, match="exec_order_product_mismatch"):
                    await xsvc._check_production_link(db, {"production_order_id": ids["po2"]}, await db.get(xsvc.ProdExecOrder, ids["x2"]))
                with pytest.raises(ValueError, match="exec_order_link_immutable"):
                    await xsvc._check_production_link(db, {"production_order_id": ids["po2"]}, await db.get(xsvc.ProdExecOrder, ids["x1"]))
            async with AsyncSessionLocal() as db:
                with pytest.raises(DBAPIError, match="exec_order_link_immutable"):
                    await db.execute(text("UPDATE exec_production_orders SET production_order_id = NULL WHERE id = :i"), {"i": ids["x1"]})
            async with AsyncSessionLocal() as db:   # linking E2 relinks its shop-floor downtime in the canonical table
                await db.execute(text("UPDATE exec_production_orders SET production_order_id = :po WHERE id = :i"),
                                 {"po": ids["po"], "i": ids["x2"]})
                await db.commit()
                assert (await db.execute(text("SELECT production_order_id FROM downtime_records WHERE source_id = :i"),
                                         {"i": ids["sf2"]})).scalar() == ids["po"]
            rec = (await c.get("/api/v1/production/downtime/reconciliation")).json()
            over = {r["order_no"]: r for r in rec["execution_above_plan"]}
            assert float(over[f"PO-POVU-{s}"]["execution_planned_qty"]) == 1100.0

            async with AsyncSessionLocal() as db:   # store updates and deletes follow
                await db.execute(text("UPDATE downtime_events SET end_time = :e, duration_min = NULL WHERE id = :i"),
                                 {"e": t("09:45"), "i": ids["ev"]})
                await db.execute(text("DELETE FROM downtime_logs WHERE id = :i"), {"i": ids["log"]})
                await db.commit()
            oee = (await c.get(f"/api/v1/production/orders/{ids['po']}/oee")).json()
            assert oee["downtime_minutes"] == 100.0, oee         # 60 (event) + 20 + 10 + 10; the deleted log is gone
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # backfill: a populated database without the canonical table gets every store row mirrored and E1 relinked
    await engine.dispose()
    _alembic("downgrade", "20261218_0109")
    _alembic("upgrade", "head")
    async with AsyncSessionLocal() as db:
        rec_rows = (await db.execute(text("SELECT source, count(*) FROM downtime_records GROUP BY source"))).all()
        store_rows = (await db.execute(text(
            "SELECT 'production_log', count(*) FROM downtime_logs UNION ALL SELECT 'work_center_event', count(*) FROM downtime_events "
            "UNION ALL SELECT 'shop_floor', count(*) FROM sf_downtime_logs UNION ALL SELECT 'machine_intelligence', count(*) "
            "FROM downtime_intelligence UNION ALL SELECT 'breakdown', count(*) FROM breakdown_records"))).all()
        assert {k: v for k, v in store_rows if v} == dict(rec_rows)
        assert (await db.execute(text("SELECT production_order_id FROM exec_production_orders WHERE id = :i"),
                                 {"i": ids["x1"]})).scalar() == ids["po"]
        assert (await db.execute(text("SELECT production_order_id FROM downtime_records WHERE source_id = :i"),
                                 {"i": ids["sf1"]})).scalar() == ids["po"]
