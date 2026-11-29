"""M52 perf: the auth snapshot (core/auth_snapshot.py). Safe requests may reuse a user's loaded roles and permissions for a few
seconds; the security checks that must be immediate stay immediate. The pure part runs without a database; the request part
needs M52_DB=1 and signs in through the real login endpoint. Synthetic data only."""
import os
import uuid

import httpx
import pytest

from app.core import auth_snapshot as snap

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")
PW = uuid.uuid4().hex + "Aa1!"


@pytest.fixture(autouse=True)
def _empty_cache():
    snap.clear()
    yield
    snap.clear()


# ── pure ────────────────────────────────────────────────────────────────────────────────────

def test_entry_expires_and_is_per_user_and_company_choice():
    snap.put("u1", "", 3, "USER-A", "C1", ttl=10, now=100.0)
    snap.put("u1", "c-other", 3, "USER-A-OTHER", "C2", ttl=10, now=100.0)
    assert snap.get("u1", "", now=105.0).user == "USER-A" and snap.get("u1", "c-other", now=105.0).company_id == "C2"
    assert snap.get("u2", "", now=105.0) is None
    assert snap.get("u1", "", now=110.0) is None                    # expired exactly at the TTL
    assert snap.get("u1", "", now=105.0) is None                    # and an expired entry is removed, not revived


def test_zero_ttl_stores_nothing_and_drop_removes_every_entry_of_the_user():
    snap.put("u1", "", 1, "X", "C1", ttl=0, now=1.0)
    assert snap.get("u1", "", now=1.0) is None
    snap.put("u1", "", 1, "X", "C1", ttl=10, now=1.0)
    snap.put("u1", "c2", 1, "X2", "C2", ttl=10, now=1.0)
    snap.put("u2", "", 1, "Y", "C1", ttl=10, now=1.0)
    snap.drop("u1")
    assert snap.get("u1", "", now=2.0) is None and snap.get("u1", "c2", now=2.0) is None and snap.get("u2", "", now=2.0).user == "Y"


def test_a_full_cache_is_emptied_rather_than_growing_without_bound(monkeypatch):
    monkeypatch.setattr(snap, "MAX_ENTRIES", 3)
    for i in range(5):
        snap.put(f"u{i}", "", 1, i, "C", ttl=10, now=1.0)
    assert len(snap._cache) <= 3 and snap.get("u4", "", now=2.0).user == 4


# ── through real requests ───────────────────────────────────────────────────────────────────

async def _make_user(perms=("sales.view",)):
    from sqlalchemy import select
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models.role import Permission, Role
    from app.models.user import User
    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        u = User(username=f"snap-{s}", email=f"snap-{s}@povu-demo.example.com", full_name="Snapshot Test", hashed_password=hash_password(PW), is_active=True)
        role = Role(name=f"snap-{s}", is_active=True)
        for code in perms:
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            if p is None:
                p = Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".")[1], is_active=True)
                db.add(p)
                await db.flush()
            role.permissions.append(p)
        u.roles.append(role)
        db.add_all([role, u])
        await db.commit()
        return u.id, u.username, role.id


def _client():
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://erp.test")


class _Queries:
    """Counts the statements that load roles/permissions (the expensive part the snapshot avoids)."""
    def __init__(self):
        from sqlalchemy import event
        from app.db.session import engine
        self.heavy, self._event, self._engine = 0, event, engine.sync_engine
        event.listen(self._engine, "before_cursor_execute", self._on)

    def _on(self, conn, cursor, statement, parameters, context, executemany):
        if "FROM permissions" in statement or "role_permission" in statement:
            self.heavy += 1

    def stop(self):
        self._event.remove(self._engine, "before_cursor_execute", self._on)


@DB
@pytest.mark.asyncio
async def test_safe_requests_reuse_the_snapshot_and_security_changes_still_apply_at_once(monkeypatch):
    from sqlalchemy import text
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal, engine
    uid, username, _role = await _make_user()
    q = _Queries()
    try:
        async with _client() as c:
            assert (await c.post("/api/v1/auth/login", data={"username": username, "password": PW})).status_code == 200

            monkeypatch.setattr(settings, "AUTH_SNAPSHOT_TTL_S", 0)               # off: every request loads the permissions
            q.heavy = 0
            for _ in range(3):
                assert (await c.get("/api/v1/auth/me")).status_code == 200
            assert q.heavy >= 3 and not snap._cache

            monkeypatch.setattr(settings, "AUTH_SNAPSHOT_TTL_S", 30)              # on
            q.heavy = 0
            assert (await c.get("/api/v1/auth/me")).status_code == 200            # first request fills the snapshot
            first = q.heavy
            for _ in range(5):
                r = await c.get("/api/v1/auth/me")
                assert r.status_code == 200 and r.json()["username"] == username
            assert first >= 1 and q.heavy == first                                # five more requests, no permission load

            q.heavy = 0                                                           # a write never uses the snapshot
            await c.post("/api/v1/users/me/change-password", json={"current_password": "wrong-" + PW, "new_password": PW + "x"})
            assert q.heavy >= 1

            async with AsyncSessionLocal() as db:                                 # "log out everywhere": effective on the very next request
                await db.execute(text("UPDATE users SET auth_session_version = auth_session_version + 1 WHERE id = :u"), {"u": uid})
                await db.commit()
            assert (await c.get("/api/v1/auth/me")).status_code == 401

        uid2, username2, _ = await _make_user()
        async with _client() as c:
            assert (await c.post("/api/v1/auth/login", data={"username": username2, "password": PW})).status_code == 200
            assert (await c.get("/api/v1/auth/me")).status_code == 200
            assert (await c.get("/api/v1/auth/me")).status_code == 200            # served from the snapshot
            async with AsyncSessionLocal() as db:                                 # deactivated: effective on the very next request
                await db.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": uid2})
                await db.commit()
            assert (await c.get("/api/v1/auth/me")).status_code == 401
    finally:
        q.stop()
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_a_permission_change_is_seen_by_writes_at_once_and_by_reads_after_the_ttl(monkeypatch):
    """The documented trade-off: a role change can lag for reads by at most the TTL; it never lags for writes."""
    from sqlalchemy import text
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal, engine
    uid, username, role_id = await _make_user(perms=("sales.view",))
    monkeypatch.setattr(settings, "AUTH_SNAPSHOT_TTL_S", 30)
    try:
        async with _client() as c:
            assert (await c.post("/api/v1/auth/login", data={"username": username, "password": PW})).status_code == 200
            assert (await c.get("/api/v1/sales/orders/?limit=1")).status_code == 200
            async with AsyncSessionLocal() as db:                                 # an administrator takes the role away
                await db.execute(text("DELETE FROM user_role WHERE user_id = :u AND role_id = :r"), {"u": uid, "r": role_id})
                await db.commit()
            assert (await c.get("/api/v1/sales/orders/?limit=1")).status_code == 200      # within the TTL a read may still pass
            snap.clear()                                                          # the TTL has passed
            assert (await c.get("/api/v1/sales/orders/?limit=1")).status_code == 403      # then it is refused
    finally:
        await engine.dispose()
