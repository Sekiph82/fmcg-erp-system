"""Third integrator audit INT-N010, owner decision 2026-12-21 (option A), contract 1.9.0 (needs ECO_DB=1).

A service account becomes strict once it acknowledges with a cursor or confirms a snapshot complete. A strict account:
  * cannot acknowledge without a cursor: a delayed sequence-only ack from before a restore is refused even when the new feed has
    already handed that sequence;
  * is handed a snapshot only by POST /sync/snapshots/{id}/complete, not by the manifest.
An account that never did either (a 1.8.0 client) keeps the old behaviour. Mock IdP, synthetic POVU data."""
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from tests.m60_g2_support import DB, make_user, mock_idp, seed, token  # noqa: F401
from tests.test_m60_g2_feed_db import ACK, SNAP, _drain, _price, _set_price


def _client():
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60)


async def _strict(client_id):
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import ServiceAccount
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(ServiceAccount.ack_strict).where(ServiceAccount.client_id == client_id))).scalar_one()


async def _bump():
    from app.core.deps import get_current_user
    from app.main import app
    admin = SimpleNamespace(id=await make_user(superuser=True), username="admin", email="a@povu.example", full_name="admin",
                            is_superuser=True, is_active=True, access_scopes=[], roles=[])
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        async with _client() as c:
            assert (await c.post("/api/v1/identity/sync-epoch/bump")).status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@DB
@pytest.mark.asyncio
async def test_a_1_8_client_without_cursors_keeps_working_unchanged():
    env = await seed()
    pid = await _price()
    await _set_price(pid, 201)
    async with _client() as c:
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        # the manifest hands the snapshot (old behaviour): a sequence-only ack up to as_of is accepted
        r = await c.post(ACK, json={"sequence": snap["as_of_sequence"]}, headers=env["hdr"])
        assert r.status_code == 200, r.text
        _events, _cursor, head = await _drain(c, env["hdr"], snap["resume_cursor"])
        r = await c.post(ACK, json={"sequence": head}, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["acked_sequence"] == head, r.text
    assert await _strict(f"packlab-{env['s']}") is False


@DB
@pytest.mark.asyncio
async def test_a_strict_client_refuses_a_delayed_sequence_only_ack_after_a_restore():
    """The audit scenario: restore, the client reads part of the new feed, then a sequence-only ack sent before the restore arrives.
    Its sequence is within what the new feed handed, so before N010 it was accepted."""
    env = await seed()
    pid = await _price()
    await _set_price(pid, 211)
    async with _client() as c:
        _events, cursor, head = await _drain(c, env["hdr"])
        r = await c.post(ACK, json={"sequence": head, "cursor": cursor}, headers=env["hdr"])   # a 1.9.0 client: ack with its cursor
        assert r.status_code == 200, r.text
        assert await _strict(f"packlab-{env['s']}") is True
        await _bump()                                                                          # restore
        for v in (212, 213):
            await _set_price(pid, v)
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        assert (await c.post(f"{SNAP}/{snap['snapshot_id']}/complete", headers=env["hdr"])).status_code == 200
        _events, cursor2, head2 = await _drain(c, env["hdr"], snap["resume_cursor"])
        late = min(head, head2)                                                                # within what the new feed handed
        r = await c.post(ACK, json={"sequence": late}, headers=env["hdr"])                     # delayed ack from before the restore
        assert r.status_code == 422 and "cursor" in r.json()["detail"], r.text
        r = await c.post(ACK, json={"sequence": head2, "cursor": cursor2}, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["acked_sequence"] == head2, r.text


@DB
@pytest.mark.asyncio
async def test_a_strict_client_is_handed_a_snapshot_only_when_it_confirms_it_complete():
    env = await seed()
    pid = await _price()
    await _set_price(pid, 221)
    async with _client() as c:
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        done = await c.post(f"{SNAP}/{snap['snapshot_id']}/complete", headers=env["hdr"])     # first complete: becomes strict
        assert done.status_code == 200 and done.json()["as_of_sequence"] == snap["as_of_sequence"], done.text
        assert done.json()["resume_cursor"] == snap["resume_cursor"]
        assert await _strict(f"packlab-{env['s']}") is True
        await _bump()                                                                          # positions cleared, still strict
        await _set_price(pid, 222)
        snap2 = (await c.post(SNAP, headers=env["hdr"])).json()
        # only the manifest so far (pages not loaded): nothing handed, the ack is refused
        r = await c.post(ACK, json={"sequence": snap2["as_of_sequence"], "cursor": snap2["resume_cursor"]}, headers=env["hdr"])
        assert r.status_code == 422 and "never read" in r.json()["detail"], r.text
        assert (await c.post(f"{SNAP}/{snap2['snapshot_id']}/complete", headers=env["hdr"])).status_code == 200
        r = await c.post(ACK, json={"sequence": snap2["as_of_sequence"], "cursor": snap2["resume_cursor"]}, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["acked_sequence"] == snap2["as_of_sequence"], r.text
        # a snapshot of the old epoch was closed by the restore; an unknown snapshot is 404
        r = await c.post(f"{SNAP}/{snap['snapshot_id']}/complete", headers=env["hdr"])
        assert r.status_code == 410 and r.json()["code"] == "cursor_expired", r.text
        r = await c.post(f"{SNAP}/{uuid4()}/complete", headers=env["hdr"])
        assert r.status_code == 404 and r.json()["code"] == "not_found", r.text
        # the endpoint needs feed.read
        no_scope = {"Authorization": f"Bearer {token(str(uuid4()), azp=f'packlab-{env['s']}', scope='commands.write')}"}
        assert (await c.post(f"{SNAP}/{snap2['snapshot_id']}/complete", headers=no_scope)).status_code == 403
