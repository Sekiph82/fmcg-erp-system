"""M57.S01.T012 (audit D5): catalogued business events are written in the same transaction as the business change.

On a disposable PostgreSQL (ECO_DB=1): a QC inspection that turns FAILED and a stock receipt through the real API each leave one
event (sequence numbered) and one PENDING delivery for a matching subscription; a rolled-back change leaves none; a status that
stays FAILED does not fire twice; a non-matching subscription gets no delivery. Synthetic POVU data only.
"""
import os
import uuid
from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy import select

from tests.test_m48_s01_t014_scan_flows import _barcode, _client, _guard_db, _person

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine(monkeypatch):
    from app.core import token_blocklist
    monkeypatch.setattr(token_blocklist, "_get_redis", lambda: None)
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def _events(db, ref_id):
    from app.models.webhook import DeliveryAttempt, EventLog
    logs = (await db.execute(select(EventLog).where(EventLog.reference_id == str(ref_id)))).scalars().all()
    deliveries = (await db.execute(select(DeliveryAttempt).where(
        DeliveryAttempt.event_log_id.in_([e.id for e in logs] or [uuid.uuid4()])))).scalars().all()
    return logs, deliveries


@DB
@pytest.mark.asyncio
async def test_events_commit_with_the_change_and_roll_back_with_it():
    from app.db.session import AsyncSessionLocal
    from app.models.quality import QCInspection, QCStatus, QCType
    from app.models.webhook import Subscription
    _guard_db()
    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        sub = Subscription(name=f"POVU QC listener {s}", endpoint_url="https://hooks.povu-demo.example.com/qc",
                           event_codes=["quality.inspection_failed", "inventory.moved"], active_flag=True)
        other = Subscription(name=f"POVU sales listener {s}", endpoint_url="https://hooks.povu-demo.example.com/so",
                             event_codes=["sales_order.confirmed"], active_flag=True)
        qc = QCInspection(inspection_no=f"QC-POVU-{s}", qc_type=QCType.FINISHED_GOODS, inspection_date=date(2026, 11, 30))
        db.add_all([sub, other, qc])
        await db.commit()
        qc_id = qc.id
        assert await _events(db, qc_id) == ([], [])          # created PENDING: nothing catalogued happened

        qc.status = QCStatus.FAILED
        await db.flush()
        assert len((await _events(db, qc_id))[0]) == 1       # staged in the same transaction as the change ...
        await db.rollback()                                    # ... the change is abandoned ...
        assert (await _events(db, qc_id))[0] == []            # ... and so is its event

        qc = await db.get(QCInspection, qc_id)
        qc.status = QCStatus.FAILED
        await db.commit()
        logs, deliveries = await _events(db, qc.id)
        assert [e.event_code for e in logs] == ["quality.inspection_failed"]
        env = logs[0].payload
        assert env["data"]["status"] == "FAILED" and env["data"]["previous_status"] == "PENDING"
        assert env["data"]["number"] == f"QC-POVU-{s}" and logs[0].sequence_no is not None
        assert [d.subscription_id for d in deliveries] == [sub.id] and deliveries[0].status.name == "PENDING"

        qc.notes = "re-checked, still failing"                 # stays FAILED: no second event
        await db.commit()
        assert len((await _events(db, qc.id))[0]) == 1
        first_seq = logs[0].sequence_no

    async with AsyncSessionLocal() as db:
        from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
        clerk, _ = await _person(db, "inventory.view", "inventory.receive_all")
        wh = Warehouse(code=f"M57-EV-{s}", name=f"POVU FG Mombasa {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        p = Product(sku=f"POVU-WC-1KG-{s}", barcode=_barcode(s), name=f"POVU WhiteCare 1 kg {s}",
                    category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        db.add_all([wh, p])
        await db.commit()
        wh_id, p_id = wh.id, p.id
    async with _client(clerk) as c:
        r = await c.post("/api/v1/inventory/stock/entry", json={"product_id": str(p_id), "warehouse_id": str(wh_id),
                                                               "quantity": "24", "reference": f"GRN-EV-{s}"})
        assert r.status_code == 201, r.text
    async with AsyncSessionLocal() as db:
        logs, deliveries = await _events(db, r.json()["id"])
        assert [e.event_code for e in logs] == ["inventory.moved"] and logs[0].sequence_no > first_seq
        assert logs[0].payload["data"]["movement_type"] == "RECEIPT" and float(logs[0].payload["data"]["quantity"]) == 24
        assert len(deliveries) == 1
