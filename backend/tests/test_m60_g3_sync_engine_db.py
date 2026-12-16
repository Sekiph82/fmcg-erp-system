"""M60 group G3 sync engine reliability (needs M60_DB=1, disposable PostgreSQL). Synthetic POVU data only.

INT-148 (INT-004/012): inbound full snapshot keeps rows that fail validation as 'seen' and skips deactivation for that run.
"""
import os
import uuid

import pytest

from app.services import data_sync_service as dss

DB = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
MAP = [{"target": "code", "source": "Code", "transforms": ["trim", "upper"]},
       {"target": "name", "source": "Name", "transforms": ["trim"]},
       {"target": "credit_limit", "source": "Limit", "transforms": ["number"]}]


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def test_final_status_mapping():
    assert dss.final_status({"create": 3, "error": 0}) == "SUCCESS"
    assert dss.final_status({"create": 2, "error": 1}) == "PARTIAL_SUCCESS"
    assert dss.final_status({"unchanged": 2, "error": 1}) == "PARTIAL_SUCCESS"
    assert dss.final_status({"error": 4}) == "FAILED"
    assert set(dss.ROLLBACKABLE) <= set(dss.RUN_STATUSES) and "DONE" not in dss.RUN_STATUSES


def test_key_parsed_from_failing_row():
    from types import SimpleNamespace as NS
    sync = NS(mapping=MAP)
    spec = dss.TARGETS["customers"]
    assert dss._parse_key(sync, {"Code": " ab-1 ", "Limit": "x"}, spec) == "AB-1"
    assert dss._parse_key(sync, {"Limit": "1"}, spec) is None


@DB
@pytest.mark.asyncio
async def test_int148_validation_error_keeps_key_seen_and_skips_deactivation():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    hdr = "Code,Name,Limit\n"
    async with AsyncSessionLocal() as db:
        sync = SyncDefinition(name=f"G3 snapshot {s}", source_kind="UPLOAD", target="customers", key_field="code", mapping=MAP,
                              conflict_rule="source_wins", delete_mode="deactivate", history=[])
        db.add(sync)
        await db.commit()
        r1 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,100\nG3{s}-2,Outlet Two,200\nG3{s}-3,Outlet Three,300\n", "csv"),
                              dry_run=False, user="t")
        await db.commit()
        assert r1.status == "SUCCESS" and r1.counts["create"] == 3
        # row 1 now has a bad number (key parseable) and row 3 vanished: nothing may be deactivated, status PARTIAL_SUCCESS
        r2 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,oops\nG3{s}-2,Outlet Two,200\n", "csv"),
                              dry_run=False, user="t")
        await db.commit()
        assert r2.status == "PARTIAL_SUCCESS" and r2.counts["error"] == 1 and r2.counts["delete"] == 0
        assert r2.warnings == ["deactivation skipped: 1 validation errors"]
        rows = {c.code: c for c in (await db.execute(select(Customer).where(Customer.code.like(f"G3{s}-%")))).scalars()}
        assert all(c.is_active for c in rows.values())
        # clean full snapshot afterwards: row 3 is deactivated; row 1 (failed before) was not wrongly dropped
        r3 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,100\nG3{s}-2,Outlet Two,200\n", "csv"),
                              dry_run=False, user="t")
        await db.commit()
        assert r3.status == "SUCCESS" and r3.counts["delete"] == 1 and not r3.warnings
        await db.refresh(rows[f"G3{s}-3"])
        assert rows[f"G3{s}-3"].is_active is False and rows[f"G3{s}-1"].is_active
        # every row invalid -> FAILED, still no deactivation; rollback is refused for FAILED, allowed for PARTIAL/SUCCESS
        r4 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,bad\n", "csv"), dry_run=False, user="t")
        assert r4.status == "FAILED" and r4.warnings
        with pytest.raises(dss.SyncError):
            await dss.rollback(db, r4, "t")
        await db.commit()
