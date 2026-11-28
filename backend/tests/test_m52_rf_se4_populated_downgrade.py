"""M52 review finding SE-4: populated round trip head -> 20261201_0081 -> head (needs M52_DB=1 on a disposable database at head).

Rows are written through the app at head, then `alembic downgrade 20261201_0081` (the previous head, i.e. every M52 migration
0082..0092 is reversed) and `alembic upgrade head` run as real subprocesses against the same database. Asserted after each step:
the customer, product and user rows survive with their values; alembic_version is 20261201_0081 / head; the new M-Pesa reversal
table (0092, payment evidence) is archived by the downgrade rather than dropped (app.db.downgrade_archive) and exists again
after the upgrade. The round-trip label printed in the log is "head -> 20261201_0081 -> head" (the old gate label said "0087 -> 0087").
The verification connection is the migration/owner role (superuser or BYPASSRLS) because FORCE ROW LEVEL SECURITY hides tenant rows
from the API role. Synthetic POVU data only. Takes a few minutes.
"""
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
BACKEND = Path(__file__).resolve().parents[1]
PREV_HEAD = "20261201_0081"
from alembic.config import Config as _Cfg
from alembic.script import ScriptDirectory as _SD
_cfg = _Cfg(str(BACKEND / "alembic.ini"))
_cfg.set_main_option("script_location", str(BACKEND / "alembic"))
HEAD = _SD.from_config(_cfg).get_current_head()   # never pinned: new migrations must not break this test
LABEL = f"head -> {PREV_HEAD} -> head"


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _alembic(*args: str) -> str:
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=dict(os.environ), capture_output=True,
                       text=True, timeout=1800, encoding="utf-8", errors="replace")
    assert r.returncode == 0, f"alembic {' '.join(args)} failed:\n{(r.stdout + r.stderr)[-3000:]}"
    return r.stdout + r.stderr


@DB
@pytest.mark.asyncio
async def test_populated_downgrade_to_previous_head_and_back_keeps_rows_and_archives_evidence():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal, engine
    from app.models.master import Product, ProductCategory
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User

    s = uuid4().hex[:8]
    sku, code, uname = f"POVU-ALC-{s}", f"RT-{s}", f"rt{s}"
    async with AsyncSessionLocal() as db:
        head = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
        db.add_all([Customer(code=code, name="POVU Duka Round Trip", channel=CustomerChannel.RETAIL, currency="KES"),
                    Product(sku=sku, name="POVU AllClean 1 L", category=ProductCategory.HOUSEHOLD, selling_price=Decimal("350")),
                    User(email=f"{uname}@povu.example", username=uname, full_name="POVU Round Trip", hashed_password="x")])
        await db.commit()
    assert head == HEAD, f"the disposable database must be at the current head, found {head}"
    await engine.dispose()                                         # no idle connection may hold a lock during DDL

    owner = create_async_engine(settings.MIGRATION_DATABASE_URL or os.environ.get("DATABASE_URL") or settings.DATABASE_URL)

    async def snapshot():
        async with owner.connect() as c:
            one = lambda sql, **p: c.execute(text(sql), p)           # noqa: E731
            ver = (await one("SELECT version_num FROM alembic_version")).scalar_one()
            cust = (await one("SELECT name, currency FROM customers WHERE code = :c", c=code)).one()
            prod = (await one("SELECT name, selling_price FROM products WHERE sku = :s", s=sku)).one()
            usr = (await one("SELECT full_name FROM users WHERE username = :u", u=uname)).scalar_one()
            live = (await one("SELECT to_regclass('public.mpesa_reversals') IS NOT NULL")).scalar_one()
            arch = (await one("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'mpesa_reversals_archived_%'")).scalar_one()
        return ver, tuple(cust), (prod[0], Decimal(prod[1])), usr, live, arch

    try:
        ver0, cust0, prod0, usr0, live0, arch0 = await snapshot()
        assert ver0 == HEAD and live0 and cust0 == ("POVU Duka Round Trip", "KES") and prod0 == ("POVU AllClean 1 L", Decimal("350"))

        print(f"populated round trip {LABEL}: downgrade")
        _alembic("downgrade", PREV_HEAD)
        ver1, cust1, prod1, usr1, live1, arch1 = await snapshot()
        assert ver1 == PREV_HEAD, f"{LABEL}: stopped at {ver1}"
        assert (cust1, prod1, usr1) == (cust0, prod0, usr0)         # rows survive the downgrade
        assert not live1 and arch1 == arch0 + 1                     # the 0092 table is archived, not dropped

        print(f"populated round trip {LABEL}: upgrade")
        _alembic("upgrade", "head")
        ver2, cust2, prod2, usr2, live2, arch2 = await snapshot()
        assert ver2 == HEAD, f"{LABEL}: did not return to head ({ver2})"
        assert (cust2, prod2, usr2) == (cust0, prod0, usr0)         # rows survive the upgrade back
        assert live2 and arch2 == arch1                             # the table is recreated, the archive is kept
        async with owner.connect() as c:
            null_company = (await c.execute(text("SELECT count(*) FROM customers WHERE company_id IS NULL"))).scalar_one()
        assert null_company == 0                                    # tenancy columns are filled again after the round trip
        print(f"populated round trip {LABEL}: OK")
    finally:
        await owner.dispose()
