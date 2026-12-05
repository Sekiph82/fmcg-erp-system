"""M56.S04.T001 Instagram comment-to-DM automation on a disposable DB (ECO_DB=1), app as a NON-superuser role, Redis from REDIS_URL.

Synthetic POVU data only; every private reply goes through provider_client to the local social simulator (never Meta). Covers:
two-person approval (and an edit voids it), brand-claim check; a replayed / re-signed webhook gives exactly one DM; merge tags +
tracked link redirect with click stats; the commenter becomes one CRM lead; the 191st send in an hour is requeued 3 times
(5/15/45 min) and then SKIPPED_RATE_LIMIT, the slot is released on failure; token error 190 holds the job until the channel is
re-authorized; a comment older than 7 days and an opted-out author never send; daily cap; company kill switch; no cross-company
triggering; FORCE RLS on both tables. dm-worker.test.ts cases (MIT, Copyright (c) 2026 Anish Raj) are covered here end to end.
"""
import asyncio
import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
pytestmark = pytest.mark.rl_redis          # the hourly DM counter is the real Redis of REDIS_URL
ROLE, ROLE_PW = "m56dm_app", "m56dmapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

S = "/api/v1/social"
HOOK = "/api/v1/public/social/meta"
SECRET = "m56-dm-meta-secret"
SHOP = "https://shop.povu-demo.example.com/safi"
NOW = datetime.now(timezone.utc).replace(microsecond=0)   # comment time: the same body replays byte for byte


async def _setup():
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                             f"CREATE ROLE {ROLE} LOGIN PASSWORD '{ROLE_PW}' NOSUPERUSER NOBYPASSRLS; END IF; END $$"))
        for g in ("GRANT USAGE ON SCHEMA public TO {r}", "GRANT ALL ON ALL TABLES IN SCHEMA public TO {r}",
                  "GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {r}", "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {r}"):
            await c.execute(text(g.format(r=ROLE)))
        from app.db import tenancy as T
        await c.run_sync(lambda b: T.revoke_app_role_writes(b, ROLE))

    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.cms import CsBrandProfile
    from app.models.company import Company, UserCompanyAccess
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PD{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        role = Role(name=f"m56-dm-editor-{s}", description="synthetic", permissions=[await perm("marketing.view"), await perm("marketing.edit")])
        users = {}
        for key, comp in (("ed1", A), ("ed2", A), ("coast", B)):
            u = User(email=f"m56dm-{key}-{s}@example.com", username=f"m56dm{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        db.add(CsBrandProfile(key=f"povu-dm-{s}", name="POVU", voice="", banned_terms=["miracle"], terminology={}, claim_terms=[],
                              evidence=[], asset_ids=[]))
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coast"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, **{k: u.id for k, (u, _) in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
def sim(monkeypatch):
    if not RUN:
        pytest.skip("ECO_DB not set")
    from app.core import provider_http
    from app.core import rate_limit as rl
    from app.core.config import settings
    from tests.provider_sim.social_app import apply_sim_settings, create_social_app
    app = create_social_app()
    apply_sim_settings(monkeypatch, "http://social.test")
    for k, v in {"META_APP_SECRET": SECRET, "SOCIAL_DM_AUTOMATION_ENABLED": True, "PUBLIC_API_URL": "https://api.povu-demo.example.com"}.items():
        monkeypatch.setattr(settings, k, v)
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    rl.reset()
    yield app
    provider_http.set_test_transport(None)
    rl.reset()


@pytest.fixture(autouse=True)
async def _dispose_engine():
    if RUN:                                             # a reply left waiting by an earlier test must not be counted here
        await _sql("UPDATE social_dm_log SET status = 'FAILED', next_attempt_at = NULL WHERE status = 'PENDING'")
    yield
    if RUN:
        from app.core import rate_limit as rl
        from app.db.session import engine
        await engine.dispose()                          # each test has its own event loop
        rl.reset()


async def sim_calls(app) -> list:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://social.test") as c:
        return [x for x in (await c.get("/_control/calls")).json() if x["provider"] == "instagram-dm"]


async def sim_fault(app, **faults):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://social.test") as c:
        await c.post("/_control", json={"faults": faults})


def client(user_id=None):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56dm.test", headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)} if user_id else {})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


async def hook(ext, comments, extra=None):
    """A signed Instagram `comments` webhook. comments: [(comment_id, text, author_id, username, media, when)]."""
    body = {"object": "instagram", "entry": [{"id": ext, "time": 1764000000, **(extra or {}), "changes": [
        {"field": "comments", "value": {"id": cid, "text": t, "from": {"id": aid, "username": un}, "media": {"id": media},
                                        "timestamp": (when or NOW).isoformat()}}
        for cid, t, aid, un, media, when in comments]}]}
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    async with client() as c:
        r = await c.post(HOOK, content=raw, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    return r.json()


async def tick(company, now=None):
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import social_automation_service as sas
    with company_context(company):
        async with AsyncSessionLocal() as db:
            return await sas.process_due(db, now)


async def live_automation(w, ext=None, **over):
    """An Instagram channel of company A and a LIVE automation (ed1 creates, ed2 approves)."""
    ext = ext or f"1784{uuid.uuid4().int % 10**11:011d}"
    async with client(w["ed1"]) as c:
        r = await c.post(f"{S}/channels", json={"network": "instagram", "external_id": ext, "name": "POVU Kenya"})
        assert r.status_code == 201, r.text
        ch = r.json()
        body = {"channel_id": ch["id"], "name": "POVU Safi offer", "keywords": ["LINK", "bei", "fiyat"], "message": "Hi {username}! POVU Safi offer: {link}",
                "link_url": SHOP, "media_ids": ["M1"], **over}
        r = await c.post(f"{S}/automations", json=body)
        assert r.status_code == 201, r.text
        a = r.json()
        assert (await c.post(f"{S}/automations/{a['id']}/submit")).status_code == 200
    async with client(w["ed2"]) as c:
        r = await c.post(f"{S}/automations/{a['id']}/decide", json={"approve": True})
        assert r.json()["status"] == "LIVE", r.text
    return ext, ch, a


async def logs(w, aid):
    async with client(w["ed1"]) as c:
        return (await c.get(f"{S}/automations/{aid}/log")).json()


async def redis_set(key, val):
    from app.core import rate_limit as rl
    r = rl.get_redis()
    if val is None:
        await r.delete(key)
    else:
        await r.set(key, val, ex=3600)
    return await r.get(key)


@pytest.mark.asyncio
async def test_two_person_approval_edit_and_claim_check(world):
    w = world
    ext = f"1784{uuid.uuid4().int % 10**11:011d}"
    async with client(w["ed1"]) as c:
        ch = (await c.post(f"{S}/channels", json={"network": "instagram", "external_id": ext, "name": "POVU Kenya"})).json()
        a = (await c.post(f"{S}/automations", json={"channel_id": ch["id"], "name": "Price", "keywords": ["bei"], "message": "Hi {username}"})).json()
        assert a["status"] == "DRAFT"
        assert (await hook(ext, [("c-draft", "bei?", "501", "duka_a", "M1", None)]))["dm_queued"] == 0    # not live: nothing queued
        assert (await c.post(f"{S}/automations/{a['id']}/submit")).json()["status"] == "PENDING_APPROVAL"
        assert (await c.post(f"{S}/automations/{a['id']}/decide", json={"approve": True})).status_code == 403   # own request
        bad = (await c.post(f"{S}/automations", json={"channel_id": ch["id"], "name": "Claim", "keywords": ["bei"],
                                                      "message": "POVU Safi is a miracle cleaner"})).json()
        r = await c.post(f"{S}/automations/{bad['id']}/submit")
        assert r.status_code == 422 and "miracle" in r.text
        fb = (await c.post(f"{S}/channels", json={"network": "facebook", "external_id": f"fb{ext}", "name": "POVU FB"})).json()
        assert (await c.post(f"{S}/automations", json={"channel_id": fb["id"], "name": "x", "keywords": ["bei"], "message": "x"})).status_code == 422
        assert (await c.post(f"{S}/automations", json={"channel_id": ch["id"], "name": "x", "keywords": ["🔥"], "message": "x"})).status_code == 422
    async with client(w["ed2"]) as c:
        assert (await c.post(f"{S}/automations/{a['id']}/decide", json={"approve": True})).json()["status"] == "LIVE"
    async with client(w["ed1"]) as c:                                  # an edit voids the approval
        r = await c.put(f"{S}/automations/{a['id']}", json={"channel_id": ch["id"], "name": "Price", "keywords": ["bei", "price"],
                                                             "message": "Hi {username}"})
        assert r.json()["status"] == "DRAFT" and r.json()["approved_by"] is None
        assert (await c.post(f"{S}/automations/{a['id']}/pause")).status_code == 409
    audit = await _sql("SELECT event_type FROM audit_logs WHERE target_id = :t ORDER BY created_at", t=a["id"])
    assert [x[0] for x in audit][:4] == ["SOCIAL_DM_AUTOMATION_CREATED", "SOCIAL_DM_AUTOMATION_SUBMITTED",
                                         "SOCIAL_DM_AUTOMATION_APPROVED", "SOCIAL_DM_AUTOMATION_EDITED"]


@pytest.mark.asyncio
async def test_replayed_webhook_one_dm_lead_and_tracked_click(world, sim):
    w = world
    ext, ch, a = await live_automation(w)
    c1 = ("c-link-1", "I want the LINK!!! 🔥", "9001", "povu_fan", "M1", None)
    assert (await hook(ext, [c1]))["dm_queued"] == 1
    assert (await hook(ext, [c1]))["result"] == "replay"                        # same signed body
    assert (await hook(ext, [c1], extra={"time": 1}))["dm_queued"] == 0         # re-signed duplicate: same comment
    assert (await hook(ext, [("c-own", "LINK", ext, "povu_kenya", "M1", None),  # our own reply
                             ("c-other", "LINK", "9002", "x", "M9", None),       # another post
                             ("c-none", "nice", "9003", "y", "M1", None)]))["dm_queued"] == 0
    assert (await tick(w["A"]))["sent"] == 1
    assert await tick(w["A"]) == {}
    dm = await sim_calls(sim)
    assert len(dm) == 1 and dm[0]["node"] == ext and dm[0]["json"]["recipient"] == {"comment_id": "c-link-1"}
    (row,) = await logs(w, a["id"])
    assert row["status"] == "SENT" and row["matched_keyword"] == "LINK" and row["lead_id"]
    assert dm[0]["json"]["message"]["text"] == (f"Hi povu_fan! POVU Safi offer: https://api.povu-demo.example.com/api/v1/public/social/r/"
                                                f"{(await _sql('SELECT link_slug FROM social_automations WHERE id = :i', i=a['id']))[0][0]}?d={row['id']}")
    lead = await _sql("SELECT company_name, source_detail, company_id FROM crm_records WHERE id = :i", i=row["lead_id"])
    assert lead[0][0] == "@povu_fan (Instagram)" and lead[0][1].startswith("IG comment: POVU Safi offer | keyword=LINK") and lead[0][2] == w["A"]
    # the same person comments again on the post: one more DM, still the same lead
    assert (await hook(ext, [("c-link-2", "bei gani?", "9001", "povu_fan", "M1", None)]))["dm_queued"] == 1
    await tick(w["A"])
    assert len({x["lead_id"] for x in await logs(w, a["id"])}) == 1
    url = dm[0]["json"]["message"]["text"].split("offer: ")[1].replace("https://api.povu-demo.example.com", "")
    async with client() as c:
        r = await c.get(url)
        assert r.status_code == 302 and r.headers["location"] == SHOP
        assert (await c.get("/api/v1/public/social/r/nosuchslug")).status_code == 404
    async with client(w["ed1"]) as c:
        st = next(x for x in (await c.get(f"{S}/automations")).json()["automations"] if x["id"] == a["id"])["stats"]
    assert (st["sent"], st["clicks"], st["ctr"]) == (2, 1, 50.0) and st["top_keywords"][0]["count"] == 1
    assert [x["clicks"] for x in await logs(w, a["id"]) if x["comment_id"] == "c-link-1"] == [1]


@pytest.mark.asyncio
async def test_hourly_cap_requeues_three_times_then_skips(world, sim):
    w = world
    ext, ch, a = await live_automation(w)
    key = f"social_dm:hour:{ext}"
    assert await redis_set(key, "190") == "190"                               # 190 already sent this hour: the 191st waits
    await hook(ext, [("c-rate", "LINK", "9101", "rate_user", "M1", None)])
    t0 = datetime.now(timezone.utc)
    assert (await tick(w["A"], t0))["requeued"] == 1
    assert await tick(w["A"], t0 + timedelta(minutes=4)) == {}                # backoff 5 min
    assert (await tick(w["A"], t0 + timedelta(minutes=5)))["requeued"] == 1   # then 15
    assert (await tick(w["A"], t0 + timedelta(minutes=20)))["requeued"] == 1  # then 45
    assert (await tick(w["A"], t0 + timedelta(minutes=65)))["skipped"] == 1
    (row,) = await logs(w, a["id"])
    assert (row["status"], row["requeues"]) == ("SKIPPED_RATE_LIMIT", 3)
    assert await sim_calls(sim) == []
    # a failed send releases its slot
    await redis_set(key, "5")
    await sim_fault(sim, dm=["perm"])
    await hook(ext, [("c-perm", "LINK", "9102", "perm_user", "M1", None)])
    assert (await tick(w["A"]))["failed"] == 1
    from app.core import rate_limit as rl
    assert await rl.get_redis().get(key) == "5"                              # reserved for the send, given back on failure
    await redis_set(key, None)
    row = next(x for x in await logs(w, a["id"]) if x["comment_id"] == "c-perm")
    assert row["status"] == "FAILED" and "permission" in row["error"]


@pytest.mark.asyncio
async def test_slot_release_keeps_counter(world, sim):
    w = world
    ext, ch, a = await live_automation(w)
    key = f"social_dm:hour:{ext}"
    await redis_set(key, "7")
    await sim_fault(sim, dm=["rate"])                                         # Meta code 4: requeued, slot given back
    await hook(ext, [("c-r4", "LINK", "9201", "u1", "M1", None)])
    assert (await tick(w["A"]))["requeued"] == 1
    from app.core import rate_limit as rl
    assert await rl.get_redis().get(key) == "7"
    await redis_set(key, None)


@pytest.mark.asyncio
async def test_token_190_holds_the_job_until_reauthorized(world, sim):
    w = world
    ext, ch, a = await live_automation(w)
    await sim_fault(sim, dm=["auth"])
    await hook(ext, [("c-tok", "fiyat?", "9301", "tok_user", "M1", None)])
    t0 = datetime.now(timezone.utc)
    assert (await tick(w["A"], t0))["held"] == 1
    (row,) = await logs(w, a["id"])
    assert row["status"] == "PENDING" and "re-authorize" in row["error"]
    async with client(w["ed1"]) as c:
        assert next(x for x in (await c.get(f"{S}/channels")).json() if x["id"] == ch["id"])["dm_reauth_required"] is True
    assert (await tick(w["A"], t0 + timedelta(minutes=10)))["held"] == 1      # still flagged: no call, job kept
    assert await sim_calls(sim) == []
    async with client(w["ed1"]) as c:
        assert (await c.post(f"{S}/channels/{ch['id']}/dm-reauthorized")).status_code == 200
    assert (await tick(w["A"], t0 + timedelta(minutes=20)))["sent"] == 1
    assert len(await sim_calls(sim)) == 1
    await redis_set(f"social_dm:hour:{ext}", None)


@pytest.mark.asyncio
async def test_old_opted_out_daily_cap_kill_switch(world, sim):
    w = world
    ext, ch, a = await live_automation(w, daily_cap=1)
    old = datetime.now(timezone.utc) - timedelta(days=8)
    async with client(w["ed1"]) as c:
        assert (await c.post(f"{S}/inbox/optout", json={"network": "instagram", "author": "quiet_duka"})).status_code == 200
    await hook(ext, [("c-old", "LINK", "9401", "old_user", "M1", old), ("c-opt", "LINK", "9402", "quiet_duka", "M1", None)])
    st = {x["comment_id"]: x["status"] for x in await logs(w, a["id"])}
    assert st == {"c-old": "SKIPPED_TOO_OLD", "c-opt": "SKIPPED_OPTED_OUT"}
    await hook(ext, [("c-cap1", "LINK", "9403", "u3", "M1", None), ("c-cap2", "LINK", "9404", "u4", "M1", None)])
    await tick(w["A"])
    st = {x["comment_id"]: x["status"] for x in await logs(w, a["id"])}
    assert sorted([st["c-cap1"], st["c-cap2"]]) == ["SENT", "SKIPPED_DAILY_CAP"]
    assert len(await sim_calls(sim)) == 1
    # global switch off: a pending reply waits, nothing is called
    from app.core.config import settings
    _, _, a2 = await live_automation(w, ext=f"1785{uuid.uuid4().int % 10**11:011d}")
    ext2 = (await _sql("SELECT c.external_id FROM social_channels c JOIN social_automations a ON a.channel_id = c.id WHERE a.id = :i", i=a2["id"]))[0][0]
    settings.SOCIAL_DM_AUTOMATION_ENABLED = False
    try:
        await hook(ext2, [("c-off", "LINK", "9405", "u5", "M1", None)])
        assert (await tick(w["A"]))["held"] == 1
    finally:
        settings.SOCIAL_DM_AUTOMATION_ENABLED = True
    # company kill switch: the waiting reply is skipped, new comments are not queued
    async with client(w["ed1"]) as c:
        assert (await c.post(f"{S}/automations/kill-switch")).json()["paused"] >= 2
    assert (await tick(w["A"], datetime.now(timezone.utc) + timedelta(minutes=6)))["skipped"] == 1
    assert {x["comment_id"]: x["status"] for x in await logs(w, a2["id"])}["c-off"] == "SKIPPED_PAUSED"
    assert (await hook(ext2, [("c-after", "LINK", "9406", "u6", "M1", None)]))["dm_queued"] == 0
    assert len(await sim_calls(sim)) == 1
    async with client(w["ed1"]) as c:
        assert (await c.post(f"{S}/automations/{a2['id']}/resume")).json()["status"] == "LIVE"
    for e in (ext, ext2):
        await redis_set(f"social_dm:hour:{e}", None)


@pytest.mark.asyncio
async def test_company_isolation(world, sim):
    w = world
    ext, ch, a = await live_automation(w)
    async with client(w["coast"]) as c:                    # company B editor
        assert [x for x in (await c.get(f"{S}/automations")).json()["automations"] if x["id"] == a["id"]] == []
        assert (await c.get(f"{S}/automations/{a['id']}/log")).status_code == 404
        assert (await c.post(f"{S}/automations/{a['id']}/pause")).status_code == 404
        assert (await c.post(f"{S}/automations", json={"channel_id": ch["id"], "name": "x", "keywords": ["bei"], "message": "x"})).status_code == 422
        assert (await c.post(f"{S}/automations/kill-switch")).json()["paused"] == 0      # cannot stop company A
    await hook(ext, [("c-iso", "LINK", "9501", "iso_user", "M1", None)])
    assert await tick(w["B"]) == {}                         # company B's worker never sees A's queue
    assert (await tick(w["A"]))["sent"] == 1
    for t in ("social_automations", "social_dm_log"):
        forced = await _sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = :t", t=t)
        assert forced[0][0], f"{t} has forced row level security"
        assert (await _sql(f"SELECT count(*) FROM {t} WHERE company_id IS NULL"))[0][0] == 0
    assert (await _sql("SELECT count(*) FROM social_dm_log WHERE company_id = :b", b=w["B"]))[0][0] == 0
    await redis_set(f"social_dm:hour:{ext}", None)
