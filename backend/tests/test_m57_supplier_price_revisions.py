"""M57.S01.T014 (audit X3) supplier-item price history through the real app (needs ECO_DB=1, a disposable PostgreSQL).

Every change of price, currency, UoM, MOQ, pack size or validity becomes an immutable, effective-dated revision (database trigger,
so every writer is covered); DELETE deactivates instead of erasing; existing rows are migrated to revision 1 with their UoM.
Synthetic POVU home-care data only.
"""
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
BACKEND = Path(__file__).resolve().parents[1]
BASE = "/api/v1/procurement/suggestions/supplier-prices"


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def _world(s):
    from app.db.session import AsyncSessionLocal
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.user import User
    async with AsyncSessionLocal() as db:
        user = User(email=f"sp-{s}@povu.example", username=f"sp{s}", full_name="POVU buyer", hashed_password="x", is_superuser=True)
        sup = Supplier(code=f"POVU-SUP-{s}", name=f"POVU surfactant supplier {s}")
        mat = Material(code=f"POVU-SLES-{s}", name=f"POVU SLES 70% {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([user, sup, mat])
        await db.commit()
        return user, sup.id, mat.id


@DB
@pytest.mark.asyncio
async def test_price_changes_become_immutable_effective_dated_revisions():
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app

    s = uuid4().hex[:8]
    user, sup_id, mat_id = await _world(s)
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            body = {"supplier_id": str(sup_id), "material_id": str(mat_id), "unit_price": "182.50", "currency": "KES",
                    "moq": "200", "valid_from": "2026-12-01"}
            assert (await c.post(BASE, json={**body, "currency": "kes"})).status_code == 422      # ISO code only
            assert (await c.post(BASE, json={**body, "unit_price": "0"})).status_code == 422     # no zero price
            r = await c.post(BASE, json=body)
            assert r.status_code == 201, r.text
            sip = r.json()
            assert sip["uom"] == "KG"                                                           # defaults to the material unit
            pid = sip["id"]
            # a commercial change -> new revision; a non-commercial one (notes) -> none
            assert (await c.patch(f"{BASE}/{pid}", json={"unit_price": "176.00", "uom": "DRUM", "moq": "4",
                                                          "valid_from": "2027-01-01"})).status_code == 200
            assert (await c.patch(f"{BASE}/{pid}", json={"notes": "POVU contract note"})).status_code == 200
            revs = (await c.get(f"{BASE}/{pid}/revisions")).json()
            assert [r["revision_no"] for r in revs] == [2, 1]
            assert float(revs[1]["unit_price"]) == 182.5 and revs[1]["uom"] == "KG" and revs[1]["valid_from"] == "2026-12-01"
            assert float(revs[0]["unit_price"]) == 176 and revs[0]["uom"] == "DRUM" and float(revs[0]["moq"]) == 4
            assert revs[0]["changed_by"] == str(user.id)
            # DELETE keeps the row and its history
            assert (await c.delete(f"{BASE}/{pid}")).status_code == 204
            rows = (await c.get(BASE, params={"material_id": str(mat_id)})).json()
            assert [r["is_active"] for r in rows if r["id"] == pid] == [False]
            assert len((await c.get(f"{BASE}/{pid}/revisions")).json()) == 2
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    async with AsyncSessionLocal() as db:
        for stmt in ("UPDATE supplier_item_price_revisions SET unit_price = 1 WHERE price_id = :p",
                     "DELETE FROM supplier_item_price_revisions WHERE price_id = :p"):
            with pytest.raises(DBAPIError, match="immutable price history"):
                await db.execute(text(stmt), {"p": pid})
            await db.rollback()
        # a writer outside the API (bulk SQL) is covered too
        await db.execute(text("UPDATE supplier_item_prices SET currency = 'USD', unit_price = 1.35 WHERE id = :p"), {"p": pid})
        await db.commit()
        n = (await db.execute(text("SELECT max(revision_no) FROM supplier_item_price_revisions WHERE price_id = :p"), {"p": pid})).scalar()
        assert n == 3


@DB
def test_existing_rows_are_migrated_to_revision_one_with_their_unit():
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = os.environ["DATABASE_URL"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def alembic(*args):
        r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0, r.stderr[-2000:]

    async def sql(stmt, **kw):
        eng = create_async_engine(url)
        async with eng.begin() as c:
            res = (await c.execute(text(stmt), kw)).all() if stmt.lstrip().upper().startswith("SELECT") else await c.execute(text(stmt), kw)
        await eng.dispose()
        return res

    s = uuid4().hex[:8]
    alembic("downgrade", "20261208_0099")
    _user, sup_id, mat_id = asyncio.run(_world(s))
    asyncio.run(sql("INSERT INTO supplier_item_prices (id, supplier_id, material_id, unit_price, currency, moq, lead_time_days, "
                    "buffer_days, customs_days, priority, is_active, created_at, updated_at) "
                    "VALUES (gen_random_uuid(), :s, :m, 950, 'KES', 25, 7, 0, 0, 'PRIMARY', true, now(), now())", s=sup_id, m=mat_id))
    alembic("upgrade", "head")
    rows = asyncio.run(sql("SELECT r.revision_no, r.unit_price, r.uom, p.uom FROM supplier_item_price_revisions r "
                           "JOIN supplier_item_prices p ON p.id = r.price_id WHERE p.material_id = :m", m=mat_id))
    assert [(r[0], int(r[1]), r[2], r[3]) for r in rows] == [(1, 950, "KG", "KG")]
