"""R23-11: GET /api/v1/social/posts keeps a post just saved in its 500-row page, however many older posts exist (disposable DB, ECO_DB=1).

Before the fix the page was the 500 OLDEST posts (scheduled_at ascending + LIMIT 500), so after 500 posts a newly saved draft
or scheduled post never reached the calendar. Synthetic POVU data only.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.skipif(not RUN, reason="needs a disposable PostgreSQL database (ECO_DB=1)")


@pytest.mark.asyncio
async def test_new_post_is_in_the_page_after_500_older_posts():
    from app.api.v1.endpoints.social import posts
    from app.db.session import AsyncSessionLocal

    s = uuid.uuid4().hex[:8]
    base = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)
    async with AsyncSessionLocal() as db:
        ch = uuid.uuid4()
        await db.execute(text("INSERT INTO social_channels (id, network, external_id, name, time_zone, listen_enabled) "
                              "VALUES (:i, 'facebook', :e, :n, 'Africa/Nairobi', false)"), {"i": ch, "e": f"povu-{s}", "n": f"POVU page {s}"})
        made = base - timedelta(days=30)
        # 505 older posts; the new one is scheduled after the 500 earliest of them, so a page chosen by schedule time would miss it
        rows = [{"i": uuid.uuid4(), "c": ch, "k": f"povu-{s}-{n}", "t": f"POVU Safi post {n}", "at": base + timedelta(hours=n),
                 "made": made + timedelta(minutes=n)} for n in range(505)]
        new_id = uuid.uuid4()
        rows.append({"i": new_id, "c": ch, "k": f"povu-{s}-new", "t": "POVU Safi new post", "at": base + timedelta(hours=502, minutes=30),
                     "made": made + timedelta(days=10)})
        await db.execute(text("INSERT INTO social_posts (id, channel_id, idempotency_key, text, media, time_zone, status, version, "
                              "history, created_by, scheduled_at, created_at) VALUES (:i, :c, :k, :t, '[]', 'Africa/Nairobi', 'DRAFT', 1, "
                              "'[]', 'm52-test', :at, :made)"), rows)
        await db.commit()

        page = await posts(start=None, end=None, campaign_tag=None, db=db)
        ids = [p["id"] for p in page]
        assert len(page) == 500
        assert str(new_id) in ids                                   # the post saved last is on the page
        times = [p["scheduled_at"] for p in page]
        assert times == sorted(times)
