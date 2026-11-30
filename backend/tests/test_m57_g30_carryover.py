"""M57.S01.T018 (G30 carry-over) through the real app on a disposable PostgreSQL (ECO_DB=1).

Price lists: submitter/reviewer/activator are the signed-in user (typed names ignored), only UNDER_REVIEW can be reviewed, the
submitter cannot approve their own list, a reviewer needs pricing.approve or sales.approve, and a DRAFT can no longer be activated
without review. Master lists come back in a deterministic order. Synthetic POVU data only.
"""
import os
import uuid
from datetime import date

import pytest
import pytest_asyncio

from tests.test_m48_s01_t014_scan_flows import _client, _guard_db, _person

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine(monkeypatch):
    from app.core import token_blocklist
    monkeypatch.setattr(token_blocklist, "_get_redis", lambda: None)
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_price_list_approval_is_bound_to_the_signed_in_user_and_four_eyes():
    from app.db.session import AsyncSessionLocal
    _guard_db()
    async with AsyncSessionLocal() as db:
        maker, maker_id = await _person(db, "sales.view", "sales.create", "sales.approve")
        checker, checker_id = await _person(db, "sales.view", "pricing.approve")
        clerk, _ = await _person(db, "sales.view", "sales.create")
        await db.commit()
    s = uuid.uuid4().hex[:6].upper()
    body = {"price_list_code": f"PL-POVU-{s}", "price_list_name": "POVU home care wholesale", "valid_from": str(date.today()),
            "created_by": "typed somebody"}
    async with _client(maker) as c:
        r = await c.post("/api/v1/price-lists/", json=body)
        assert r.status_code in (200, 201), r.text
        pl = r.json()["id"]
        assert r.json().get("created_by", "").startswith("m48scan")          # session user, not the typed name
        assert (await c.post(f"/api/v1/price-lists/{pl}/activate")).status_code == 400   # DRAFT cannot go live unreviewed
        assert (await c.post(f"/api/v1/price-lists/{pl}/approve", json={"action": "APPROVED"})).status_code == 409   # not submitted
        r = await c.post(f"/api/v1/price-lists/{pl}/submit", json={"submitted_by": "Typed Name"})
        assert r.status_code == 200 and r.json()["status"] == "UNDER_REVIEW", r.text
        r = await c.post(f"/api/v1/price-lists/{pl}/approve", json={"action": "APPROVED", "reviewed_by": "Someone Else"})
        assert r.status_code == 403 and "another approver" in r.text, r.text      # own submission
    async with _client(clerk) as c:
        assert (await c.post(f"/api/v1/price-lists/{pl}/approve", json={"action": "APPROVED"})).status_code == 403   # no right
    async with _client(checker) as c:
        r = await c.post(f"/api/v1/price-lists/{pl}/approve", json={"action": "APPROVED", "reviewed_by": "Typed Name"})
        assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
        assert r.json()["approved_by"].startswith("m48scan") and r.json()["approved_by"] != "Typed Name"
        hist = (await c.get(f"/api/v1/price-lists/{pl}/approvals")).json()
        assert {h["action"] for h in hist} == {"SUBMITTED", "APPROVED"}
        assert all("Typed" not in (h["submitted_by"] or "") + (h["reviewed_by"] or "") for h in hist)
        r = await c.post(f"/api/v1/price-lists/{pl}/activate")
        assert r.status_code == 200 and r.json()["status"] == "ACTIVE", r.text


@DB
@pytest.mark.asyncio
async def test_master_lists_are_ordered_by_business_key():
    from app.crud import master as crud
    from app.db.session import AsyncSessionLocal
    from app.models.master import Warehouse, WarehouseType
    _guard_db()
    s = uuid.uuid4().hex[:6].upper()
    async with AsyncSessionLocal() as db:
        for code in ("C", "A", "B"):
            db.add(Warehouse(code=f"ZZ-{s}-{code}", name=f"POVU store {code}", warehouse_type=WarehouseType.FINISHED_GOODS))
        await db.commit()
        rows = await crud._list(db, Warehouse, skip=0, limit=1000)
        mine = [w.code for w in rows if w.code.startswith(f"ZZ-{s}")]
        assert mine == sorted(mine) and len(mine) == 3
        codes = [w.code for w in rows]
        assert codes == sorted(codes)
