"""M54.S01.T001 web push delivery on a disposable PostgreSQL: generic lock-screen text unless preview is on, one push per device and
message (idempotent), status only on evidence (push service accepted, device receipt shown/clicked), quiet hours hold non-critical
pushes, failed pushes are retried by the reconciler, and the receipt route needs no sign-in but moves status only forward."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from tests.test_m37_s03_t001_web_push_db import _browser, _decrypt

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_push_privacy_idempotency_status_quiet_hours_and_retry():
    from app.api.v1.endpoints import mobile
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.mobile import WebPushDelivery, WebPushSetting, WebPushSubscription
    from app.models.user import User
    from app.services import web_push_service as wp

    s = uuid.uuid4().hex[:8]
    keys = {name: _browser() for name in ("ok", "flaky", "gone")}
    seen, flaky_ok = [], {"v": False}

    def handler(req: httpx.Request):
        name = str(req.url).rsplit("/", 1)[1].split("-")[0]
        if name == "gone":
            return httpx.Response(410)
        if name == "flaky" and not flaky_ok["v"]:
            return httpx.Response(503)
        key, _, auth = keys[name]
        seen.append((name, json.loads(_decrypt(req.content, key, auth)), req.headers.get("urgency")))
        return httpx.Response(201)

    async with AsyncSessionLocal() as db, httpx.AsyncClient(transport=httpx.MockTransport(handler)) as push:
        u = User(email=f"push-{s}@povu.example", username=f"push{s}", full_name="Neema Depot", hashed_password="x")
        db.add(u)
        await db.commit()
        uid = u.id
        db.add_all([WebPushSubscription(user_id=uid, endpoint=f"https://push.example/{n}-{s}", p256dh=p, auth=a, user_agent=f"POVU test {n}")
                    for n, (_, p, a) in keys.items()])
        await db.commit()

        # 1. preview is off by default: the lock screen gets a generic text, never the business content
        tag = str(uuid.uuid4())
        msg = {"title": "Invoice SYNTH-INV-0042 overdue", "body": "Duka Bora owes KES 18,400 for POVU Safi dish liquid", "url": "/dashboard/notification-center", "tag": tag}
        out = await wp.send_to_users(db, [str(uid)], msg, client=push)
        assert out == {"sent": 1, "failed": 1, "removed": 1, "held": 0}
        (name, payload, _), = seen
        assert name == "ok" and payload["title"] == wp.GENERIC["title"] and payload["body"] == wp.GENERIC["body"]
        assert payload["generic"] is True   # the service worker shows this text in the phone's language
        assert "SYNTH" not in json.dumps(payload) and "Duka" not in json.dumps(payload) and payload["tag"] == tag
        rows = {d.status: d for d in (await db.execute(select(WebPushDelivery).where(WebPushDelivery.tag == tag))).scalars()}
        assert set(rows) == {"accepted", "failed", "gone"} and payload["receipt"].endswith(f"/api/v1/public/push/receipt/{rows['accepted'].id}")
        assert (await db.execute(select(WebPushSubscription).where(WebPushSubscription.endpoint == f"https://push.example/gone-{s}"))).first() is None

        # 2. the same message is never pushed twice to the same device
        assert await wp.send_to_users(db, [str(uid)], msg, client=push) == {"sent": 0, "failed": 0, "removed": 0, "held": 0}
        assert len(seen) == 1

        # 3. device receipts need no sign-in, move forward only, and answer the same for an unknown id
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            rid = rows["accepted"].id
            for event in ("shown", "clicked", "shown"):
                assert (await api.post(f"/api/v1/public/push/receipt/{rid}", json={"event": event})).status_code == 204
            assert (await api.post(f"/api/v1/public/push/receipt/{uuid.uuid4()}", json={"event": "shown"})).status_code == 204
            assert (await api.post(f"/api/v1/public/push/receipt/{rid}", json={"event": "delivered"})).status_code == 422
            assert (await api.get(f"/api/v1/mobile/push/deliveries/{tag}")).status_code in (401, 403)
        await db.refresh(rows["accepted"])
        assert rows["accepted"].status == "clicked"

        # 4. the reconciler retries the failed push once the push service is back
        flaky_ok["v"] = True
        assert (await wp.retry_pending(db, client=push))["sent"] == 1
        await db.refresh(rows["failed"])
        assert rows["failed"].status == "accepted" and rows["failed"].attempts == 2

        # 5. owner's status view: per device, gateway acceptance is not reported as a device receipt
        view = await mobile.web_push_deliveries(tag, db, SimpleNamespace(id=uid))
        assert sorted(d["status"] for d in view["devices"]) == ["accepted", "clicked", "gone"]

        # 6. preview on + quiet hours now: normal pushes are held, critical ones go out at once with the text
        hour = datetime.now(timezone.utc).hour
        await mobile.web_push_settings_update(mobile.PushSettingsIn(show_preview=True, quiet_start=hour, quiet_end=(hour + 1) % 24, time_zone="UTC"),
                                              db, SimpleNamespace(id=uid))
        seen.clear()
        held = await wp.send_to_users(db, [str(uid)], {**msg, "tag": str(uuid.uuid4())}, client=push)
        assert held["held"] == 2 and held["sent"] == 0 and seen == []
        crit = await wp.send_to_users(db, [str(uid)], {**msg, "tag": str(uuid.uuid4()), "critical": True}, client=push)
        assert crit["sent"] == 2 and all(p["title"] == msg["title"] and u_ == "high" for _, p, u_ in seen)
        seen.clear()
        assert (await wp.retry_pending(db, client=push))["held"] == 2 and seen == []   # still quiet
        await mobile.web_push_settings_update(mobile.PushSettingsIn(show_preview=True, time_zone="UTC"), db, SimpleNamespace(id=uid))
        assert (await wp.retry_pending(db, client=push))["sent"] == 2 and len(seen) == 2

        # 7. settings validation
        for bad in (mobile.PushSettingsIn(quiet_start=22, time_zone="UTC"), mobile.PushSettingsIn(time_zone="Mars/Olympus")):
            with pytest.raises(HTTPException) as e:
                await mobile.web_push_settings_update(bad, db, SimpleNamespace(id=uid))
            assert e.value.status_code == 422
        assert (await db.get(WebPushSetting, uid)).show_preview is True


def test_quiet_window_crosses_midnight():
    from app.services.web_push_service import in_quiet_hours
    night = SimpleNamespace(quiet_start=21, quiet_end=7, time_zone="Africa/Nairobi")   # UTC+3
    at = lambda h: datetime(2026, 12, 4, h, 30, tzinfo=timezone.utc)   # noqa: E731
    assert in_quiet_hours(night, at(18)) and in_quiet_hours(night, at(3)) and not in_quiet_hours(night, at(4)) and not in_quiet_hours(night, at(17))
    assert not in_quiet_hours(None, at(3)) and not in_quiet_hours(SimpleNamespace(quiet_start=None, quiet_end=None, time_zone="UTC"), at(3))
