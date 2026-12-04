"""M54.S01.T003 POVU AI in ERP business rooms: staff '!povu summary|tasks|translate' answered once with verbatim decisions/action
items from the room's recent messages, partners ignored, translation refused without an AI provider, the worker routes only ERP rooms
(connect_rooms) to it. No-DB parts run always; the worker routing part needs ECO_DB=1 (disposable PostgreSQL)."""
from __future__ import annotations

import os
import time
import uuid

import pytest

ME = "@povu-erp-connector:connect.povu-demo.test"
AMINA, JUMA, PARTNER = "@amina:connect.povu-demo.test", "@juma:connect.povu-demo.test", "@p-1:connect.povu-demo.test"


def _msg(sender, eid, body, ts, **extra):
    return {"type": "m.room.message", "sender": sender, "event_id": eid, "origin_server_ts": ts,
            "content": {"msgtype": "m.text", "body": body, **extra}}


@pytest.fixture
def room(monkeypatch):
    from app.core.config import settings
    from app.services import connect_room_ai as rai
    now = int(time.time() * 1000)
    history = [_msg(AMINA, "$1", "We agreed to restock POVU Safi 500 ml at Duka Mama.", now - 3600_000),
               _msg(JUMA, "$2", "I will visit Kawangware outlets tomorrow.", now - 1800_000),
               _msg(AMINA, "$3", "Nice weather today", now - 600_000),
               _msg(JUMA, "$old", "Please send the price list.", now - 30 * 3600_000),
               _msg(ME, "$bot", "Summary, earlier", now - 60_000)]
    sent = {}

    async def client(method, path, body=None):
        if "/messages?" in path:
            return {"chunk": list(reversed(history))}
        if path.endswith("/joined_members"):
            return {"joined": {AMINA: {"display_name": "Amina Achieng"}, JUMA: {"display_name": "Juma Otieno"}, ME: {}}}
        if "/send/" in path:
            sent[path.rsplit("/", 1)[1]] = body["body"]
            return {"event_id": "$x"}
        raise AssertionError(path)
    monkeypatch.setattr(rai.cd, "_client", client)
    monkeypatch.setattr(settings, "SERVICE_AGENT_LLM_ENABLED", False)
    return rai, now, sent


@pytest.mark.asyncio
async def test_room_commands(room):
    rai, now, sent = room
    cmds = [_msg(AMINA, "$c1", "!povu summary", now), _msg(JUMA, "$c2", "!povu tasks 48h", now),
            _msg(PARTNER, "$c3", "!povu summary", now), _msg(AMINA, "$c4", "!povu translate sw", now),
            _msg(AMINA, "$c5", "!povu translate xx", now), _msg(AMINA, "$c6", "hello", now)]
    assert await rai.handle("!r:x", cmds, ME) == 4                       # partner and plain chat ignored
    s = sent["povu-room-%24c1"]
    assert s.startswith("Summary, last 24 h: 3 message(s) from 2 people (Amina Achieng 2, Juma Otieno 1).")
    assert "Decisions:\n- Amina Achieng: We agreed to restock POVU Safi 500 ml at Duka Mama." in s
    assert "Action items:\n- Juma Otieno: I will visit Kawangware outlets tomorrow. (in 1 day(s))" in s
    assert "Please send" not in s and "earlier" not in s                  # outside the window; bot notices left out
    t = sent["povu-room-%24c2"]
    assert t.startswith("Action items, last 48 h:") and "Juma Otieno: Please send the price list." in t and "Decisions" not in t
    assert sent["povu-room-%24c4"] == "Translation needs the AI provider, which is not enabled on this server."
    assert sent["povu-room-%24c5"] == rai.HELP
    assert "povu-room-%24c3" not in sent


@pytest.mark.asyncio
async def test_translate_uses_provider_only_when_enabled(room, monkeypatch):
    rai, now, sent = room
    from types import SimpleNamespace
    from app.core.config import settings
    from app.services import ai_provider
    seen = []

    class P:
        async def generate_text(self, text, system=None):
            seen.append(text)
            return SimpleNamespace(provider="local", text="Tutatembelea maduka kesho.")
    monkeypatch.setattr(settings, "SERVICE_AGENT_LLM_ENABLED", True)
    monkeypatch.setattr(ai_provider, "get_ai_provider", lambda: P())
    reply = _msg(AMINA, "$c7", "!povu translate sw", now, **{"m.relates_to": {"m.in_reply_to": {"event_id": "$2"}}})
    assert await rai.handle("!r:x", [reply], ME) == 1
    assert seen == ["I will visit Kawangware outlets tomorrow."]          # the message replied to
    assert sent["povu-room-%24c7"] == "(Swahili, machine translation) Tutatembelea maduka kesho."
    monkeypatch.setattr(ai_provider, "get_ai_provider", lambda: SimpleNamespace(
        generate_text=lambda *a, **k: __import__("asyncio").sleep(0, SimpleNamespace(provider="mock", text="x"))))
    assert await rai.handle("!r:x", [_msg(AMINA, "$c8", "!povu translate en", now)], ME) == 1
    assert sent["povu-room-%24c8"] == "Translation is not available right now."   # mock provider: no made-up translation


@pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
@pytest.mark.asyncio
async def test_worker_routes_only_business_rooms(room, monkeypatch):
    rai, now, sent = room
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal, engine
    from app.models.company import Company
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.notifications import ConnectSyncState
    from app.services import connect_assistant as ca
    rid, other = f"!biz-{uuid.uuid4().hex}:x", f"!private-{uuid.uuid4().hex}:x"
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(ConnectSyncState.__table__.delete())
            company = (await db.execute(select(Company.id).limit(1))).scalar_one()
            db.add(ConnectRoom(company_id=company, scope_type="sales_team", scope_id=f"T-{uuid.uuid4().hex[:6]}", room_id=rid))
            db.add(ConnectSyncState(name=ca.NAME, next_batch="b1"))
            await db.commit()
        inner = rai.cd._client

        async def client(method, path, body=None):
            return {"user_id": ME} if path == "/account/whoami" else await inner(method, path, body)
        monkeypatch.setattr(rai.cd, "_client", client)

        async def sync(since, timeout_ms):
            ev = lambda eid: {"timeline": {"events": [_msg(AMINA, eid, "!povu tasks", now)]}}  # noqa: E731
            return {"next_batch": "b2", "rooms": {"join": {rid: ev("$w1"), other: ev("$w2")}}}
        monkeypatch.setattr(ca, "_sync", sync)
        assert await ca.sync_once() == 1
        assert list(sent) == ["povu-room-%24w1"]                          # a room the ERP did not make gets nothing
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(ConnectRoom.__table__.delete().where(ConnectRoom.room_id == rid))
            await db.execute(ConnectSyncState.__table__.delete())
            await db.commit()
        await engine.dispose()
