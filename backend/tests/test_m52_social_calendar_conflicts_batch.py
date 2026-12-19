"""Social calendar list: conflict warnings for the whole page come from one query (DB part needs M44_DB=1).

The M52 closure gate follow-up 9b showed GET /social/posts running one conflict query per post: with ~800 posts in the walk
DB the 500-row page held DB connections long enough to exhaust the pool (QueuePool limit, 500s and timeouts on unrelated
endpoints). conflicts_many() must give exactly what conflicts() gives per post, and the query count of the list must not
grow with the number of posts.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import social_service as ss

DB = pytest.mark.skipif(os.environ.get("M44_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M44_DB") == "1":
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
async def test_calendar_conflicts_match_single_post_answer_and_query_count_is_flat():
    from app.api.v1.endpoints import social as ep
    from app.db.session import AsyncSessionLocal
    from sqlalchemy import select
    from app.models.crm import SocialPost
    me = SimpleNamespace(username="m52-marketer", is_superuser=True, id=None)
    tag = uuid.uuid4().hex[:8]
    t0 = datetime(2027, 1, 5, 9, 0, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as db:
        fb = await ep.add_channel(ep.ChannelIn(network="facebook", external_id=f"pg{tag}", name="POVU Page"), db, me)
        li = await ep.add_channel(ep.ChannelIn(network="linkedin", external_id=f"li{tag}", name="POVU LinkedIn"), db, me)

        async def mk(ch, minutes, n, text="POVU AllClean dish soap"):
            at = None if minutes is None else t0 + timedelta(minutes=minutes)
            return await ep.create_post(ep.PostIn(channel_id=ch["id"], idempotency_key=f"k-{tag}-{n}", text=text,
                                                  link="https://povu-demo.test", scheduled_at=at, campaign_tag=f"c{tag}"), db, me)
        a = await mk(fb, 0, 1)
        await mk(fb, 10, 2)                     # within the window of a
        await mk(fb, 10, 3)                     # same slot twice: one line "2 other posts"
        await mk(fb, 240, 4)                    # far away: no conflict
        await mk(li, 0, 5)                      # other channel, same time: no conflict
        await mk(fb, None, 6)                   # unscheduled draft: no conflict
        c = await mk(fb, 5, 7)
        cp = await db.get(SocialPost, uuid.UUID(c["id"]))
        cp.status = "CANCELLED"                 # a cancelled post never conflicts
        await db.commit()

        rows = list((await db.execute(select(SocialPost).where(SocialPost.campaign_tag == f"c{tag}"))).scalars())
        many = await ss.conflicts_many(db, rows)
        for p in rows:
            assert sorted(many[p.id]) == sorted(await ss.conflicts(db, p)), p.text
        assert any("2 other posts" in line for line in many[uuid.UUID(a["id"])])

        listed, q_small = await _count_queries(lambda: ep.posts(campaign_tag=f"c{tag}", db=db))
        assert {r["id"]: sorted(r["conflicts"]) for r in listed} == {str(p.id): sorted(many[p.id]) for p in rows}

        for i in range(24):                     # many more posts on the same channels: the list must not add a query per post
            await mk(fb if i % 2 else li, 300 + 7 * i, 100 + i)
        listed2, q_big = await _count_queries(lambda: ep.posts(campaign_tag=f"c{tag}", db=db))
        assert len(listed2) == len(listed) + 24
        assert q_big <= q_small + 1, (q_small, q_big)
