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
