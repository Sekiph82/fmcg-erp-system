"""M54.S01.T001 POVU CONNECT push gateway on a disposable PostgreSQL: public routes (no ERP login), registration only with a Matrix
token the homeserver accepts, Synapse notify pushes only to registered subscriptions whose pusher data carries their token, the
pushed text is generic (no sender, message or room name), badge-only updates push nothing, gone subscriptions are rejected/removed."""
from __future__ import annotations

import json
import os

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException

from tests.test_m37_s03_t001_web_push_db import _browser, _decrypt

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
API = "/api/v1/public/matrix-push"


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_connect_push_gateway(monkeypatch):
    import uuid
    from app.api.v1.endpoints import connect_push_public as cp
    from app.main import app
    from app.services import web_push_service as wp

    s = uuid.uuid4().hex[:8]
    me = f"@p-{s}:connect.povu-demo.test"

    async def who(authorization):
        if authorization != "Bearer good":
            raise HTTPException(401, "Sign in to POVU CONNECT first.")
        return me
    key, p256dh, auth = _browser()
    pushed, answer = [], {"code": 201}

    def gateway(req: httpx.Request):   # local fixture standing in for the browser vendor's push service
        pushed.append(json.loads(_decrypt(req.content, key, auth)))
        return httpx.Response(answer["code"])
    monkeypatch.setattr(wp, "provider_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(gateway)))
    endpoint = f"https://push.povu-demo.test/connect-{s}"
    sub = {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}

    def note(token, event_id="$ev1", app_id=cp.APP_ID, type="m.room.message"):
        return {"notification": {"event_id": event_id, "room_id": "!duka:connect.povu-demo.test", "type": type,
                                 "sender": "@juma:connect.povu-demo.test", "sender_display_name": "Juma", "room_name": "Duka Bora · POVU",
                                 "content": {"body": "40 cartons POVU Safi"}, "counts": {"unread": 3},
                                 "devices": [{"app_id": app_id, "pushkey": endpoint, "data": {"povu_token": token}}]}}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get(f"{API}/public-key")).json()["public_key"]
        assert (await c.post(f"{API}/register", json=sub)).status_code == 401   # no Matrix token / CONNECT not configured
        monkeypatch.setattr(cp, "_matrix_user", who)
        assert (await c.post(f"{API}/register", json=sub, headers={"Authorization": "Bearer stolen"})).status_code == 401
        assert (await c.post(f"{API}/register", json={**sub, "endpoint": "http://insecure.example/x"},
                             headers={"Authorization": "Bearer good"})).status_code == 422
        r = await c.post(f"{API}/register", json=sub, headers={"Authorization": "Bearer good"})
        token = r.json()["token"]
        assert r.status_code == 200 and len(token) > 30

        # a caller without the pusher token (or another app id) cannot make the ERP push
        assert (await c.post("/_matrix/push/v1/notify", json=note("guess"))).json() == {"rejected": [endpoint]}
        assert (await c.post("/_matrix/push/v1/notify", json=note(token, app_id="im.vector.app"))).json() == {"rejected": [endpoint]}
        assert pushed == []
        # Synapse's call: one generic push, nothing private
        assert (await c.post("/_matrix/push/v1/notify", json=note(token))).json() == {"rejected": []}
        (p,) = pushed
        assert p["title"] == cp.TEXT["title"] and p["body"] == cp.TEXT["body"] and p["unread"] == 3
        assert p["url"] == "/?room=%21duka%3Aconnect.povu-demo.test"
        assert not any(x in json.dumps(p) for x in ("Juma", "Duka Bora", "cartons"))
        # a call (MatrixRTC call notification, pushed by the app's call rule): generic call text, opens the room with the incoming-call bar
        assert (await c.post("/_matrix/push/v1/notify", json=note(token, type="org.matrix.msc4075.rtc.notification"))).json() == {"rejected": []}
        p = pushed.pop()
        assert p["body"] == cp.CALL_TEXT["body"] and p["url"] == "/?room=%21duka%3Aconnect.povu-demo.test&ring=1"
        assert p["tag"].endswith(":call") and not any(x in json.dumps(p) for x in ("Juma", "Duka Bora"))
        # badge-only update: nothing shown
        assert (await c.post("/_matrix/push/v1/notify", json=note(token, event_id=None))).json() == {"rejected": []} and len(pushed) == 1
        assert (await c.post("/_matrix/push/v1/notify", json={"x": 1})).status_code == 400
        # browser dropped the subscription: rejected (Synapse removes the pusher) and forgotten here
        answer["code"] = 410
        assert (await c.post("/_matrix/push/v1/notify", json=note(token))).json() == {"rejected": [endpoint]}
        answer["code"] = 201
        assert (await c.post("/_matrix/push/v1/notify", json=note(token))).json() == {"rejected": [endpoint]} and len(pushed) == 2
        # register again, then unregister
        token = (await c.post(f"{API}/register", json=sub, headers={"Authorization": "Bearer good"})).json()["token"]
        assert (await c.post(f"{API}/unregister", json={"endpoint": endpoint}, headers={"Authorization": "Bearer good"})).status_code == 200
        assert (await c.post("/_matrix/push/v1/notify", json=note(token))).json() == {"rejected": [endpoint]}
