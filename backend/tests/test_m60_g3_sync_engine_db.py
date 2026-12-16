"""M60 group G3 sync engine reliability (needs M60_DB=1, disposable PostgreSQL). Synthetic POVU data only.

INT-148 (INT-004/012): inbound full snapshot keeps rows that fail validation as 'seen' and skips deactivation for that run.
"""
import os
import uuid

import httpx
import pytest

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
        if mode == "down":
            return JSONResponse({"error": "down"}, status_code=500)
        if mode == "throttle" and len(st["calls"]) == 1:
            return JSONResponse({"error": "slow down"}, status_code=429, headers={"Retry-After": "2"})
        body = await request.json()
        if key not in st["processed"]:
            st["applied_rows"].extend(body["rows"])
            st["processed"][key] = {"acknowledged": len(body["rows"])}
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
        assert run.status == "FAILED" and run.counts["attempted"] == 2          # first chunk only, then stop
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
            assert r1.status in ("SUCCESS", "PARTIAL_SUCCESS") and r1.run_by == owner_name and r1.trigger == "SCHEDULE"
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
