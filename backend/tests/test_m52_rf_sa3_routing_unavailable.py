"""M52 RF SA-3: round-robin lead routing skips an unavailable owner (DB part needs M52_DB=1).

Owners are skipped when they are inactive users or have a voice-agent profile marked unavailable; they re-join the rotation when they
are available again; when every owner of a rule is away the next matching rule takes the lead, and when nobody is left the lead
stays unassigned instead of landing on an absent person. Synthetic POVU data only. The rules only match this test's records
(source_detail tag) and are switched off at the end.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_round_robin_skips_unavailable_and_inactive_owners():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.crm import CRMRecord, CRMRecordType, CRMRoutingRule
    from app.models.user import User
    from app.models.voip import VoiceAgentProfile
    from app.services import crm_routing_service as rt

    s = uuid.uuid4().hex[:8]
    tag = f"povu-sa3-{s}"

    def user(key, active=True):
        return User(id=uuid.uuid4(), email=f"{key}-{s}@povu-demo.test", username=f"syn-{key}-{s}", hashed_password="x",
                    full_name=f"Rep {key}", is_active=active)

    a, b, c, away, gone, solo = user("a"), user("b"), user("c"), user("away"), user("gone", active=False), user("solo")
    async with AsyncSessionLocal() as db:
        db.add_all([a, b, c, away, gone, solo])
        await db.flush()
        db.add(VoiceAgentProfile(user_id=away.id, phone_number="+254700000090", available=False))
        r1 = CRMRoutingRule(name=f"POVU round robin {s}", priority=-1000, conditions={"source_detail": tag}, method="ROUND_ROBIN",
                            user_ids=[str(x.id) for x in (a, b, away, gone, c)], state={})
        r2 = CRMRoutingRule(name=f"POVU fallback {s}", priority=-999, conditions={"source_detail": tag}, method="FIXED",
                            user_ids=[str(solo.id)], state={})
        db.add_all([r1, r2])
        await db.commit()
        ids = {str(x.id): n for x, n in ((a, "a"), (b, "b"), (c, "c"), (away, "away"), (gone, "gone"), (solo, "solo"))}

        async def lead() -> str:
            rec = CRMRecord(record_type=CRMRecordType.LEAD, company_name=f"POVU AllClean 1 L lead {uuid.uuid4().hex[:6]}", source_detail=tag)
            got = await rt.route(db, rec)
            await db.commit()
            assert got == rec.assigned_rep_id
            return ids.get(got, got)

        # the unavailable and the inactive owner never get a lead
        assert [await lead() for _ in range(6)] == ["a", "b", "c", "a", "b", "c"]

        # b goes away mid-rotation: skipped from now on (the rotation carries on after c)
        db.add(VoiceAgentProfile(user_id=b.id, phone_number="+254700000091", available=False))
        await db.commit()
        assert [await lead() for _ in range(3)] == ["a", "c", "a"]

        # b is back: rejoins the rotation
        prof = await db.get(VoiceAgentProfile, b.id)
        prof.available = True
        await db.commit()
        assert [await lead() for _ in range(3)] == ["b", "c", "a"]

        # everybody of the first rule is away: the next matching rule takes the lead
        for x, phone in ((a, "+254700000092"), (b, None), (c, "+254700000093")):
            p = await db.get(VoiceAgentProfile, x.id)
            if p is None:
                db.add(VoiceAgentProfile(user_id=x.id, phone_number=phone, available=False))
            else:
                p.available = False
        await db.commit()
        assert await lead() == "solo"

        # nobody left at all: the lead stays unassigned (None), never given to an absent owner
        (await db.get(User, solo.id)).is_active = False
        await db.commit()
        assert await lead() not in set(ids.values())          # unassigned (None), or only by an unrelated company-wide rule

        # an already assigned lead is not touched by routing
        pre = CRMRecord(record_type=CRMRecordType.LEAD, company_name="POVU AllClean 5 L lead pre", source_detail=tag, assigned_rep_id="rep-fixed")
        assert await rt.route(db, pre) is None and pre.assigned_rep_id == "rep-fixed"

        for rule in (await db.execute(select(CRMRoutingRule).where(CRMRoutingRule.id.in_([r1.id, r2.id])))).scalars():
            rule.active = False
        await db.commit()
