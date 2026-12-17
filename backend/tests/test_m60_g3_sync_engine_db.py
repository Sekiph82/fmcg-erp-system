"""M60 group G3 sync engine reliability (needs M60_DB=1, disposable PostgreSQL). Synthetic POVU data only.

INT-148 (INT-004/012): inbound full snapshot keeps rows that fail validation as 'seen' and skips deactivation for that run.
"""
import os
import uuid

import httpx
import pytest
from fastapi import HTTPException

from app.services import data_sync_service as dss

DB = pytest.mark.skipif(os.environ.get("M60_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
MAP = [{"target": "code", "source": "Code", "transforms": ["trim", "upper"]},
       {"target": "name", "source": "Name", "transforms": ["trim"]},
       {"target": "credit_limit", "source": "Limit", "transforms": ["number"]}]


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M60_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def test_final_status_mapping():
    assert dss.final_status({"create": 3, "error": 0}) == "SUCCESS"
    assert dss.final_status({"create": 2, "error": 1}) == "PARTIAL_SUCCESS"
    assert dss.final_status({"unchanged": 2, "error": 1}) == "PARTIAL_SUCCESS"
    assert dss.final_status({"error": 4}) == "FAILED"
    assert set(dss.ROLLBACKABLE) <= set(dss.RUN_STATUSES) and "DONE" not in dss.RUN_STATUSES


def test_key_parsed_from_failing_row():
    from types import SimpleNamespace as NS
    sync = NS(mapping=MAP)
    spec = dss.TARGETS["customers"]
    assert dss._parse_key(sync, {"Code": " ab-1 ", "Limit": "x"}, spec) == "AB-1"
    assert dss._parse_key(sync, {"Limit": "1"}, spec) is None


@DB
@pytest.mark.asyncio
async def test_int148_validation_error_keeps_key_seen_and_skips_deactivation():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    hdr = "Code,Name,Limit\n"
    async with AsyncSessionLocal() as db:
        sync = SyncDefinition(name=f"G3 snapshot {s}", source_kind="UPLOAD", target="customers", key_field="code", mapping=MAP,
                              conflict_rule="source_wins", delete_mode="deactivate", history=[])
        db.add(sync)
        await db.commit()
        r1 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,100\nG3{s}-2,Outlet Two,200\nG3{s}-3,Outlet Three,300\n", "csv"),
                              dry_run=False, user="t")
        await db.commit()
        assert r1.status == "SUCCESS" and r1.counts["create"] == 3
        # row 1 now has a bad number (key parseable) and row 3 vanished: nothing may be deactivated, status PARTIAL_SUCCESS
        r2 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,oops\nG3{s}-2,Outlet Two,200\n", "csv"),
                              dry_run=False, user="t")
        await db.commit()
        assert r2.status == "PARTIAL_SUCCESS" and r2.counts["error"] == 1 and r2.counts["delete"] == 0
        assert r2.warnings == ["deactivation skipped: 1 validation errors"]
        rows = {c.code: c for c in (await db.execute(select(Customer).where(Customer.code.like(f"G3{s}-%")))).scalars()}
        assert all(c.is_active for c in rows.values())
        # clean full snapshot afterwards: row 3 is deactivated; row 1 (failed before) was not wrongly dropped
        r3 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,100\nG3{s}-2,Outlet Two,200\n", "csv"),
                              dry_run=False, user="t")
        await db.commit()
        assert r3.status == "SUCCESS" and r3.counts["delete"] == 1 and not r3.warnings
        await db.refresh(rows[f"G3{s}-3"])
        assert rows[f"G3{s}-3"].is_active is False and rows[f"G3{s}-1"].is_active
        # every row invalid -> FAILED, still no deactivation; rollback is refused for FAILED, allowed for PARTIAL/SUCCESS
        r4 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3{s}-1,Outlet One,bad\n", "csv"), dry_run=False, user="t")
        assert r4.status == "FAILED" and r4.warnings
        with pytest.raises(dss.SyncError):
            await dss.rollback(db, r4, "t")
        await db.commit()


# ── INT-007/028/029 outbound idempotency, backoff, counters ────────────────────────────────────────────────────

def test_backoff_and_retry_after_and_ack_parsing():
    assert dss.retry_after_seconds("3") == 3.0 and dss.retry_after_seconds(None) is None and dss.retry_after_seconds("junk") is None
    d1, d2, d3 = (dss.backoff_delay(n, rand=lambda: 1.0) for n in (1, 2, 3))
    assert (d1, d2, d3) == (0.5, 1.0, 2.0)                                   # exponential
    assert dss.backoff_delay(1, rand=lambda: 0.0) == 0.25                    # jitter lower bound = 50%
    assert dss.backoff_delay(1, 7.0, rand=lambda: 1.0) == 7.0                # Retry-After is a floor
    assert dss.backoff_delay(20, rand=lambda: 1.0) == dss.OUT_MAX_DELAY      # capped step

    class R:
        def __init__(self, b): self._b = b
        def json(self):
            if isinstance(self._b, Exception): raise self._b
            return self._b
    assert dss._ack_count(R(ValueError()), 5) == 5 and dss._ack_count(R({"ok": 1}), 5) == 5
    assert dss._ack_count(R({"acknowledged": 3}), 5) == 3 and dss._ack_count(R({"ack": False}), 5) == 0
    assert dss._ack_count(R({"accepted": 99}), 5) == 5


def _target_app(mode: str):
    """Local mock target. Honours Idempotency-Key (a repeated key returns the stored answer without processing again).
    mode 'drop_once': processes the first request of the first chunk, then drops the response. 'down': always 500.
    'throttle': 429 + Retry-After first, then fine."""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    app = FastAPI()
    st = {"processed": {}, "calls": [], "dropped": False, "applied_rows": []}

    @app.post("/inbox")
    async def inbox(request: Request):
        key, batch = request.headers.get("Idempotency-Key"), request.headers.get("X-POVU-Batch-Id")
        st["calls"].append((key, batch))
        if mode == "down" or (mode == "toggle" and st.get("down")) or (mode == "toggle" and st.get("down2") and key.endswith(":2")) \
                or (mode == "toggle" and st.get("down_n") and key.endswith(f":{st['down_n']}")):
            return JSONResponse({"error": "down"}, status_code=503 if mode == "toggle" else 500)
        if mode == "throttle" and len(st["calls"]) == 1:
            return JSONResponse({"error": "slow down"}, status_code=429, headers={"Retry-After": "2"})
        body = await request.json()
        if key not in st["processed"]:
            st["applied_rows"].extend(body["rows"])
            st["processed"][key] = {"acknowledged": len(body["rows"])}
        if mode == "accepted_202":                                          # queued for later, nothing confirmed
            return JSONResponse({"status": "queued"}, status_code=202)
        if mode == "partial_ack" and key.endswith(":2"):                     # confirms only part of chunk 2
            return {"acknowledged": 1}
        if mode == "drop_2" and key.endswith(":2"):                          # chunk 2 is applied, its answer never arrives
            raise RuntimeError("connection reset after processing chunk 2")
        if mode == "drop_once" and not st["dropped"]:
            st["dropped"] = True
            raise RuntimeError("connection reset after processing")      # the response never reaches the ERP
        return st["processed"][key]
    app.state.st = st
    return app


async def _out_sync(db, s, mode, monkeypatch, n_rows=5, chunk=2):
    from datetime import datetime, timedelta, timezone
    import httpx
    from app.core import provider_http
    from app.core.config import settings
    from app.models.data_sync import SyncDefinition
    from app.models.sales import Customer
    mark = datetime.now(timezone.utc)
    for i in range(n_rows):
        db.add(Customer(code=f"G3O{s}-{i}", name=f"POVU Outlet {i}", currency="KES"))
    app = _target_app(mode)
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(dss, "OUT_CHUNK", chunk)
    waits = []

    async def fake_sleep(x):
        waits.append(x)
    monkeypatch.setattr(dss, "_sleep", fake_sleep)
    provider_http.set_test_transport(httpx.ASGITransport(app=app, raise_app_exceptions=True))
    sync = SyncDefinition(name=f"G3 out {s} {mode}", direction="OUT", source_kind="HTTP_JSON", source_url="http://target.test/inbox",
                          target="customers", key_field="code", watermark=mark, history=[],
                          mapping=[{"target": "code", "source": "id"}, {"target": "name", "source": "title"}])
    db.add(sync)
    await db.commit()
    return app, sync, waits


@DB
@pytest.mark.asyncio
async def test_int145_dropped_response_does_not_duplicate_on_idempotent_target(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, waits = await _out_sync(db, s, "drop_once", monkeypatch)
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
        finally:
            provider_http.set_test_transport(None)
        st = app.state.st
        mine = [r for r in st["applied_rows"] if r["id"].startswith(f"G3O{s}-")]
        assert len(mine) == 5 and len({r["id"] for r in mine}) == 5            # each row exactly once at the target
        assert run.status == "SUCCESS" and run.attempts == 2 and run.batch_id
        assert run.counts["attempted"] == run.counts["delivered"] == run.counts["acknowledged"] == 5
        keys = [k for k, _b in st["calls"]]
        assert keys[0] == keys[1] == f"{run.batch_id}:1"                       # retry reuses the key
        assert [k for k in dict.fromkeys(keys)] == [f"{run.batch_id}:{n}" for n in (1, 2, 3)]
        assert {b for _k, b in st["calls"]} == {run.batch_id}
        assert len(waits) == 1 and 0.25 <= waits[0] <= 0.5                      # one jittered backoff
        assert [c["ok"] for c in run.chunks] == [True, True, True]


@DB
@pytest.mark.asyncio
async def test_failed_run_never_reports_delivered_and_keeps_the_watermark(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, waits = await _out_sync(db, s, "down", monkeypatch)
        before = sync.watermark
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t", attempts=3)
            await db.commit()
        finally:
            provider_http.set_test_transport(None)
        assert run.status == "RETRY_PENDING" and run.counts["attempted"] == 2 and run.finished_at is None   # first chunk only, then stop
        assert run.next_retry_at is not None
        assert run.counts["delivered"] == 0 and run.counts["acknowledged"] == 0
        assert sync.watermark == before and "HTTP 500" in run.errors[0]["error"]
        assert len({k for k, _ in app.state.st["calls"]}) == 1 and len(app.state.st["calls"]) == 3   # same key every try
        assert len(waits) == 2


@DB
@pytest.mark.asyncio
async def test_retry_after_is_honoured(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, waits = await _out_sync(db, s, "throttle", monkeypatch, n_rows=2, chunk=10)
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
        finally:
            provider_http.set_test_transport(None)
        assert run.status == "SUCCESS" and waits == [2.0]
        assert run.counts["delivered"] == 2


# ── INT-008/147 composite export cursor ────────────────────────────────────────────────────────────────────────

async def _same_timestamp_customers(db, s, n):
    from datetime import datetime, timezone
    from sqlalchemy import insert
    from app.models.sales import Customer
    ts = datetime.now(timezone.utc)
    await db.execute(insert(Customer), [{"id": uuid.uuid4(), "code": f"G3C{s}-{i:04d}", "name": f"POVU Outlet {i}", "currency": "KES",
                                          "updated_at": ts, "created_at": ts} for i in range(n)])
    await db.commit()
    return ts


@DB
@pytest.mark.asyncio
async def test_int147_3000_rows_with_identical_updated_at_export_completely():
    from datetime import timedelta
    from app.db.session import AsyncSessionLocal
    from app.services import m50_sync as m50
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        ts = await _same_timestamp_customers(db, s, 3000)
        spec = dss.TARGETS["customers"]
        since, seen, pages = m50.Cursor(ts - timedelta(microseconds=1)), [], 0
        while True:
            page = await m50.export_rows(db, spec, since, {}, limit=1000)
            if not page:
                break
            pages += 1
            seen += [r["code"] for _c, r in page]
            since = page[-1][0]
        mine = [c for c in seen if c.startswith(f"G3C{s}-")]
        assert len(mine) == 3000 and len(set(mine)) == 3000 and pages >= 3
        # the old timestamp-only cursor would have skipped everything after page 1 when resumed at that timestamp
        legacy = await m50.export_rows(db, spec, ts, {}, limit=1000)
        assert not [r for _c, r in legacy if r["code"].startswith(f"G3C{s}-")]       # legacy strictly-after semantics kept
        assert m50.as_cursor(ts) == m50.Cursor(ts, None) and m50.as_cursor((ts, "x")) == m50.Cursor(ts, "x")


@DB
@pytest.mark.asyncio
async def test_outbound_runs_walk_through_identical_timestamps_using_the_stored_cursor(monkeypatch):
    from datetime import timedelta
    import httpx
    from app.core import provider_http
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        ts = await _same_timestamp_customers(db, s, 1200)
        app = _target_app("ok")
        monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
        provider_http.set_test_transport(httpx.ASGITransport(app=app))
        sync = SyncDefinition(name=f"G3 cursor {s}", direction="OUT", source_kind="HTTP_JSON", source_url="http://target.test/inbox",
                              target="customers", key_field="code", watermark=ts - timedelta(microseconds=1), history=[],     # legacy: no id
                              mapping=[{"target": "code", "source": "id"}])
        db.add(sync)
        await db.commit()
        try:
            for _ in range(3):
                await dss.run_out(db, sync, dry_run=False, user="t")
                await db.commit()
        finally:
            provider_http.set_test_transport(None)
        got = [r["id"] for r in app.state.st["applied_rows"] if r["id"].startswith(f"G3C{s}-")]
        assert len(got) == 1200 == len(set(got)) and sync.watermark_id


# ── INT-031/032/033/152 who a sync runs as, token revocation, creator's permission at definition ──────────────────

async def _real_user(db, tag, perms=(), active=True):
    """A persisted user whose role grants `perms` (permissions are created when the template lacks them)."""
    from sqlalchemy import insert, select
    from app.models.role import Permission, Role, role_permission
    from app.models.user import User, user_role
    u = User(username=f"{tag}-{uuid.uuid4().hex[:6]}", email=f"{tag}-{uuid.uuid4().hex[:6]}@povu-demo.test", full_name=tag,
             hashed_password="x", is_active=active)
    r = Role(name=f"g3-{tag}-{uuid.uuid4().hex[:6]}", description="g3 test")
    db.add_all([u, r])
    await db.flush()
    for code in perms:
        p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
        if p is None:
            p = Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
            db.add(p)
            await db.flush()
        await db.execute(insert(role_permission).values(role_id=r.id, permission_id=p.id))
    await db.execute(insert(user_role).values(user_id=u.id, role_id=r.id))
    await db.commit()
    return u.id, u.username, r.id


def test_check_run_permission_rules():
    from types import SimpleNamespace as NS
    def user(*codes):
        return NS(is_superuser=False, access_scopes=[], roles=[NS(name="r", is_active=True, access_scopes=[], permissions=[NS(code=c, is_active=True) for c in codes])])
    dss.check_run_permission(user("sales.edit"), "customers", "IN", MAP[:2])
    dss.check_run_permission(user("sales.view_all"), "customers", "OUT", MAP[:2])
    for u, direction, mapping, msg in ((user("crm.edit_all"), "IN", MAP[:2], "may not change customers"),
                                       (user("crm.view"), "OUT", MAP[:2], "may not export customers"),
                                       (user("sales.edit"), "IN", MAP, "credit_limit")):
        with pytest.raises(dss.SyncError) as e:
            dss.check_run_permission(u, "customers", direction, mapping)
        assert e.value.status == 403 and msg in str(e.value)


@DB
@pytest.mark.asyncio
async def test_int152_scheduled_run_executes_as_creator_and_fails_when_permission_is_gone(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import httpx
    from sqlalchemy import delete, select, update
    from app.core import provider_http
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.notifications import Notification
    from app.models.user import User, user_role
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        admin_id, admin_name, _ = await _real_user(db, "g3adm", ("crm.edit_all",))
        owner_id, owner_name, owner_role = await _real_user(db, "g3own", ("sales.view_all",))
        app = _target_app("ok")
        monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
        provider_http.set_test_transport(httpx.ASGITransport(app=app))
        sync = SyncDefinition(name=f"G3 sched {s}", direction="OUT", source_kind="HTTP_JSON", source_url="http://target.test/inbox",
                              target="customers", key_field="code", every_minutes=15, created_by=owner_name, history=[],
                              mapping=[{"target": "code", "source": "id"}])
        db.add(sync)
        await db.commit()
        sid = sync.id

        async def due():
            await db.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
            await db.commit()

        async def last_run():
            return (await db.execute(select(SyncRun).where(SyncRun.sync_id == sid).order_by(SyncRun.started_at.desc()).limit(1))).scalar_one()
        try:
            await due()
            await dss.tick(db)
            r1 = await last_run()
            assert r1.status in ("SUCCESS", "PARTIAL_SUCCESS") and r1.run_by == owner_name and r1.trigger == "SCHEDULED"
            # the creator loses the permission: the queued/next scheduled run fails, an administrator is told
            await db.execute(delete(user_role).where(user_role.c.user_id == owner_id))
            await db.commit()
            await due()
            await dss.tick(db)
            r2 = await last_run()
            assert r2.status == "FAILED" and r2.errors[0]["error"].startswith("owner lacks permission") and r2.counts == {}
            note = (await db.execute(select(Notification).where(Notification.user_id == str(admin_id), Notification.reference_id == str(sid)))).scalars().all()
            assert note and "did not run" in note[0].title
            # a deactivated creator fails too, even with the permission back
            from sqlalchemy import insert
            await db.execute(insert(user_role).values(user_id=owner_id, role_id=owner_role))
            await db.execute(update(User).where(User.id == owner_id).values(is_active=False))
            await db.commit()
            await due()
            await dss.tick(db)
            r3 = await last_run()
            assert r3.status == "FAILED" and "deactivated" in r3.errors[0]["error"]
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_webhook_token_rotation_disable_and_creator_permission():
    from sqlalchemy import delete, select
    from app.api.v1.endpoints import data_sync as api
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.user import user_role
    async with AsyncSessionLocal() as db:
        owner_id, owner_name, _ = await _real_user(db, "g3hook", ("crm.edit",))
        sync = SyncDefinition(name=f"G3 hook {uuid.uuid4().hex[:4]}", source_kind="WEBHOOK", target="crm_contacts", key_field="email",
                              created_by=owner_name, secret=dss.encrypt("tok-one"), history=[],
                              mapping=[{"target": "email", "source": "mail", "transforms": ["email"]}, {"target": "full_name", "source": "who"}])
        db.add(sync)
        await db.commit()
        sid = sync.id
        adm_id, adm_name, _ = await _real_user(db, "g3sa")
        admin = type("U", (), {"is_superuser": True, "username": adm_name, "id": adm_id, "email": f"{adm_name}@povu-demo.test",
                               "roles": [], "access_scopes": []})()

        def body():
            return {"rows": [{"mail": f"g3{uuid.uuid4().hex[:5]}@POVU-demo.test", "who": "Hook Person"}]}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test") as c:
            url = f"/api/v1/public/data-sync/{sid}"
            r = await c.post(url, json=body(), headers={"Authorization": "Bearer tok-one"})
            assert r.status_code == 200 and r.json()["counts"]["create"] == 1
            run = (await db.execute(select(SyncRun).where(SyncRun.id == uuid.UUID(r.json()["run_id"])))).scalar_one()
            assert run.run_by == owner_name and run.trigger == "WEBHOOK"
            # rotate: old token revoked at once, new works
            out = await api.rotate_webhook_token(sid, db, admin)
            new = out["webhook_token"]
            assert new != "tok-one"
            assert (await c.post(url, json=body(), headers={"Authorization": "Bearer tok-one"})).status_code == 401
            assert (await c.post(url, json=body(), headers={"Authorization": f"Bearer {new}"})).status_code == 200
            # creator loses the permission after the token was issued: the queued/incoming job fails, nothing is written
            await db.execute(delete(user_role).where(user_role.c.user_id == owner_id))
            await db.commit()
            r = await c.post(url, json=body(), headers={"Authorization": f"Bearer {new}"})
            assert r.status_code == 403 and "owner lacks permission" in r.json()["detail"]
            failed = (await db.execute(select(SyncRun).where(SyncRun.sync_id == sid, SyncRun.status == "FAILED"))).scalars().all()
            assert failed and failed[0].trigger == "WEBHOOK"
            # disabled endpoint: 401 even with the right token; enabling brings it back to the 403 above
            await api.set_active(sid, api.ActiveIn(active=False), db, admin)
            assert (await c.post(url, json=body(), headers={"Authorization": f"Bearer {new}"})).status_code == 401
            await db.refresh(sync)
            assert sync.active is False


@DB
@pytest.mark.asyncio
async def test_int033_defining_a_sync_needs_the_creators_own_target_permission():
    from fastapi import HTTPException
    from app.api.v1.endpoints import data_sync as api
    from app.db.session import AsyncSessionLocal
    from types import SimpleNamespace as NS
    s = uuid.uuid4().hex[:4]
    body = api.SyncIn(name=f"G3 def {s}", source_kind="UPLOAD", target="customers", key_field="code", mapping=MAP[:2])
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3def")
        crm_admin = NS(is_superuser=False, username=uname, id=uid, access_scopes=[], email=f"{uname}@povu-demo.test", full_name="x",
                       roles=[NS(name="r", is_active=True, access_scopes=[], permissions=[NS(code="crm.edit_all", is_active=True)])])
        with pytest.raises(HTTPException) as e:
            await api.create(body, db, crm_admin)                 # crm.edit_all alone does not grant writing customers
        assert e.value.status_code == 403 and "may not change customers" in e.value.detail
        await db.rollback()
        crm_admin.roles[0].permissions.append(NS(code="sales.edit", is_active=True))
        out = await api.create(body, db, crm_admin)
        assert out["target"] == "customers"


# ── INT-005/006/011/161 replay keeps direction, mapping version and the full input ────────────────────────────────

def test_legacy_run_with_a_capped_input_is_refused_not_replayed_partially(monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS
    monkeypatch.setattr(dss, "MAX_INPUT_KEEP", 3)
    capped = NS(input_truncated=False, input_rows=None, input=[{"a": 1}] * 3, counts={"create": 7}, input_sha256=None, id=None)
    with pytest.raises(dss.SyncError) as e:
        asyncio.run(dss.load_input(None, capped))
    assert e.value.status == 409 and "first 3 of 7" in str(e.value)
    whole = NS(input_truncated=False, input_rows=None, input=[{"a": 1}] * 2, counts={"create": 2}, input_sha256=None, id=None)
    assert asyncio.run(dss.load_input(None, whole)) == [{"a": 1}] * 2


async def _su(db):
    from types import SimpleNamespace as NS
    uid, name, _ = await _real_user(db, "g3su")
    return NS(is_superuser=True, id=uid, username=name, email=f"{name}@povu-demo.test", full_name="su", roles=[], access_scopes=[])


@DB
@pytest.mark.asyncio
async def test_int161_replay_uses_original_mapping_and_full_input_and_current_mapping_is_a_separate_action(monkeypatch):
    from sqlalchemy import select
    from app.api.v1.endpoints import data_sync as api
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.sales import Customer
    monkeypatch.setattr(dss, "MAX_INPUT_KEEP", 50)
    s = uuid.uuid4().hex[:4].upper()
    m1 = [{"target": "code", "source": "Code", "transforms": ["trim", "upper"]}, {"target": "name", "source": "Name", "transforms": ["upper"]}]
    m2 = [{"target": "code", "source": "Code", "transforms": ["trim", "upper"]}, {"target": "name", "source": "Name", "transforms": ["lower"]}]
    csv = "Code,Name\n" + "".join(f"G3R{s}-{i:03d},Outlet {i}\n" for i in range(120))
    async with AsyncSessionLocal() as db:
        admin = await _su(db)
        sync = SyncDefinition(name=f"G3 replay {s}", source_kind="UPLOAD", target="customers", key_field="code", mapping=m1, history=[])
        db.add(sync)
        await db.commit()
        r1 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        assert r1.counts["create"] == 120 and len(r1.input) == 50 and r1.input_rows == 120 and r1.input_sha256 and not r1.input_truncated
        assert r1.mapping_snapshot["version"] == 1 and r1.mapping_snapshot["mapping"] == m1
        rid = r1.id
        # new mapping version
        sync.history = [*sync.history, {"version": 1, "mapping": m1, "conflict_rule": "source_wins", "delete_mode": "ignore"}]
        sync.mapping, sync.version = m2, 2
        await db.commit()
        # replay = original mapping + ALL 120 rows (not the 50 kept inline): nothing changes
        out = await api.replay(rid, db, admin)
        assert out["trigger"] == "REPLAY" and out["version"] == 1 and out["counts"]["unchanged"] == 120 and out["counts"]["update"] == 0
        # the same input through the CURRENT mapping is its own explicit action and changes the names
        out2 = await api.rerun_current_mapping(rid, db, admin)
        assert out2["version"] == 2 and out2["counts"]["update"] == 120
        c = (await db.execute(select(Customer).where(Customer.code == f"G3R{s}-005"))).scalar_one()
        assert c.name == "outlet 5"
        # a run from before M60 (no snapshot) finds its mapping in the sync history
        old = (await db.execute(select(SyncRun).where(SyncRun.id == rid))).scalar_one()
        old.mapping_snapshot = None
        await db.commit()
        assert dss.snapshot_for_replay(sync, old)["mapping"] == m1
        out3 = await api.replay(rid, db, admin)
        assert out3["version"] == 1 and out3["counts"]["update"] == 120            # back to the original (upper-case) names
        await db.refresh(c)
        assert c.name == "OUTLET 5"
        # version gone from history: refused instead of using another mapping
        sync.history = []
        old.mapping_snapshot = None
        await db.commit()
        with pytest.raises(HTTPException) as e:
            await api.replay(rid, db, admin)
        assert e.value.status_code == 409 and "no longer available" in e.value.detail
        await db.rollback()
        # checksum guard
        from sqlalchemy import update
        await db.execute(update(SyncRun).where(SyncRun.id == rid).values(mapping_snapshot={"version": 2, "mapping": m2, "conflict_rule": "source_wins", "delete_mode": "ignore"},
                                                                         input_blob=b"\x1f\x8b-not-gzip"))
        await db.commit()
        db.expire_all()
        with pytest.raises(Exception):
            await api.replay(rid, db, admin)
        await db.rollback()


@DB
@pytest.mark.asyncio
async def test_int011_input_over_the_hard_cap_is_flagged_and_replay_refused_with_a_clear_error(monkeypatch):
    from app.api.v1.endpoints import data_sync as api
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    monkeypatch.setattr(dss, "MAX_INPUT_KEEP", 10)
    monkeypatch.setattr(dss, "MAX_STORE_ROWS", 40)
    s = uuid.uuid4().hex[:4].upper()
    csv = "Code,Name\n" + "".join(f"G3T{s}-{i:03d},Outlet {i}\n" for i in range(60))
    async with AsyncSessionLocal() as db:
        admin = await _su(db)
        sync = SyncDefinition(name=f"G3 cap {s}", source_kind="UPLOAD", target="customers", key_field="code", history=[],
                              mapping=[{"target": "code", "source": "Code"}, {"target": "name", "source": "Name"}])
        db.add(sync)
        await db.commit()
        r = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        assert r.input_truncated is True and r.input_rows == 60 and len(r.input) == 10
        with pytest.raises(HTTPException) as e:
            await api.replay(r.id, db, admin)
        assert e.value.status_code == 409 and "60 rows" in e.value.detail and "cannot be replayed" in e.value.detail


@DB
@pytest.mark.asyncio
async def test_int005_outbound_run_is_replayed_as_an_outbound_delivery(monkeypatch):
    from app.api.v1.endpoints import data_sync as api
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        admin = await _su(db)
        app, sync, _w = await _out_sync(db, s, "ok", monkeypatch, n_rows=3, chunk=10)
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            wm = (sync.watermark, sync.watermark_id)
            out = await api.replay(run.id, db, admin)
        finally:
            provider_http.set_test_transport(None)
        assert out["trigger"] == "REPLAY" and out["status"] == "SUCCESS" and out["batch_id"] != run.batch_id
        assert out["counts"]["delivered"] == 3
        mine = [r for r in app.state.st["applied_rows"] if r["id"].startswith(f"G3O{s}-")]
        assert len(mine) == 6                                              # delivered again, on purpose, under a new batch id
        await db.refresh(sync)
        assert (sync.watermark, sync.watermark_id) == wm                   # replay never moves the cursor


# ── INT-009/010/030/150 hash skip vs target state, safe rollback of created rows, optimistic conflict resolution ─────

LIMIT_MAP = [{"target": "code", "source": "Code", "transforms": ["trim", "upper"]}, {"target": "name", "source": "Name"},
             {"target": "credit_limit", "source": "Limit", "transforms": ["number"]}]


async def _mk_sync(db, name, rule="source_wins", mapping=LIMIT_MAP):
    from app.models.data_sync import SyncDefinition
    sync = SyncDefinition(name=name, source_kind="UPLOAD", target="customers", key_field="code", mapping=mapping, conflict_rule=rule,
                          delete_mode="ignore", history=[])
    db.add(sync)
    await db.commit()
    return sync


@DB
@pytest.mark.asyncio
async def test_int030_unchanged_source_row_does_not_hide_an_erp_drift_under_source_wins():
    from decimal import Decimal
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    csv = f"Code,Name,Limit\nG3H{s}-1,Outlet,100\n"
    async with AsyncSessionLocal() as db:
        sync = await _mk_sync(db, f"G3 hash {s}")
        r1 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        assert r1.counts["create"] == 1
        c = (await db.execute(select(Customer).where(Customer.code == f"G3H{s}-1"))).scalar_one()
        r2 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        assert r2.counts["unchanged"] == 1 and r2.counts["update"] == 0              # nothing drifted: skipped
        c.credit_limit = Decimal("120")                                                # someone edits the ERP
        await db.commit()
        r3 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")   # same source row, same hash
        await db.commit()
        assert r3.counts["update"] == 1 and r3.counts["unchanged"] == 0
        await db.refresh(c)
        assert c.credit_limit == Decimal("100")                                         # ERP 120 -> source value 100
        r4 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        assert r4.counts["unchanged"] == 1


@DB
@pytest.mark.asyncio
async def test_erp_drift_under_skip_rule_is_raised_once_not_every_run():
    from decimal import Decimal
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.m50_data_sso import SyncConflict
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    csv = f"Code,Name,Limit\nG3K{s}-1,Outlet,100\n"
    async with AsyncSessionLocal() as db:
        sync = await _mk_sync(db, f"G3 skip {s}", rule="skip")
        await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        c = (await db.execute(select(Customer).where(Customer.code == f"G3K{s}-1"))).scalar_one()
        c.credit_limit = Decimal("120")
        await db.commit()
        r2 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        r3 = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        assert r2.counts["skip"] == 1 and r3.counts["unchanged"] == 1 and r3.counts["skip"] == 0
        n = (await db.execute(select(func.count()).select_from(SyncConflict).where(SyncConflict.sync_id == sync.id))).scalar_one()
        assert n == 1


@DB
@pytest.mark.asyncio
async def test_int009_rollback_does_not_delete_created_rows_that_changed_or_have_dependents():
    from datetime import date
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.sales import Customer, SalesOrder
    s = uuid.uuid4().hex[:4].upper()
    csv = "Code,Name,Limit\n" + "".join(f"G3B{s}-{i},Outlet {i},100\n" for i in range(1, 5))
    async with AsyncSessionLocal() as db:
        sync = await _mk_sync(db, f"G3 rb {s}")
        run = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        cs = {c.code: c for c in (await db.execute(select(Customer).where(Customer.code.like(f"G3B{s}-%")))).scalars()}
        cs[f"G3B{s}-1"].name = "Renamed by a person"                                    # changed after the run
        db.add(SalesOrder(order_no=f"SO-G3B{s}", customer_id=cs[f"G3B{s}-2"].id, order_date=date.today(),     # has a dependent
                          requested_delivery_date=date.today(), currency="KES"))
        await db.commit()
        out = await dss.rollback(db, run, "t")
        await db.commit()
        reasons = {x["reason"] for x in out["skipped"]}
        assert out["removed"] == 2 and out["skipped_count"] == 2 and out["deactivated"] == 0
        assert any("changed after" in r for r in reasons) and any("depend" in r for r in reasons)
        left = {c.code for c in (await db.execute(select(Customer).where(Customer.code.like(f"G3B{s}-%")))).scalars()}
        assert left == {f"G3B{s}-1", f"G3B{s}-2"} and run.status == "ROLLED_BACK" and run.warnings


@DB
@pytest.mark.asyncio
async def test_int150_conflict_resolution_refuses_when_the_erp_value_changed_since():
    from decimal import Decimal
    from sqlalchemy import select
    from app.api.v1.endpoints import data_sync as api
    from app.db.session import AsyncSessionLocal
    from app.models.m50_data_sso import SyncConflict
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        admin = await _su(db)
        sync = await _mk_sync(db, f"G3 cf {s}", rule="skip")
        await dss.run_in(db, sync, dss.parse_upload(f"Code,Name,Limit\nG3F{s}-1,Outlet,100\nG3F{s}-2,Outlet 2,100\n", "csv"), dry_run=False, user="t")
        await db.commit()
        cs = {c.code: c for c in (await db.execute(select(Customer).where(Customer.code.like(f"G3F{s}-%")))).scalars()}
        for c in cs.values():
            c.credit_limit = Decimal("120")
        await db.commit()
        await dss.run_in(db, sync, dss.parse_upload(f"Code,Name,Limit\nG3F{s}-1,Outlet,150\nG3F{s}-2,Outlet 2,150\n", "csv"), dry_run=False, user="t")
        await db.commit()
        cf = {c.key: c for c in (await db.execute(select(SyncConflict).where(SyncConflict.sync_id == sync.id))).scalars()}
        cf_ids = {k: c.id for k, c in cf.items()}
        assert {c.erp_value for c in cf.values()} == {"120"}
        cs[f"G3F{s}-1"].credit_limit = Decimal("130")                                  # ERP moved again after the conflict was raised
        await db.commit()
        with pytest.raises(HTTPException) as e:
            await api.resolve_conflict(cf_ids[f"G3F{s}-1"], api.ResolveIn(resolution="SOURCE"), db, admin)
        assert e.value.status_code == 409 and "changed since this conflict was raised" in e.value.detail
        await db.rollback()
        out = await api.resolve_conflict(cf_ids[f"G3F{s}-2"], api.ResolveIn(resolution="SOURCE"), db, admin)     # untouched: applies
        assert out["resolution"] == "SOURCE"
        await db.refresh(cs[f"G3F{s}-2"])
        await db.refresh(cs[f"G3F{s}-1"])
        assert cs[f"G3F{s}-2"].credit_limit == Decimal("150") and cs[f"G3F{s}-1"].credit_limit == Decimal("130")


# ── INT-026/027/149 durable lease, crash recovery, truthful triggers ───────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_int149_crashed_worker_lease_expires_and_the_slot_is_recovered_once():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select, update
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        sync = SyncDefinition(name=f"G3 lease {s}", direction="OUT", source_kind="HTTP_JSON", source_url="http://target.test/inbox", target="products",
                              key_field="sku", mapping=[], every_minutes=15, next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                              created_by="nobody", history=[])
        db.add(sync)
        await db.commit()
        sid = sync.id
    # worker A claims the slot and "crashes" (never completes); worker B (own session) finds nothing while the lease is live
    async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
        got = [x for x in await dss.claim_due(a) if x[0].id == sid]
        assert len(got) == 1 and got[0][2] is False
        assert not [x for x in await dss.claim_due(b) if x[0].id == sid]
        first_token = got[0][1]
        # next_run_at has NOT been advanced by the claim
        row = (await b.execute(select(SyncDefinition).where(SyncDefinition.id == sid))).scalar_one()
        await b.refresh(row)
        assert row.next_run_at <= datetime.now(timezone.utc) and row.lease_token == first_token
        # the lease expires without a heartbeat: the slot is recovered, once, and the abandoned attempt is on record
        await b.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5)))
        await b.commit()
        again = [x for x in await dss.claim_due(b) if x[0].id == sid]
        assert len(again) == 1 and again[0][2] is True and again[0][1] != first_token
        assert not [x for x in await dss.claim_due(a) if x[0].id == sid]
        runs = (await b.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalars().all()
        assert len(runs) == 1 and runs[0].status == "FAILED" and "did not finish" in runs[0].errors[0]["error"] and runs[0].trigger == "SCHEDULED"
        # completion advances next_run_at and releases the lease; a stale token cannot complete someone else's slot (INT-N003:
        # it is told so, and its caller rolls its results back)
        with pytest.raises(dss.LeaseLost):
            await dss.complete_lease(b, sid, first_token)
        await b.rollback()
        await b.refresh(row)
        assert row.lease_token == again[0][1]
        await dss.complete_lease(b, sid, again[0][1])
        await b.commit()
        await b.refresh(row)
        assert row.lease_token is None and row.next_run_at > datetime.now(timezone.utc) + timedelta(minutes=10)


@DB
@pytest.mark.asyncio
async def test_scheduled_inbound_and_outbound_runs_record_the_scheduled_trigger_and_release_the_lease(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import httpx
    from sqlalchemy import select, update
    from app.core import provider_http
    from app.core.config import settings
    from fastapi import FastAPI
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    src = FastAPI()

    @src.get("/rows")
    async def rows():
        return {"rows": [{"Code": f"G3S{s}-1", "Name": "Scheduled Outlet"}]}
    out_app = _target_app("ok")
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")

    class Both(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            t = httpx.ASGITransport(app=src if request.url.path == "/rows" else out_app)
            return await t.handle_async_request(request)
    provider_http.set_test_transport(Both())
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3sch", ("sales.edit", "sales.view_all"))
        past = datetime.now(timezone.utc) - timedelta(minutes=1)
        d_in = SyncDefinition(name=f"G3 sched-in {s}", direction="IN", source_kind="HTTP_JSON", source_url="http://src.test/rows", target="customers",
                              key_field="code", every_minutes=15, next_run_at=past, created_by=uname, history=[],
                              mapping=[{"target": "code", "source": "Code"}, {"target": "name", "source": "Name"}])
        d_out = SyncDefinition(name=f"G3 sched-out {s}", direction="OUT", source_kind="HTTP_JSON", source_url="http://src.test/inbox", target="customers",
                               key_field="code", every_minutes=15, next_run_at=past, created_by=uname, history=[],
                               watermark=datetime.now(timezone.utc), mapping=[{"target": "code", "source": "id"}])
        db.add_all([d_in, d_out])
        await db.commit()
        ids = (d_in.id, d_out.id)
        try:
            assert await dss.tick(db) >= 2
        finally:
            provider_http.set_test_transport(None)
        for sid in ids:
            r = (await db.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalars().all()
            assert len(r) == 1 and r[0].trigger == "SCHEDULED" and r[0].status in ("SUCCESS", "PARTIAL_SUCCESS"), (r[0].status, r[0].errors)
            sy = (await db.execute(select(SyncDefinition).where(SyncDefinition.id == sid))).scalar_one()
            await db.refresh(sy)
            assert sy.lease_token is None and sy.next_run_at > datetime.now(timezone.utc) + timedelta(minutes=10)


# ── INT-057 export / import of sync definitions ────────────────────────────────────────────────────────────────────

def test_scrub_url_drops_credentials():
    assert dss.scrub_url("https://svc:pw@feeds.povu.example:8443/rows?page=2&api_key=abc&Token=x#f") == "https://feeds.povu.example:8443/rows?page=2"
    assert dss.scrub_url(None) is None and dss.scrub_url("https://feeds.povu.example/rows") == "https://feeds.povu.example/rows"


@DB
@pytest.mark.asyncio
async def test_int057_definitions_package_round_trip_without_secrets_and_with_permission_checks():
    import json as _json
    from types import SimpleNamespace as NS
    from sqlalchemy import select
    from app.api.v1.endpoints import data_sync as api
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        su = await _su(db)
        uid, uname, _ = await _real_user(db, "g3imp")
        a = SyncDefinition(name=f"G3 pkg pull {s}", source_kind="HTTP_JSON", source_url=f"https://svc:hunter2@feeds.povu.example/rows?api_key=SECRETKEY{s}&page=1",
                           target="customers", key_field="code", mapping=MAP[:2], conflict_rule="target_wins", delete_mode="deactivate",
                           every_minutes=30, secret=dss.encrypt(f"BEARER{s}"), created_by=uname, history=[])
        b = SyncDefinition(name=f"G3 pkg hook {s}", source_kind="WEBHOOK", target="crm_contacts", key_field="email", secret=dss.encrypt(f"HOOKTOKEN{s}"),
                           mapping=[{"target": "email", "source": "mail"}, {"target": "full_name", "source": "who"}], created_by=uname, history=[])
        db.add_all([a, b])
        await db.commit()
        pkg = await api.export_definitions(f"{a.id},{b.id}", db, su)
        text = _json.dumps(pkg)
        for secret in (f"BEARER{s}", f"HOOKTOKEN{s}", f"SECRETKEY{s}", "hunter2", dss.encrypt("x") or ""):
            assert secret not in text
        assert pkg["format"] == dss.PACKAGE_FORMAT and pkg["version"] == 1 and len(pkg["definitions"]) == 2
        d0 = next(d for d in pkg["definitions"] if d["name"].endswith(f"pull {s}"))
        assert d0["source_url"] == "https://feeds.povu.example/rows?page=1" and d0["every_minutes"] == 30 and d0["conflict_rule"] == "target_wins"
        # rename (names are unique) -> import by an administrator who may write customers and contacts
        renamed = _json.loads(text)
        for d in renamed["definitions"]:
            d["name"] += " copy"
        renamed["sha256"] = dss._pkg_sum(renamed["definitions"])
        full = NS(is_superuser=False, id=uid, username=uname, email=f"{uname}@povu-demo.test", full_name="x", access_scopes=[],
                  roles=[NS(name="r", is_active=True, access_scopes=[], permissions=[NS(code=c, is_active=True) for c in ("crm.edit_all", "sales.edit", "crm.edit")])])
        dry = await api.import_definitions(api.ImportIn(package=renamed, dry_run=True), db, full)
        assert dry["valid"] == 2 and dry["created"] == []
        n0 = len((await db.execute(select(SyncDefinition).where(SyncDefinition.name.like(f"%{s} copy")))).scalars().all())
        assert n0 == 0
        out = await api.import_definitions(api.ImportIn(package=renamed), db, full)
        assert len(out["created"]) == 2
        made = (await db.execute(select(SyncDefinition).where(SyncDefinition.name.like(f"%{s} copy")))).scalars().all()
        assert len(made) == 2 and all(m.active is False and m.secret is None and m.created_by == uname for m in made)
        got = next(m for m in made if m.name.startswith("G3 pkg pull"))
        assert got.mapping == MAP[:2] and got.every_minutes == 30 and got.delete_mode == "deactivate" and got.source_url == d0["source_url"]
        # refusals: same names again, tampered content, wrong version/format, an importer without the target right
        for pk, msg in ((renamed, "already exists"),):
            with pytest.raises(HTTPException) as e:
                await api.import_definitions(api.ImportIn(package=pk), db, full)
            assert e.value.status_code == 422 and msg in e.value.detail
        await db.rollback()
        tampered = _json.loads(_json.dumps(renamed))
        tampered["definitions"][0]["name"] = "changed after export"
        for pk, msg in ((tampered, "checksum"), ({**renamed, "version": 9}, "Unsupported package version"), ({**renamed, "format": "x"}, "not a data sync")):
            with pytest.raises(HTTPException) as e:
                await api.import_definitions(api.ImportIn(package=pk), db, full)
            assert e.value.status_code == 422 and msg in e.value.detail
        await db.rollback()
        fresh = _json.loads(text)
        for d in fresh["definitions"]:
            d["name"] += " other"
        fresh["sha256"] = dss._pkg_sum(fresh["definitions"])
        crm_only = NS(is_superuser=False, id=uid, username=uname, email="x@povu-demo.test", full_name="x", access_scopes=[],
                      roles=[NS(name="r", is_active=True, access_scopes=[], permissions=[NS(code="crm.edit_all", is_active=True)])])
        with pytest.raises(HTTPException) as e:
            await api.import_definitions(api.ImportIn(package=fresh), db, crm_only)
        assert e.value.status_code == 422 and "may not change customers" in e.value.detail
        assert not (await db.execute(select(SyncDefinition).where(SyncDefinition.name.like(f"%{s} other")))).scalars().all()


# ── INT-151 outage: RETRY_PENDING and resume ───────────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_int151_target_down_run_waits_in_retry_pending_and_resumes_once_without_duplicates(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select, update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3out", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "toggle", monkeypatch, n_rows=5, chunk=2)
        sync.created_by, sync.every_minutes, sync.next_run_at = uname, 15, datetime.now(timezone.utc) - timedelta(minutes=1)
        sid, wm0 = sync.id, sync.watermark
        await db.commit()
        st = app.state.st
        try:
            st["down2"] = True                                   # chunk 1 goes through, chunk 2 hits an outage
            run = await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.commit()
            assert run.status == "RETRY_PENDING" and run.counts["delivered"] == 2 and run.counts["acknowledged"] == 2
            assert [c["ok"] for c in run.chunks] == [True, False] and run.retries == 0
            rid, batch = run.id, run.batch_id
            # while a run is pending the scheduler does not start another one for the same sync (no overlapping/duplicate batch)
            await dss.tick(db)
            assert len((await db.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalars().all()) == 1
            # still down at the first resume: stays pending, retries counted, back-off grows
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            await dss.resume_pending(db)
            r = (await db.execute(select(SyncRun).where(SyncRun.id == rid))).scalar_one()
            await db.refresh(r)
            assert r.status == "RETRY_PENDING" and r.retries == 1 and r.next_retry_at > datetime.now(timezone.utc) + timedelta(seconds=90)
            # the target comes back: the resume re-sends only the undelivered chunks under the SAME keys
            st["down2"] = False
            st["calls"].clear()
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            assert await dss.resume_pending(db) == 1
            await db.refresh(r)
            assert r.status == "SUCCESS" and r.finished_at and r.retries == 2 and r.batch_id == batch
            assert {k for k, _b in st["calls"]} == {f"{batch}:2", f"{batch}:3"}
            assert r.counts["attempted"] == r.counts["delivered"] == r.counts["acknowledged"] == 5
            mine = [x["id"] for x in st["applied_rows"] if x["id"].startswith(f"G3O{s}-")]
            assert len(mine) == 5 == len(set(mine))                              # nothing duplicated, nothing lost
            await db.refresh(sync)
            assert sync.watermark > wm0 and sync.watermark_id                    # cursor moved to the end of the payload
            # now the next scheduled slot may run (nothing new, still SCHEDULED + lease released)
            await dss.tick(db)
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_int151_gives_up_after_the_retry_limit_and_when_the_owner_lost_permission(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import delete, select, update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncRun
    from app.models.notifications import Notification
    from app.models.user import user_role
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        admin_id, _an, _ = await _real_user(db, "g3adm2", ("crm.edit_all",))
        uid, uname, _ = await _real_user(db, "g3out2", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "toggle", monkeypatch, n_rows=2, chunk=5)
        sync.created_by = uname
        sid = sync.id
        await db.commit()
        app.state.st["down"] = True
        try:
            run = await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.commit()
            rid = run.id
            assert run.status == "RETRY_PENDING"
            # the owner loses the right while the job waits: the resume fails it and notifies an administrator
            await db.execute(delete(user_role).where(user_role.c.user_id == uid))
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            await dss.resume_pending(db)
            r = (await db.execute(select(SyncRun).where(SyncRun.id == rid))).scalar_one()
            await db.refresh(r)
            assert r.status == "FAILED" and r.errors[0]["error"].startswith("owner lacks permission")
            assert (await db.execute(select(Notification).where(Notification.user_id == str(admin_id), Notification.reference_id == str(sid)))).scalars().first()
            # retry limit: a pending run at its last retry that fails again is FAILED, not pending forever
            app.state.st["down"] = True
            run2 = await dss.run_out(db, sync, dry_run=False, user=uname)
            assert run2.status == "RETRY_PENDING"
            run2.retries = dss.RETRY_MAX
            failed = {"error": "HTTP 503", "transient": True}
            await dss._finish_failed(db, run2, failed, 0)
            assert run2.status == "FAILED" and run2.next_retry_at is None
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_int151_inbound_source_down_is_retried_and_the_real_run_follows(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import httpx
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from sqlalchemy import select, update
    from app.core import provider_http
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    src, state = FastAPI(), {"up": False}

    @src.get("/rows")
    async def rows():
        if not state["up"]:
            return JSONResponse({"error": "down"}, status_code=503)
        return {"rows": [{"Code": f"G3I{s}-1", "Name": "Back Online"}]}
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    provider_http.set_test_transport(httpx.ASGITransport(app=src))
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3in", ("sales.edit",))
        sync = SyncDefinition(name=f"G3 in-out {s}", direction="IN", source_kind="HTTP_JSON", source_url="http://src.test/rows", target="customers",
                              key_field="code", every_minutes=15, created_by=uname, history=[], next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                              mapping=[{"target": "code", "source": "Code"}, {"target": "name", "source": "Name"}])
        db.add(sync)
        await db.commit()
        sid = sync.id
        try:
            await dss.tick(db)
            runs = (await db.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalars().all()
            assert [r.status for r in runs] == ["RETRY_PENDING"] and "not reachable" in runs[0].errors[0]["error"]
            assert (await db.execute(select(Customer).where(Customer.code == f"G3I{s}-1"))).first() is None
            state["up"] = True                                    # the source is back
            await db.execute(update(SyncRun).where(SyncRun.id == runs[0].id).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            await dss.tick(db)
            runs = {r.status: r for r in (await db.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalars().all()}
            assert set(runs) == {"CANCELLED", "SUCCESS"} and runs["SUCCESS"].trigger == "SCHEDULED" and runs["SUCCESS"].counts["create"] == 1
            assert "retried successfully" in runs["CANCELLED"].errors[-1]["error"]
            assert (await db.execute(select(Customer).where(Customer.code == f"G3I{s}-1"))).scalar_one().name == "Back Online"
        finally:
            provider_http.set_test_transport(None)


# ── block flush with per-row fallback (INT-146 performance path) ───────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_block_flush_failure_falls_back_to_exact_per_row_errors():
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncState
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    mapping = [{"target": "code", "source": "Code"}, {"target": "name", "source": "Name"}, {"target": "city", "source": "City"}]
    lines = [f"G3Z{s}-{i},Outlet {i},Nairobi" for i in range(1, 6)] + [f"G3Z{s}-6,Too Far,{'X' * 150}"] + [f"G3Z{s}-1,Outlet 1 renamed,Nairobi"]
    csv = "Code,Name,City\n" + "\n".join(lines) + "\n"
    async with AsyncSessionLocal() as db:
        sync = await _mk_sync(db, f"G3 block {s}", mapping=mapping)
        run = await dss.run_in(db, sync, dss.parse_upload(csv, "csv"), dry_run=False, user="t")
        await db.commit()
        # row 6 does not fit city(100): the block flush fails, the block is redone row by row, only row 6 is an error;
        # the duplicate of key 1 later in the same file updates the record created earlier in the file
        assert run.status == "PARTIAL_SUCCESS" and run.counts["create"] == 5 and run.counts["update"] == 1 and run.counts["error"] == 1
        assert run.errors[0]["row"] == 6 and run.warnings == []
        names = {c.code: c.name for c in (await db.execute(select(Customer).where(Customer.code.like(f"G3Z{s}-%")))).scalars()}
        assert len(names) == 5 and names[f"G3Z{s}-1"] == "Outlet 1 renamed" and f"G3Z{s}-6" not in names
        keys = set((await db.execute(select(SyncState.key).where(SyncState.sync_id == sync.id))).scalars())
        assert keys == {f"G3Z{s}-{i}" for i in range(1, 7)} - {f"G3Z{s}-6"} or keys == {f"G3Z{s}-{i}" for i in range(1, 6)}
        assert len([b for b in run.before if b["action"] == "create"]) == 5
        out = await dss.rollback(db, run, "t")
        await db.commit()
        assert out["removed"] + out["skipped_count"] == 5


# ── M60 post-remediation audit INT-R001..R006: acknowledgement, crash recovery, one run per sync, destination ─────────

def test_r001_202_without_a_count_confirms_nothing():
    class R:
        def __init__(self, b, code=200): self._b, self.status_code = b, code
        def json(self):
            if isinstance(self._b, Exception): raise self._b
            return self._b
    assert dss._ack_count(R({}, 202), 5) == 0 and dss._ack_count(R(ValueError(), 202), 5) == 0
    assert dss._ack_count(R({"acknowledged": 5}, 202), 5) == 5 and dss._ack_count(R({}, 200), 5) == 5


async def _wm_of(db, sid):
    from sqlalchemy import select
    from app.models.data_sync import SyncDefinition
    row = (await db.execute(select(SyncDefinition.watermark, SyncDefinition.watermark_id).where(SyncDefinition.id == sid))).one()
    return row[0], row[1]


@DB
@pytest.mark.asyncio
async def test_r001_partly_acknowledged_chunk_quarantines_the_run_and_holds_the_cursor(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "partial_ack", monkeypatch, n_rows=5, chunk=2)
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
        finally:
            provider_http.set_test_transport(None)
        assert run.status == "QUARANTINED" and run.finished_at and run.next_retry_at is None
        assert [c["n"] for c in run.chunks] == [1, 2]                            # chunk 3 is never sent
        assert run.counts["delivered"] == 4 and run.counts["acknowledged"] == 3 and run.counts["sent"] == 4   # INT-R006
        assert "confirmed 1 of 2 rows of chunk 2" in run.errors[0]["error"]
        payload = await dss.load_input(db, run)
        provider_http.set_test_transport(None)
        again = await dss.run_out(db, sync, dry_run=True, user="t")             # the next run starts after chunk 1, not after 2
        assert [x["id"] for x in await dss.load_input(db, again)] == [x["id"] for x in payload[2:]]
        await db.rollback()


@DB
@pytest.mark.asyncio
async def test_r001_http_202_without_a_count_is_not_an_acknowledgement(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "accepted_202", monkeypatch, n_rows=3, chunk=5)
        sid, before = sync.id, await _wm_of(db, sync.id)
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
        finally:
            provider_http.set_test_transport(None)
        assert run.status == "QUARANTINED" and run.counts["acknowledged"] == 0 and run.counts["delivered"] == 3
        assert "HTTP 202" in run.errors[0]["error"]
        assert await _wm_of(db, sid) == before


@DB
@pytest.mark.asyncio
async def test_r002_worker_crash_mid_run_leaves_a_committed_run_that_resumes_under_the_same_keys(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select, update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    real = dss._post_chunk
    calls = {"n": 0}

    async def crash_after_second(url, headers, rows, attempts, budget):
        res = await real(url, headers, rows, attempts, budget)
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("worker killed after the target processed chunk 2")     # the response is lost with the worker
        return res
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3r2", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "ok", monkeypatch, n_rows=5, chunk=2)
        sync.created_by, sync.active = uname, True
        sid = sync.id
        await db.commit()
        monkeypatch.setattr(dss, "_post_chunk", crash_after_second)
        try:
            with pytest.raises(RuntimeError):
                await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.rollback()
            monkeypatch.setattr(dss, "_post_chunk", real)
            # a fresh session (another process) sees the run, its batch id and the checkpoint of chunk 1
            async with AsyncSessionLocal() as other:
                run = (await other.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalar_one()
                assert run.status == "RUNNING" and run.batch_id and run.next_retry_at is not None
                assert [(c["n"], c["ok"]) for c in run.chunks] == [(1, True)]
                rid, batch = run.id, run.batch_id
                lease = (await other.execute(select(SyncDefinition.lease_token).where(SyncDefinition.id == sid))).scalar_one()
                assert lease is None                                              # the failed run released its lease
                # no second run while the first still has undelivered chunks (it would send them under a new batch)
                with pytest.raises(dss.SyncError) as e:
                    await dss.run_out(other, await other.get(SyncDefinition, sid), dry_run=False, user=uname)
                assert e.value.status == 409
                await other.rollback()
            # the checkpoint marker expires: the abandoned run is resumed, chunk 2 again under the same key, then chunk 3
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            assert await dss.resume_pending(db) == 1
            r = await db.get(SyncRun, rid)
            await db.refresh(r)
            assert r.status == "SUCCESS" and r.batch_id == batch
            keys = [k for k, _b in app.state.st["calls"]]
            assert keys == [f"{batch}:1", f"{batch}:2", f"{batch}:2", f"{batch}:3"]
            mine = [x["id"] for x in app.state.st["applied_rows"] if x["id"].startswith(f"G3O{s}-")]
            assert len(mine) == 5 == len(set(mine))                              # each row applied once at the target
            assert (await _wm_of(db, sid))[1] == r.end_cursor[1]                 # cursor moved to the end of the payload
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_r001_crash_after_a_partly_acknowledged_chunk_never_resumes_past_it(monkeypatch):
    """Re-score of the R001 fix: the worker dies after the partly acknowledged chunk 2 was checkpointed but before the run was
    finished. The committed run must already be QUARANTINED; a resume (also of a run saved RUNNING by older code) must not skip
    chunk 2, send chunk 3 and move the cursor to the end (the unconfirmed row would be lost)."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select, update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncRun
    s = uuid.uuid4().hex[:4].upper()

    async def killed(*a, **k):
        raise RuntimeError("worker killed after the checkpoint of chunk 2")
    async with AsyncSessionLocal() as db:
        _uid, uname, _ = await _real_user(db, "g3r1c", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "partial_ack", monkeypatch, n_rows=5, chunk=2)
        sync.created_by, sync.active = uname, True
        sid = sync.id
        await db.commit()
        monkeypatch.setattr(dss, "_finish_failed", killed)
        try:
            with pytest.raises(RuntimeError):
                await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.rollback()
            async with AsyncSessionLocal() as other:
                run = (await other.execute(select(SyncRun).where(SyncRun.sync_id == sid))).scalar_one()
                assert (run.status, run.next_retry_at) == ("QUARANTINED", None), (run.status, run.next_retry_at)
                assert [(c["n"], c["ok"], c["ack"]) for c in run.chunks] == [(1, True, 2), (2, True, 1)]
                rid, batch, end = run.id, run.batch_id, run.end_cursor
            assert await dss.resume_pending(db) == 0
            # a run committed RUNNING with that chunk (older code) is quarantined on resume, never continued
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(
                status="RUNNING", finished_at=None, next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            await dss.resume_pending(db)
            r = await db.get(SyncRun, rid)
            await db.refresh(r)
            assert r.status == "QUARANTINED" and r.next_retry_at is None and "1 of 2 rows of chunk 2" in r.errors[0]["error"]
            assert [k for k, _b in app.state.st["calls"]] == [f"{batch}:1", f"{batch}:2"]     # chunk 3 never sent
            assert (await _wm_of(db, sid))[1] != end[1]                                        # cursor not moved to the end
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_r003_a_second_run_of_the_same_sync_is_refused_while_one_holds_the_lease(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "ok", monkeypatch, n_rows=2, chunk=5)
        sid = sync.id
        tok = await dss.acquire_sync_lease(sid)                                  # e.g. a scheduled or webhook run is in progress
        try:
            for go in (lambda: dss.run_out(db, sync, dry_run=False, user="t"),
                       lambda: dss.replay_out(db, sync, sync, user="t"),
                       lambda: dss.run_in(db, sync, [], dry_run=False, user="t")):
                with pytest.raises(dss.SyncError) as e:
                    await go()
                assert e.value.status == 409 and "already running" in str(e.value)
                await db.rollback()
            with pytest.raises(dss.SyncError):
                await dss.acquire_sync_lease(sid)
            assert app.state.st["calls"] == []
            dry = await dss.run_out(db, sync, dry_run=True, user="t")             # a dry run sends nothing and needs no lease
            assert dry.dry_run
            await db.rollback()
            await dss.release_sync_lease(db, sid, tok)
            await db.commit()
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            assert run.status == "SUCCESS"
            assert (await db.get(SyncDefinition, sid)).lease_token is None        # released with the run's results
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_r004_resume_skips_a_sync_whose_lease_is_held_and_a_lost_lease_stops_delivery(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3r4", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "toggle", monkeypatch, n_rows=4, chunk=2)
        sync.created_by, sync.active = uname, True
        sid = sync.id
        await db.commit()
        try:
            app.state.st["down"] = True
            run = await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.commit()
            rid = run.id
            assert run.status == "RETRY_PENDING"
            app.state.st["down"] = False
            app.state.st["calls"].clear()
            # another worker holds the sync: the resume does not run beside it, the run stays pending and is retried shortly
            tok = await dss.acquire_sync_lease(sid)
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            assert await dss.resume_pending(db) == 0
            r = await db.get(SyncRun, rid)
            await db.refresh(r)
            assert r.status == "RETRY_PENDING" and r.next_retry_at <= datetime.now(timezone.utc) + timedelta(minutes=2)
            assert app.state.st["calls"] == []
            await dss.release_sync_lease(db, sid, tok)
            await db.commit()
            # fencing: the lease is taken from the run after chunk 1, so chunk 2 is not sent
            real = dss._post_chunk

            async def steal_after_first(url, headers, rows, attempts, budget):
                res = await real(url, headers, rows, attempts, budget)
                async with AsyncSessionLocal() as thief:
                    await thief.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(lease_token=str(uuid.uuid4())))
                    await thief.commit()
                return res
            monkeypatch.setattr(dss, "_post_chunk", steal_after_first)
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            await dss.resume_pending(db)
            await db.refresh(r)
            assert [k for k, _b in app.state.st["calls"]] == [f"{r.batch_id}:1"]
            assert r.status in ("RUNNING", "RETRY_PENDING") and r.finished_at is None      # left for the lease holder
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_r005_resume_never_delivers_to_a_changed_destination(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        uid, uname, _ = await _real_user(db, "g3r5", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "toggle", monkeypatch, n_rows=2, chunk=5)
        sync.created_by, sync.active = uname, True
        sid = sync.id
        await db.commit()
        try:
            app.state.st["down"] = True
            run = await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.commit()
            rid = run.id
            assert run.status == "RETRY_PENDING" and run.mapping_snapshot["target_fp"]
            app.state.st["down"] = False
            app.state.st["calls"].clear()
            await db.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(source_url="http://other.test/inbox"))
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            await dss.resume_pending(db)
            r = await db.get(SyncRun, rid)
            await db.refresh(r)
            assert r.status == "QUARANTINED" and "destination address or token changed" in r.errors[0]["error"]
            assert app.state.st["calls"] == []
        finally:
            provider_http.set_test_transport(None)


# ── M60.S05 third integrator audit: INT-N001..N006 ─────────────────────────────────────────────────────────────

def test_n006_a_202_receipt_or_an_unreadable_acknowledgement_confirms_nothing():
    class R:
        def __init__(self, b, code=200): self._b, self.status_code = b, code
        def json(self): return self._b
    assert dss._ack_count(R({"accepted": True}, 202), 5) == 0          # a receipt for later processing, not applied rows
    assert dss._ack_count(R({"acknowledged": True}, 202), 5) == 0
    assert dss._ack_count(R({"acknowledged": "5"}), 5) == 0             # a count we cannot read is not a full confirmation
    assert dss._ack_count(R({"ack": None}), 5) == 0 and dss._ack_count(R({"accepted": [1]}), 5) == 0
    assert dss._ack_count(R({"ack": True}), 5) == 5 and dss._ack_count(R({"acknowledged": 4}, 202), 5) == 4


async def _chunk_ends(db, rid):
    from app.models.data_sync import SyncRun
    r = await db.get(SyncRun, rid)
    await db.refresh(r)
    return r.mapping_snapshot["chunk_ends"]


@DB
@pytest.mark.asyncio
async def test_n001_a_quarantined_run_blocks_new_manual_scheduled_and_replayed_runs_until_resolved(monkeypatch):
    from types import SimpleNamespace as NS
    from sqlalchemy import select
    from app.api.v1.endpoints import data_sync as api
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.data_sync import SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        admin = await _su(db)
        _uid, uname, _ = await _real_user(db, "g3n1", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "accepted_202", monkeypatch, n_rows=3, chunk=5)
        sync.created_by, sync.active, sync.every_minutes, sync.next_run_at = uname, True, 5, None
        sid = sync.id
        await db.commit()
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            rid = run.id
            assert run.status == "QUARANTINED" and len(app.state.st["calls"]) == 1
            with pytest.raises(dss.SyncError) as e:                              # manual run
                await dss.run_out(db, sync, dry_run=False, user="t")
            assert e.value.status == 409 and "quarantined" in str(e.value)
            await db.rollback()
            assert not [x for x in await dss.claim_due(db) if x[0].id == sid]   # scheduler
            with pytest.raises(dss.SyncError) as e:                              # replay of the quarantined run itself
                await dss.replay_out(db, sync, run, user="t")
            assert e.value.status == 409
            await db.rollback()
            assert len(app.state.st["calls"]) == 1 and len(app.state.st["applied_rows"]) == 3
            # resolving is a CRM administrator's audited decision
            plain = NS(is_superuser=False, id=_uid, username=uname, roles=[], access_scopes=[])
            with pytest.raises(HTTPException) as he:
                await api.resolve(rid, api.QuarantineResolveIn(delivered=True, note="checked"), db, plain)
            assert he.value.status_code == 403
            out = await api.resolve(rid, api.QuarantineResolveIn(delivered=True, note="POVU target shows all 3 rows"), db, admin)
            assert out["status"] == "CANCELLED"
            ends = await _chunk_ends(db, rid)
            assert await _wm_of(db, sid) == (__import__("datetime").datetime.fromisoformat(ends[0][0]), ends[0][1])
            assert (await db.execute(select(AuditLog).where(AuditLog.target_id == str(rid),
                                                            AuditLog.event_type == "DATA_SYNC_QUARANTINE_RESOLVED"))).scalars().first()
            # the destination holds the rows: the next run sends nothing again
            app.state.st["calls"].clear()
            again = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            assert again.status == "SUCCESS" and app.state.st["calls"] == []
            assert (await db.execute(select(SyncRun.status).where(SyncRun.id == rid))).scalar_one() == "CANCELLED"
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_n001_resolved_as_not_delivered_the_next_run_starts_at_the_unconfirmed_chunk(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "partial_ack", monkeypatch, n_rows=5, chunk=2)
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            payload = await dss.load_input(db, run)
            assert run.status == "QUARANTINED"
            await dss.resolve_quarantine(db, run, delivered=False)
            await db.commit()
            assert run.status == "CANCELLED"
            nxt = await dss.run_out(db, sync, dry_run=True, user="t")
            assert [x["id"] for x in await dss.load_input(db, nxt)] == [x["id"] for x in payload[2:]]
            await db.rollback()
            await db.refresh(run)
            with pytest.raises(dss.SyncError):                                   # only a quarantined run can be resolved
                await dss.resolve_quarantine(db, run, delivered=True)
            await db.rollback()
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_n001_a_chunk_left_unanswered_after_the_last_try_is_quarantined_not_resent_under_a_new_batch(monkeypatch):
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    s = uuid.uuid4().hex[:4].upper()
    monkeypatch.setattr(dss, "RETRY_MAX", 0)                                     # retries used up
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "drop_2", monkeypatch, n_rows=5, chunk=2)
        sid = sync.id
        try:
            run = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            assert run.status == "QUARANTINED" and "may have been applied" in run.errors[0]["error"], (run.status, run.errors)
            ends = await _chunk_ends(db, run.id)
            assert (await _wm_of(db, sid))[1] == ends[0][1]                       # past chunk 1 only
            with pytest.raises(dss.SyncError) as e:
                await dss.run_out(db, sync, dry_run=False, user="t")
            assert e.value.status == 409
            await db.rollback()
            mine = [x["id"] for x in app.state.st["applied_rows"]]
            assert len(mine) == 4 == len(set(mine))                               # chunk 2 applied once, never again
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_n001_a_resume_that_ends_failed_keeps_the_cursor_past_the_chunks_it_delivered(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        _uid, uname, _ = await _real_user(db, "g3n1r", ("sales.view_all",))
        app, sync, _w = await _out_sync(db, s, "toggle", monkeypatch, n_rows=6, chunk=2)
        sync.created_by, sync.active = uname, True
        sid = sync.id
        await db.commit()
        try:
            app.state.st["down_n"] = 2
            run = await dss.run_out(db, sync, dry_run=False, user=uname)
            await db.commit()
            rid = run.id
            assert run.status == "RETRY_PENDING"
            app.state.st["down_n"] = 3                                            # chunk 2 now goes through, chunk 3 fails for good
            monkeypatch.setattr(dss, "RETRY_MAX", 1)
            await db.execute(update(SyncRun).where(SyncRun.id == rid).values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
            assert await dss.resume_pending(db) == 1
            r = await db.get(SyncRun, rid)
            await db.refresh(r)
            assert r.status == "PARTIAL_SUCCESS", r.status
            payload = await dss.load_input(db, r)
            nxt = await dss.run_out(db, await db.get(type(sync), sid), dry_run=True, user=uname)
            # chunks 1 and 2 are held by the target: the next run starts at chunk 3, it does not send chunk 2 again
            assert [x["id"] for x in await dss.load_input(db, nxt)] == [x["id"] for x in payload[4:]]
            await db.rollback()
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_n002_replay_refuses_open_runs_and_a_changed_destination_and_checks_the_payload_mapping(monkeypatch):
    from types import SimpleNamespace as NS
    from sqlalchemy import update
    from app.api.v1.endpoints import data_sync as api
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "toggle", monkeypatch, n_rows=2, chunk=5)
        sid = sync.id
        try:
            done = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            assert done.status == "SUCCESS"
            # the destination changed since: the old payload is not sent to the new one
            await db.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(source_url="http://other.test/inbox"))
            await db.commit()
            with pytest.raises(dss.SyncError) as e:
                await dss.replay_out(db, sync, done, user="t")
            assert e.value.status == 409 and "destination" in str(e.value)
            await db.rollback()
            await db.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(source_url="http://target.test/inbox"))
            await db.commit()
            # another run still has rows open at the destination: no replay beside it
            db.add(Customer(code=f"G3O{s}-9", name="POVU Outlet 9", currency="KES"))
            await db.commit()
            app.state.st["down"] = True
            pending = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            assert pending.status == "RETRY_PENDING"
            for src in (done, pending):
                with pytest.raises(dss.SyncError) as e:
                    await dss.replay_out(db, sync, src, user="t")
                assert e.value.status == 409
                await db.rollback()
            assert len(app.state.st["applied_rows"]) == 2
            await db.refresh(done)
            await db.refresh(pending)
            # INT-N002c: the right to replay is checked against the mapping that built the payload
            await db.execute(update(SyncRun).where(SyncRun.id == pending.id).values(status="FAILED", next_retry_at=None))
            await db.execute(update(SyncRun).where(SyncRun.id == done.id).values(mapping_snapshot={
                **done.mapping_snapshot, "mapping": [*done.mapping_snapshot["mapping"], {"target": "credit_limit", "source": "limit"}]}))
            await db.commit()
            viewer = NS(is_superuser=False, roles=[NS(name="r", is_active=True, access_scopes=[],
                                                      permissions=[NS(code="sales.view_all", is_active=True)])], access_scopes=[])
            with pytest.raises(HTTPException) as he:
                await api.replay(done.id, db, viewer)
            assert he.value.status_code == 403 and "credit_limit" in he.value.detail
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_n003_a_worker_that_lost_its_lease_keeps_none_of_its_results(monkeypatch):
    from sqlalchemy import select, update
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition, SyncRun
    s = uuid.uuid4().hex[:4].upper()
    thief = str(uuid.uuid4())
    async with AsyncSessionLocal() as db:
        _uid, uname, _ = await _real_user(db, "g3n3", ("sales.view_all",))
        sync = SyncDefinition(name=f"G3 n3 {s}", direction="OUT", source_kind="HTTP_JSON", source_url="http://target.test/inbox",
                              target="customers", key_field="code", history=[], created_by=uname, active=True, every_minutes=5,
                              mapping=[{"target": "code", "source": "id"}])
        db.add(sync)
        await db.commit()
        sid = sync.id
        tok = await dss.acquire_sync_lease(sid)
        await db.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(lease_token=thief))
        await db.commit()
        with pytest.raises(dss.LeaseLost):
            await dss.release_sync_lease(db, sid, tok)
        await db.rollback()

        async def slow_run(db_, s_, **kw):                         # the run outlives its lease; another worker takes the sync
            if s_.id != sid:                                      # another test's sync that happens to be due
                return
            db_.add(SyncRun(sync_id=s_.id, version=s_.version, trigger="SCHEDULED", status="SUCCESS", run_by="stale", counts={}))
            async with AsyncSessionLocal() as other:
                await other.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(lease_token=thief))
                await other.commit()
        monkeypatch.setattr(dss, "run_out", slow_run)
        await db.execute(update(SyncDefinition).where(SyncDefinition.id == sid).values(lease_token=None, lease_expires_at=None,
                                                                                      next_run_at=None))
        await db.commit()
        await dss.tick(db)
        await db.commit()
        assert (await db.execute(select(SyncRun).where(SyncRun.sync_id == sid, SyncRun.run_by == "stale"))).first() is None
        assert (await db.execute(select(SyncDefinition.lease_token).where(SyncDefinition.id == sid))).scalar_one() == thief


@DB
@pytest.mark.asyncio
async def test_n004_rollback_holds_the_lease_refuses_outbound_runs_and_leaves_edited_deactivations(monkeypatch):
    from sqlalchemy import select
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncDefinition
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:4].upper()
    hdr = "Code,Name,Limit\n"
    async with AsyncSessionLocal() as db:
        sync = SyncDefinition(name=f"G3 n4 {s}", source_kind="UPLOAD", target="customers", key_field="code", mapping=MAP,
                              conflict_rule="source_wins", delete_mode="deactivate", history=[])
        db.add(sync)
        await db.commit()
        sid = sync.id
        await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3N{s}-1,Outlet One,100\nG3N{s}-2,Outlet Two,200\n", "csv"),
                         dry_run=False, user="t")
        await db.commit()
        r2 = await dss.run_in(db, sync, dss.parse_upload(hdr + f"G3N{s}-1,Outlet One,100\n", "csv"), dry_run=False, user="t")
        await db.commit()
        gone = (await db.execute(select(Customer).where(Customer.code == f"G3N{s}-2"))).scalar_one()
        assert r2.counts["delete"] == 1 and gone.is_active is False
        # a run of the same sync is in progress: the rollback waits for it instead of running beside it
        tok = await dss.acquire_sync_lease(sid)
        with pytest.raises(dss.SyncError) as e:
            await dss.rollback(db, r2, "t")
        assert e.value.status == 409 and "already running" in str(e.value)
        await db.rollback()
        await dss.release_sync_lease(db, sid, tok)
        await db.commit()
        await db.refresh(r2)
        await db.refresh(gone)
        # someone edited the deactivated customer after the run: the rollback leaves it as it is
        gone.name = "Outlet Two (closed, POVU)"
        await db.commit()
        await db.refresh(gone)
        out = await dss.rollback(db, r2, "t")
        await db.commit()
        await db.refresh(gone)
        assert gone.is_active is False and out["restored"] == 0 and "edited after this run" in out["skipped"][0]["reason"]
        # an outbound run is not undone by the ERP
        app, osync, _w = await _out_sync(db, s, "ok", monkeypatch, n_rows=1, chunk=5)
        try:
            orun = await dss.run_out(db, osync, dry_run=False, user="t")
            await db.commit()
            with pytest.raises(dss.SyncError) as e:
                await dss.rollback(db, orun, "t")
            assert e.value.status == 409 and "outbound" in str(e.value)
        finally:
            provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_n005_an_outbound_payload_too_large_to_keep_is_not_sent_and_quarantined_runs_keep_their_input(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.core import provider_http
    from app.db.session import AsyncSessionLocal
    from app.models.data_sync import SyncRun
    s = uuid.uuid4().hex[:4].upper()
    async with AsyncSessionLocal() as db:
        app, sync, _w = await _out_sync(db, s, "accepted_202", monkeypatch, n_rows=3, chunk=5)
        try:
            q = await dss.run_out(db, sync, dry_run=False, user="t")
            await db.commit()
            assert q.status == "QUARANTINED"
            await db.execute(update(SyncRun).where(SyncRun.id == q.id).values(finished_at=datetime.now(timezone.utc) - timedelta(days=400)))
            await db.commit()
            await dss.purge_old_inputs(db, days=1)
            await db.commit()
            await db.refresh(q)
            assert len(await dss.load_input(db, q)) == 3                          # still there for the person resolving it
            await dss.resolve_quarantine(db, q, delivered=False)
            await db.commit()
            app.state.st["calls"].clear()
            monkeypatch.setattr(dss, "MAX_INPUT_KEEP", 1)
            monkeypatch.setattr(dss, "MAX_STORE_ROWS", 1)
            with pytest.raises(dss.SyncError) as e:
                await dss.run_out(db, sync, dry_run=False, user="t")
            assert e.value.status == 409 and "too large" in str(e.value)
            await db.rollback()
            assert app.state.st["calls"] == []
        finally:
            provider_http.set_test_transport(None)
