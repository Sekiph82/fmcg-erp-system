"""M60 INT-101..115: edge ingest is idempotent and maps events (disposable DB, ECO_DB=1). Synthetic POVU data only."""
import os
import uuid
from types import SimpleNamespace

import pytest

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest.fixture(scope="module", autouse=True)
def migrated():
    """The template DB predates the M60 migration: apply every newer revision to this disposable database."""
    import subprocess, sys
    from pathlib import Path
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=Path(__file__).resolve().parents[1],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]


@pytest.fixture(autouse=True)
async def fresh_pool():
    """Each test runs on its own event loop: pooled connections of the previous loop are dropped after every test."""
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_edge_batch_idempotent_events_review_and_summary():
    from sqlalchemy import func, select
    from app.api.v1.endpoints import iot as ep
    from app.db.session import AsyncSessionLocal
    from app.models.iot import IoTEdgeEvent, SensorDataPoint
    from app.services.edge_ingest import EdgeBatchIn

    s = uuid.uuid4().hex[:6]
    code = f"POVU-CW-{s}"
    ts = "2026-12-16T08:00:00+00:00"
    async with AsyncSessionLocal() as db:
        await ep.edge_configure_device(code, ep.EdgeDeviceConfigIn(machine_id=f"LINE-{s}", template="checkweigher", protocol="tcp_ascii",
                                       host="10.0.0.5", port=4001, options={"sku": "POVU-ALC-1L"}), db=db, _=None)
        from sqlalchemy import text
        rls = (await db.execute(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname='iot_edge_events'"))).scalar()
        assert rls is True          # tenant table: company row-level security is on
        cfg = await ep.edge_config(collector_id=None, db=db, _=None)
        assert [d for d in cfg["devices"] if d["device_code"] == code][0]["template"] == "checkweigher"

        def msg(i, result="OK", kind="checkweigher_result"):
            return {"message_id": f"m{i}-{s}", "device_code": code, "template": "checkweigher",
                    "readings": [{"machine_id": f"LINE-{s}", "metric_name": "weight", "value": 1000 + i, "unit": "g", "recorded_at": ts}],
                    "events": [{"event_type": kind, "occurred_at": ts, "data": {"result": result, "sku": "POVU-ALC-1L", "line": f"L{s}"}}]}
        batch = EdgeBatchIn(items=[msg(1), msg(2, "UNDER"), msg(3, "OVER"), {"message_id": "bad", "device_code": code, "readings": [{"metric_name": "x"}]}])
        r = (await ep.edge_ingest(batch, db=db, _=None))["results"]
        assert [x["status"] for x in r] == ["accepted"] * 3 + ["rejected"]
        # resend after an outage: nothing is stored twice
        r2 = (await ep.edge_ingest(batch, db=db, _=None))["results"]
        assert [x["status"] for x in r2][:3] == ["duplicate"] * 3
        n = (await db.execute(select(func.count()).select_from(SensorDataPoint).where(SensorDataPoint.machine_id == f"LINE-{s}"))).scalar()
        assert n == 3
        summ = [x for x in await ep.checkweigher_summary(days=3650, db=db, _=None) if x["line"] == f"L{s}"][0]
        assert (summ["OK"], summ["UNDER"], summ["OVER"], summ["total"]) == (1, 1, 1, 3)

        # weighbridge ticket waits for a person; link once, not twice
        tk = {"message_id": f"t-{s}", "device_code": code, "events": [{"event_type": "weighbridge_ticket", "occurred_at": ts,
              "data": {"plate": "KDA 001A", "net": 10000}}]}
        await ep.edge_ingest(EdgeBatchIn(items=[tk]), db=db, _=None)
        pend = await ep.edge_events(event_type="weighbridge_ticket", review_status="PENDING_REVIEW", limit=50, db=db, _=None)
        mine = [e for e in pend if e["device_code"] == code][0]
        done = await ep.edge_event_review(uuid.UUID(mine["id"]), ep.EdgeEventReviewIn(action="link", ref_type="goods_receipt", ref_id="GRN-POVU-1"), db=db, _=None)
        assert done["review_status"] == "LINKED"
        with pytest.raises(Exception):
            await ep.edge_event_review(uuid.UUID(mine["id"]), ep.EdgeEventReviewIn(action="dismiss"), db=db, _=None)


@pytest.mark.asyncio
async def test_r025_each_device_is_polled_by_one_collector_only():
    """INT-R025: a device without a collector binding was handed to every collector that asked, so two collectors polled the same
    meter and its readings were counted twice. An unbound device now goes to the default collector only (EDGE_DEFAULT_COLLECTOR_ID,
    edge-1); a bound device to its own collector only. Without a collector id (staff overview) every device is listed."""
    from app.api.v1.endpoints import iot as ep
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:6]
    free, bound = f"POVU-EM-{s}", f"POVU-WB-{s}"
    async with AsyncSessionLocal() as db:
        await ep.edge_configure_device(free, ep.EdgeDeviceConfigIn(template="energy_meter", protocol="modbus_tcp", host="10.0.0.7", port=502),
                                       db=db, _=None)
        await ep.edge_configure_device(bound, ep.EdgeDeviceConfigIn(template="weighbridge", protocol="tcp_ascii", host="10.0.0.8", port=4001,
                                                                    collector_id=f"edge-gate-{s}"), db=db, _=None)
        await db.commit()

        async def codes(cid):
            got = {d["device_code"] for d in (await ep.edge_config(collector_id=cid, db=db, _=None))["devices"]}
            return got & {free, bound}
        assert await codes("edge-1") == {free}
        assert await codes(f"edge-gate-{s}") == {bound}
        assert await codes(f"edge-other-{s}") == set()
        assert await codes(None) == {free, bound}


@pytest.mark.asyncio
async def test_r026_meter_readings_reach_the_utility_meter_in_its_unit_and_counter_resets_are_not_consumption():
    """INT-R026: only the first reading of a meter message was forwarded (a voltage could land on the kWh meter), units were not
    checked (Wh read as kWh), and a cumulative counter that went backwards (reset, meter swap) gave no interval, after which a
    transaction from that reading took the whole counter value as consumption. Now every reading in (or convertible to) the
    meter's unit is forwarded and converted, other quantities are not, and a counter that went backwards is flagged for review
    with no consumption; a transaction is never made from it."""
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.api.v1.endpoints import iot as ep
    from app.db.session import AsyncSessionLocal
    from app.models.utility_management import DeviceType, ReadingType, UtilityDevice, UtilityReading, UtilityType
    from app.services.edge_ingest import EdgeBatchIn
    from app.services.utility_transaction_service import create_from_reading
    s = uuid.uuid4().hex[:6]
    code = f"POVU-EM-{s}"
    t0 = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as db:
        meter = UtilityDevice(device_code=f"UM-{s}", name=f"POVU main incomer {s}", device_type=DeviceType.METER,
                              utility_type=UtilityType.ELECTRICITY, unit_of_measure="kWh", reading_type=ReadingType.CUMULATIVE)
        db.add(meter)
        await db.flush()
        await ep.edge_configure_device(code, ep.EdgeDeviceConfigIn(template="energy_meter", protocol="modbus_tcp", host="10.0.0.9", port=502,
                                       machine_id=f"INC-{s}", utility_device_id=meter.id), db=db, _=None)

        def msg(i, *readings):
            ts = (t0 + timedelta(hours=i)).isoformat()
            return {"message_id": f"r026-{i}-{s}", "device_code": code, "template": "energy_meter",
                    "readings": [{"machine_id": f"INC-{s}", "metric_name": m, "value": v, "unit": u, "recorded_at": ts} for m, v, u in readings]}
        batch = EdgeBatchIn(items=[msg(0, ("voltage", 230, "V"), ("energy_kwh", 1000, "kWh")),
                                   msg(1, ("energy_kwh", 1500000, "Wh"), ("flow", 3, "m³")),
                                   msg(2, ("energy_kwh", 20, "kWh"))])
        assert [x["status"] for x in (await ep.edge_ingest(batch, db=db, _=None))["results"]] == ["accepted"] * 3
        rows = (await db.execute(select(UtilityReading).where(UtilityReading.device_id == meter.id)
                                 .options(selectinload(UtilityReading.device)).order_by(UtilityReading.reading_datetime))).scalars().all()
        assert [(Decimal(r.raw_value), r.unit_of_measure) for r in rows] == [(Decimal(1000), "kWh"), (Decimal(1500), "kWh"), (Decimal(20), "kWh")]
        assert rows[0].interval_consumption is None and Decimal(rows[1].interval_consumption) == 500
        reset = rows[2]
        assert reset.interval_consumption is None and reset.is_anomaly and "went backwards" in reset.anomaly_note
        assert reset.validated_status.value == "PENDING"
        tx = await create_from_reading(db, rows[1])
        assert Decimal(str(tx.quantity)) == 500
        for no_consumption in (rows[0], reset):
            with pytest.raises(ValueError, match="no consumption"):
                await create_from_reading(db, no_consumption)
        await db.rollback()


@pytest.mark.asyncio
async def test_a04_a05_only_the_meter_register_reaches_the_meter_and_a_backdated_reading_does_not_double_count():
    """Own audit A04: every reading of a meter message convertible to the meter's unit was forwarded, so an export register (kWh)
    sent before the import register became the meter reading. Only the configured meter metric is forwarded now.
    A05: a reading inserted between two others kept the later reading's interval, so consumption was counted twice; the next
    reading's interval is now recomputed. A11: the forwarded reading time was a naive UTC value written to a time-zone column, so
    the database read it as Nairobi time and every edge meter reading was stored three hours early."""
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from uuid import uuid4
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.api.v1.endpoints import iot as ep
    from app.db.session import AsyncSessionLocal
    from app.models.utility_management import DeviceType, ReadingType, UtilityDevice, UtilityReading, UtilityType
    from app.schemas.utility_management import UtilityReadingCreate
    from app.services.edge_ingest import EdgeBatchIn
    from app.services import utility_reading_service as urs
    s = uuid4().hex[:6]
    code = f"POVU-EM-{s}"
    t0 = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as db:
        meter = UtilityDevice(device_code=f"UM-{s}", name=f"POVU incomer {s}", device_type=DeviceType.METER,
                              utility_type=UtilityType.ELECTRICITY, unit_of_measure="kWh", reading_type=ReadingType.CUMULATIVE)
        db.add(meter)
        await db.flush()
        await ep.edge_configure_device(code, ep.EdgeDeviceConfigIn(template="energy_meter", protocol="modbus_tcp", host="10.0.0.9",
                                       port=502, machine_id=f"INC-{s}", utility_device_id=meter.id), db=db, _=None)

        def msg(i, *readings):
            return {"message_id": f"a04-{i}-{s}", "device_code": code, "template": "energy_meter",
                    "readings": [{"machine_id": f"INC-{s}", "metric_name": m, "value": v, "unit": u,
                                  "recorded_at": (t0 + timedelta(hours=4 * i)).isoformat()} for m, v, u in readings]}
        batch = EdgeBatchIn(items=[msg(0, ("export_kwh", 50, "kWh"), ("energy_kwh", 100, "kWh")),
                                   msg(1, ("export_kwh", 55, "kWh"), ("energy_kwh", 200, "kWh"))])
        assert [x["status"] for x in (await ep.edge_ingest(batch, db=db, _=None))["results"]] == ["accepted"] * 2

        async def rows():
            return (await db.execute(select(UtilityReading).where(UtilityReading.device_id == meter.id)
                                     .options(selectinload(UtilityReading.device))
                                     .order_by(UtilityReading.reading_datetime))).scalars().all()
        got = await rows()
        assert [Decimal(r.raw_value) for r in got] == [100, 200], [(r.raw_value, r.reading_datetime) for r in got]
        assert [r.reading_datetime for r in got] == [t0, t0 + timedelta(hours=4)]    # A11: the device's instant, not shifted by +3 h
        assert Decimal(got[1].interval_consumption) == 100

        # A05: a manual reading at 10:00 between 08:00 (100) and 12:00 (200)
        await urs.ingest_reading(db, UtilityReadingCreate(device_id=meter.id, reading_datetime=t0 + timedelta(hours=2),
                                                         raw_value=Decimal(150), unit_of_measure="kWh"))
        await db.flush()
        got = await rows()
        assert [Decimal(r.raw_value) for r in got] == [100, 150, 200]
        assert [None if r.interval_consumption is None else Decimal(r.interval_consumption) for r in got] == [None, 50, 50]
        await db.rollback()


async def _meter(db, ep, s, collector_id=None):
    from app.models.utility_management import DeviceType, ReadingType, UtilityDevice, UtilityType
    meter = UtilityDevice(device_code=f"UM-{s}", name=f"POVU incomer {s}", device_type=DeviceType.METER,
                          utility_type=UtilityType.ELECTRICITY, unit_of_measure="kWh", reading_type=ReadingType.CUMULATIVE)
    db.add(meter)
    await db.flush()
    await ep.edge_configure_device(f"POVU-EM-{s}", ep.EdgeDeviceConfigIn(template="energy_meter", protocol="modbus_tcp", host="10.0.0.9",
                                   port=502, machine_id=f"INC-{s}", utility_device_id=meter.id, collector_id=collector_id), db=db, _=None)
    return meter


@pytest.mark.asyncio
async def test_n016_a_device_answers_only_through_its_collector_and_the_server_template_decides_the_meter_reading():
    """INT-N016: the batch's collector id was never compared with the device binding, so any collector could write any device's
    readings; meter forwarding followed the template the message claimed (a meter message without it reached no meter, a
    non-meter message with it could); the same message id with another body was answered duplicate (the changed reading was lost
    without a trace); and any database error was reported as a duplicate, so the collector dropped readings never stored."""
    from datetime import datetime, timezone
    from sqlalchemy import func, select
    from app.api.v1.endpoints import iot as ep
    from app.db.session import AsyncSessionLocal
    from app.models.iot import SensorDataPoint
    from app.models.utility_management import UtilityReading
    from app.services import edge_ingest
    from app.services.edge_ingest import EdgeBatchIn
    s = uuid.uuid4().hex[:6]
    code = f"POVU-EM-{s}"
    ts = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc).isoformat()

    def msg(i, value, template=None):
        m = {"message_id": f"n016-{i}-{s}", "device_code": code,
             "readings": [{"machine_id": f"INC-{s}", "metric_name": "energy_kwh", "value": value, "unit": "kWh", "recorded_at": ts}]}
        return {**m, "template": template} if template else m
    async with AsyncSessionLocal() as db:
        meter = await _meter(db, ep, s, collector_id=f"edge-gate-{s}")
        await db.commit()
        # another collector cannot write this device
        r = (await ep.edge_ingest(EdgeBatchIn(collector_id="edge-1", items=[msg(1, 100)]), db=db, _=None))["results"][0]
        assert r["status"] == "rejected" and "collector" in r["error"], r
        # its own collector can; the message claims no template, the server's energy_meter forwards the reading to the meter
        r = (await ep.edge_ingest(EdgeBatchIn(collector_id=f"edge-gate-{s}", items=[msg(1, 100)]), db=db, _=None))["results"][0]
        assert r["status"] == "accepted", r
        n = (await db.execute(select(func.count()).select_from(UtilityReading).where(UtilityReading.device_id == meter.id))).scalar()
        assert n == 1
        # the same id with another body is a conflict, not a duplicate
        r = (await ep.edge_ingest(EdgeBatchIn(collector_id=f"edge-gate-{s}", items=[msg(1, 999)]), db=db, _=None))["results"][0]
        assert r["status"] == "conflict", r
        r = (await ep.edge_ingest(EdgeBatchIn(collector_id=f"edge-gate-{s}", items=[msg(1, 100)]), db=db, _=None))["results"][0]
        assert r["status"] == "duplicate", r

        # a database error that is not this message stored already is an error the collector retries, not a duplicate
        real = edge_ingest.ingest_reading

        async def broken(db_, reading, **kw):
            from sqlalchemy.exc import IntegrityError
            raise IntegrityError("INSERT", {}, Exception("check constraint violated"))
        edge_ingest.ingest_reading = broken
        try:
            r = (await ep.edge_ingest(EdgeBatchIn(collector_id=f"edge-gate-{s}", items=[msg(2, 120)]), db=db, _=None))["results"][0]
        finally:
            edge_ingest.ingest_reading = real
        assert r["status"] == "error", r
        r = (await ep.edge_ingest(EdgeBatchIn(collector_id=f"edge-gate-{s}", items=[msg(2, 120)]), db=db, _=None))["results"][0]
        assert r["status"] == "accepted", r
        assert (await db.execute(select(func.count()).select_from(SensorDataPoint).where(SensorDataPoint.machine_id == f"INC-{s}"))).scalar() == 2


@pytest.mark.asyncio
async def test_n017_readings_of_one_meter_take_turns_and_an_inserted_reading_rechecks_the_next_jump():
    """INT-N017: two readings of one cumulative meter stored at the same time both took the same previous reading (both intervals
    counted the same consumption) and nothing kept one reading per meter and time; a reading inserted before an existing one
    recomputed that reading's interval but not its jump check, so an approved reading kept an implausible interval."""
    import asyncio
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from sqlalchemy import select, text
    from sqlalchemy.exc import IntegrityError
    from app.api.v1.endpoints import iot as ep
    from app.db.session import AsyncSessionLocal
    from app.models.utility_management import UtilityReading, ValidatedStatus
    from app.schemas.utility_management import UtilityReadingCreate
    from app.services import utility_reading_service as urs
    s = uuid.uuid4().hex[:6]
    t0 = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)

    def rd(meter, h, v):
        return UtilityReadingCreate(device_id=meter.id, reading_datetime=t0 + timedelta(hours=h), raw_value=Decimal(v), unit_of_measure="kWh")
    async with AsyncSessionLocal() as db:
        meter = await _meter(db, ep, s)
        await urs.ingest_reading(db, rd(meter, 0, 1000))
        await db.commit()
    # two readings at once: the second waits for the first and takes it as its previous reading
    async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
        await urs.ingest_reading(a, rd(meter, 2, 1100))
        race = asyncio.create_task(urs.ingest_reading(b, rd(meter, 4, 1200)))
        for _ in range(100):
            await asyncio.sleep(0.05)
            async with AsyncSessionLocal() as w:
                if (await w.execute(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                                         "AND datname = current_database()"))).scalar():
                    break
        assert not race.done()
        await a.commit()
        await race
        await b.commit()
    async with AsyncSessionLocal() as db:
        got = (await db.execute(select(UtilityReading).where(UtilityReading.device_id == meter.id)
                                .order_by(UtilityReading.reading_datetime))).scalars().all()
        assert [None if r.interval_consumption is None else Decimal(r.interval_consumption) for r in got] == [None, 100, 100]
        with pytest.raises(IntegrityError):                 # one reading per meter and time is a database rule as well
            await db.execute(text("INSERT INTO utility_readings (id, reading_no, device_id, reading_datetime, raw_value, unit_of_measure, "
                                  "source_method, quality, is_anomaly, validated_status, created_at, updated_at) VALUES (gen_random_uuid(), "
                                  ":n, :d, :t, 1, 'kWh', 'MANUAL', 'GOOD', false, 'PENDING', now(), now())"),
                             {"n": f"N017-{s}", "d": meter.id, "t": t0 + timedelta(hours=2)})
        await db.rollback()
        # a reading inserted at 3h of 101 makes the 4h interval (1200 - 101) a jump far above the threshold: back to review
        await urs.ingest_reading(db, rd(meter, 3, 101))
        await db.commit()
        nxt = (await db.execute(select(UtilityReading).where(UtilityReading.device_id == meter.id,
                                                             UtilityReading.reading_datetime == t0 + timedelta(hours=4)))).scalar_one()
        assert nxt.validated_status == ValidatedStatus.PENDING and nxt.is_anomaly and "jump" in (nxt.anomaly_note or "").lower(), \
            (nxt.validated_status, nxt.anomaly_note)
