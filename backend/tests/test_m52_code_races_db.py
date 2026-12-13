"""Two requests at the same moment (M52 walk, 3 workers, 2026-12-13), on a disposable PostgreSQL (M52_DB=1):

* two leads saved at once each get their own LD- code; before the fix both read the same highest code and the
  second save failed with a 500 on crm_records_lead_code_key;
* two finance approvals of the posting rules at once both succeed; before the fix both created the mandatory-posting
  setting and the second failed with a 500 on uq_system_configs_company_key.
Synthetic POVU data only.
"""
import asyncio
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_two_leads_at_once_get_distinct_codes():
    from app.db.session import AsyncSessionLocal
    from app.schemas.crm import CRMRecordCreate
    from app.services.crm_pipeline_service import create_record

    s = uuid.uuid4().hex[:6]

    async def one(i):
        async with AsyncSessionLocal() as db:
            rec = await create_record(db, CRMRecordCreate(company_name=f"POVU Duka {s}-{i}"))
            return rec.lead_code

    codes = await asyncio.gather(*(one(i) for i in range(6)))
    assert len(set(codes)) == 6, codes
    assert all(c.startswith("LD-") for c in codes)


async def test_two_posting_rule_approvals_at_once():
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.user import User
    from app.models.utilities import SystemConfig
    from app.services.posting_rules_catalog import MANDATORY_KEY, approve

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        u = User(email=f"cfo-{s}@example.com", username=f"m52cfo{s}", full_name="Wanjiru Otieno", hashed_password="x")
        db.add(u)
        await db.commit()
        uid = u.id

    async def one():
        async with AsyncSessionLocal() as db:
            n = await approve(db, uid)
            await db.commit()
            return n

    results = await asyncio.gather(one(), one(), one())
    assert all(isinstance(n, int) for n in results)
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(func.count()).select_from(SystemConfig).where(SystemConfig.key == MANDATORY_KEY))).scalar()
        assert rows == 1
