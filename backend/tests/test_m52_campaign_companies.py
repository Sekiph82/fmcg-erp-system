"""M52: the e-mail campaign form offers only the caller's ACTIVE company. It used to list every active company; choosing
another one was refused (wrong_company) and it showed company names the caller has no access to. DB part needs M52_DB=1."""
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest.mark.asyncio
async def test_campaign_company_list_is_the_active_company_only():
    from app.api.v1.endpoints import crm_pipeline as ep
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company
    from app.services.company_users import active_company

    s = uuid.uuid4().hex[:6]
    try:
        async with AsyncSessionLocal() as db:
            here = await active_company(db)
            db.add_all([Company(name=f"POVU Tanzania (synthetic {s})", short_code=f"T{s}"), Company(name=f"POVU closed (synthetic {s})", short_code=f"C{s}", is_active=False)])
            await db.flush()
            got = await ep.campaign_companies(db=db)
            assert [c["id"] for c in got] == [str(here)] and got[0]["name"]
            await db.rollback()
    finally:
        await engine.dispose()
