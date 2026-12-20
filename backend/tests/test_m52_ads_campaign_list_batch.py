"""Ad campaign list: the whole list is loaded in a fixed number of queries (DB part needs M48_DB=1).

GET /ads/campaigns serialised each campaign tree with its own queries (child nodes, account, controls, approvals,
mutations): about five per campaign. In the M52 closure walk DB the ads pages slowed down as campaigns accumulated
and the campaign card waits timed out. The list must equal the single-tree answer and its query count must stay flat.
"""
import os
import uuid
from types import SimpleNamespace

import pytest

from tests.m48_ads_support import (DB, approve, campaign_body, client, login, setup_account,  # noqa: F401
                                   sim)  # noqa: F401  (sim is a fixture)


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M48_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def _count_queries(coro_fn):
    from sqlalchemy import event
    from app.db.session import engine
    n = {"q": 0}

    def hook(*_a, **_k):
        n["q"] += 1
    event.listen(engine.sync_engine, "before_cursor_execute", hook)
    try:
        out = await coro_fn()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", hook)
    return out, n["q"]


@DB
@pytest.mark.asyncio
async def test_campaign_list_equals_single_tree_and_query_count_is_flat(sim):
    from app.api.v1.endpoints import ads as ep
    from app.db.session import AsyncSessionLocal
    from app.models.crm import AdAccount
    from app.models.m48_ads import AdCampaignNode
    p = await setup_account("meta")
    aid = uuid.UUID(p["account"])
    async with client() as ca, client() as cb:
        await login(ca, p["author"])
        await login(cb, p["approver"])
        made = []
        for i in range(3):
            r = await ca.post("/api/v1/ads/campaigns", json=campaign_body("meta", p["account"], f"POVU AllClean list {i} {uuid.uuid4().hex[:4]}"))
            assert r.status_code == 201, r.text
            made.append(r.json()["id"])
        await approve(ca, cb, made[0], "SUBMIT")                         # approvals on one tree
        r = await ca.post(f"/api/v1/ads/campaigns/{made[0]}/submit")     # mutations (created paused on the simulator)
        assert r.status_code == 200, r.text
        await ca.post(f"/api/v1/ads/campaigns/{made[1]}/approvals", json={"action": "SUBMIT"})   # a pending approval

    boss = SimpleNamespace(id=None, username="admin", email=None, full_name=None, is_superuser=True)
    outsider = SimpleNamespace(id=None, username="not-a-member", email=None, full_name=None, is_superuser=False)
    async with AsyncSessionLocal() as db:
        listed, q_small = await _count_queries(lambda: ep.campaigns(aid, db, boss))
        assert {t["id"] for t in listed} == set(made)
        acct = await db.get(AdAccount, aid)
        for t in listed:                                                 # same answer as the per-tree serializer
            root = await db.get(AdCampaignNode, uuid.UUID(t["id"]))
            assert t == await ep._tree_out(db, root, acct, boss), t["name"]
        sub = next(t for t in listed if t["id"] == made[0])
        assert sub["status"] == "PAUSED" and all(n["provider_id"] for n in sub["nodes"])
        assert any(a["status"] == "PENDING" for a in next(t for t in listed if t["id"] == made[1])["approvals"])
        assert await ep.campaigns(aid, db, outsider) == []               # members only, as before

    async with client() as ca:
        await login(ca, p["author"])
        for i in range(8):
            r = await ca.post("/api/v1/ads/campaigns", json=campaign_body("meta", p["account"], f"POVU AllClean more {i} {uuid.uuid4().hex[:4]}"))
            assert r.status_code == 201, r.text
    async with AsyncSessionLocal() as db:
        listed2, q_big = await _count_queries(lambda: ep.campaigns(aid, db, boss))
    assert len(listed2) == len(listed) + 8
    assert q_big <= q_small + 1, (q_small, q_big)
