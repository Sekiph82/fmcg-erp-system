"""Field app per-screen timings (P-5, Kenya pilot), through the real app on a disposable PostgreSQL (M52_DB=1):

* the phone posts a batch; a timing dated in the future or older than the 60-day keep period is skipped, a bad network
  name, a bad screen name or more than 50 in one batch is refused;
* only a supervisor (field.supervise) reads the summary: count, phones, median and 90th-percentile time, average KB and
  how many were over the guide for their network (4G 3 s, 3G 8 s, 2G 20 s); screens shown from the phone's saved copy
  are counted apart;
* the daily step drops timings older than 60 days;
* field API answers carry Timing-Allow-Origin for our own front-end origin only (the phone can then read byte sizes).
Synthetic POVU data only.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")
F = "/api/v1/field"


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _as(user, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name, is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms,
                                                                                    access_scopes=[])])


async def test_screen_timings_post_summary_retention_and_tao():
    from sqlalchemy import func, select
    from app.core.config import settings
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.field_ops import FieldScreenTiming
    from app.models.user import User
    from app.services import hub_tick

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        rep = User(email=f"rep-{s}@example.com", username=f"m52trep{s}", full_name="Amina Wanjiku", hashed_password="x")
        rep2 = User(email=f"rep2-{s}@example.com", username=f"m52trepb{s}", full_name="Brian Otieno", hashed_password="x")
        sup = User(email=f"sup-{s}@example.com", username=f"m52tsup{s}", full_name="Grace Achieng", hashed_password="x")
        db.add_all([rep, rep2, sup])
        await db.commit()
        U = SimpleNamespace(rep=_as(rep), rep2=_as(rep2), sup=_as(sup, "field.supervise"))

    now = datetime.now(timezone.utc)
    at = lambda **kw: (now - timedelta(**kw)).isoformat()   # noqa: E731
    who = {"u": U.rep}
    app.dependency_overrides[get_current_user] = lambda: who["u"]
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            batch = [
                {"screen": "route", "ms": 2000, "kb": 21.4, "requests": 3, "net": "4g", "downlink": 9.5, "rtt": 150, "at": at(minutes=5)},
                {"screen": "route", "ms": 4000, "kb": 19.6, "requests": 3, "net": "4g", "at": at(minutes=4)},     # over the 4G guide
                {"screen": "order", "ms": 25000, "kb": 40.0, "requests": 2, "net": "2g", "at": at(minutes=3)},    # over the 2G guide
                {"screen": "send_order", "ms": 900, "kb": 1.2, "requests": 1, "at": at(minutes=2)},               # no network type (iPhone)
                {"screen": "route", "ms": 50, "kb": 0, "requests": 0, "net": "4g", "saved_copy": True, "at": at(minutes=1)},
                {"screen": "route", "ms": 1000, "kb": 1, "requests": 1, "net": "4g", "at": (now + timedelta(hours=1)).isoformat()},  # future
                {"screen": "route", "ms": 1000, "kb": 1, "requests": 1, "net": "4g", "at": at(days=70)},          # past the keep period
            ]
            r = await c.post(f"{F}/timings", json={"items": batch})
            assert r.status_code == 201, r.text
            assert r.json() == {"saved": 5, "skipped": 2}
            who["u"] = U.rep2
            r = await c.post(f"{F}/timings", json={"items": [{"screen": "route", "ms": 3000, "kb": 20, "requests": 3, "net": "4g", "at": at(minutes=1)}]})
            assert r.status_code == 201 and r.json()["saved"] == 1

            one = {"screen": "route", "ms": 1, "kb": 1, "requests": 1, "at": at(minutes=1)}
            for bad in ({"items": [{**one, "net": "5g"}]}, {"items": [{**one, "screen": "Route Screen"}]}, {"items": [one] * 51},
                        {"items": []}, {"items": [{**one, "ms": -1}]}):
                assert (await c.post(f"{F}/timings", json=bad)).status_code == 422

            assert (await c.get(f"{F}/timings")).status_code == 403          # a rep does not read the team summary
            who["u"] = U.sup
            r = await c.get(f"{F}/timings?days=7")
            assert r.status_code == 200, r.text
            body = r.json()
            rows = {(x["screen"], x["net"]): x for x in body["rows"]}
            route = rows[("route", "4g")]
            assert (route["count"], route["phones"], route["p50_ms"], route["p90_ms"]) == (3, 2, 3000, 3800)
            assert (route["guide_ms"], route["over_guide"], route["avg_kb"], route["avg_requests"]) == (3000, 1, 20.3, 3.0)
            order = rows[("order", "2g")]
            assert (order["count"], order["over_guide"], order["guide_ms"]) == (1, 1, 20000)
            send = rows[("send_order", "unknown")]
            assert (send["count"], send["guide_ms"], send["over_guide"]) == (1, None, 0)
            assert body["from_saved_copy"] == 1
            assert len(body["rows"]) == 3

            # Timing-Allow-Origin: our own front-end origin on field answers only
            ours = settings.BACKEND_CORS_ORIGINS[0]
            assert (await c.get(f"{F}/timings", headers={"Origin": ours})).headers.get("timing-allow-origin") == ours
            assert "timing-allow-origin" not in (await c.get(f"{F}/timings", headers={"Origin": "https://evil.example"})).headers
            assert "timing-allow-origin" not in (await c.get("/health", headers={"Origin": ours})).headers
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # daily step: older than 60 days goes, the rest stays
    async with AsyncSessionLocal() as db:
        old = FieldScreenTiming(user_id=U.rep.id, screen="route", ms=1, kb=1, requests=1, net="4g", measured_at=now - timedelta(days=61))
        db.add(old)
        await db.commit()
        old_id = old.id
        await hub_tick._step_field_timing_retention(db)
        await db.commit()
        assert await db.get(FieldScreenTiming, old_id) is None
        assert (await db.execute(select(func.count()).select_from(FieldScreenTiming))).scalar_one() == 6
    assert "field_timing_retention" in hub_tick.DAILY
