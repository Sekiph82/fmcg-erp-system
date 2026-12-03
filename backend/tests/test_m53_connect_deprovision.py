"""M53.S01.T003 CONNECT offboarding reconciler against a fake Synapse admin API (needs ECO_DB=1, a disposable PostgreSQL).
Synthetic POVU data only."""
import os
from urllib.parse import unquote
from uuid import uuid4

import httpx
import pytest

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ISS = "http://localhost:8180/realms/povu"


def _fake_synapse(accounts: dict, calls: list, fail: bool = False):
    def handle(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path, req.headers.get("authorization")))
        if fail:
            return httpx.Response(500, json={"errcode": "M_UNKNOWN"})
        parts = req.url.path.split("/")
        if req.method == "GET" and "/auth_providers/oidc-povu/users/" in req.url.path:
            sub = unquote(parts[-1])
            return httpx.Response(200, json={"user_id": accounts[sub]}) if sub in accounts else httpx.Response(404, json={"errcode": "M_NOT_FOUND"})
        if req.method == "POST" and "/_synapse/admin/v1/deactivate/" in req.url.path:
            return httpx.Response(200, json={"id_server_unbind_result": "success"})
        return httpx.Response(400)
    return httpx.MockTransport(handle)


@pytest.fixture
def connect(monkeypatch):
    from app.core import provider_http
    from app.core.config import settings
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://127.0.0.1:8009")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "test-admin-token")
    yield lambda t: provider_http.set_test_transport(t)
    provider_http.set_test_transport(None)


@DB
@pytest.mark.asyncio
async def test_deactivated_erp_users_lose_connect_once_and_active_users_keep_it(connect):
    from app.db.session import AsyncSessionLocal, engine
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    from app.services.connect_directory import deprovision_pending, matrix_id

    s = uuid4().hex[:8]
    subs = {k: f"{k}-{uuid4()}" for k in ("active", "left", "never")}
    accounts = {subs["active"]: f"@povu-depot-{s}:connect.povu-demo.test", subs["left"]: f"@povu-sales-{s}:connect.povu-demo.test"}
    try:
        async with AsyncSessionLocal() as db:
            for k, active in (("active", True), ("left", False), ("never", False)):
                u = User(email=f"{k}-{s}@povu-demo.example.com", username=f"{k}{s}", full_name=f"POVU {k}", hashed_password="x", is_active=active)
                db.add(u)
                await db.flush()
                db.add(IdentityLink(user_id=u.id, issuer=ISS, subject=subs[k]))
            await db.commit()

        calls = []
        connect(_fake_synapse(accounts, calls))
        assert await matrix_id(subs["active"]) == accounts[subs["active"]]
        assert await matrix_id("nobody") is None

        # Synapse down: nothing is marked, so the next pass tries again
        connect(_fake_synapse(accounts, [], fail=True))
        async with AsyncSessionLocal() as db:
            with pytest.raises(httpx.HTTPStatusError):
                await deprovision_pending(db)
            await db.rollback()

        calls.clear()
        connect(_fake_synapse(accounts, calls))
        async with AsyncSessionLocal() as db:
            done = await deprovision_pending(db)
            await db.commit()
        mine = [d for d in done if s in d]
        assert mine == [accounts[subs["left"]]]                       # only the deactivated user with a CONNECT account
        posts = [c for c in calls if c[0] == "POST"]
        assert [unquote(p[1].rsplit("/", 1)[-1]) for p in posts if s in unquote(p[1])] == [accounts[subs["left"]]]
        assert all(c[2] == "Bearer test-admin-token" for c in calls)
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select
            marks = {l.subject: l.connect_deprovisioned_at for l in (await db.execute(
                select(IdentityLink).where(IdentityLink.subject.in_(list(subs.values()))))).scalars()}
        assert marks[subs["active"]] is None and marks[subs["left"]] and marks[subs["never"]]

        calls.clear()
        async with AsyncSessionLocal() as db:                         # second pass: nothing left for these users
            done = await deprovision_pending(db)
            await db.commit()
        assert not [d for d in done if s in d] and not [c for c in calls if s in unquote(c[1])]
    finally:
        await engine.dispose()


def test_not_configured_means_the_loop_stays_idle(monkeypatch):
    from app.core.config import settings
    from app.services import connect_directory
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "")
    assert connect_directory.configured() is False
