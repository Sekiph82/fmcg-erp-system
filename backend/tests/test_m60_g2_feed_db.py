"""M60 INT-023/024/025, INT-160/164: change-feed acknowledgement, background maintenance, snapshot-safe retention, restore epochs
(needs ECO_DB=1). Mock FormuLab/PackLab/IdP, synthetic POVU data."""
import base64
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from tests.m60_g2_support import DB, make_user, mock_idp, seed, token  # noqa: F401

FEED, ACK, SNAP = "/api/v1/sync/feed", "/api/v1/sync/feed/ack", "/api/v1/sync/snapshots"


async def _company():
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(Company).limit(1))).scalar_one().id


async def _price():
    from app.db.session import AsyncSessionLocal
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    s = uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        sup, mat = Supplier(code=f"SUP-{s}", name=f"POVU supplier {s}"), Material(code=f"RM-{s}", name=f"POVU raw {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([sup, mat])
        await db.flush()
        p = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=180, currency="KES")
        db.add(p)
        await db.commit()
        return p.id


async def _set_price(pid, value):
    from app.db.session import AsyncSessionLocal
    from app.models.procurement_suggestion import SupplierItemPrice
    async with AsyncSessionLocal() as db:
        (await db.get(SupplierItemPrice, pid)).unit_price = value
        await db.commit()


async def _drain(c, hdr, cursor=""):
    events = []
    while True:
        page = (await c.get(FEED, params={"cursor": cursor}, headers=hdr)).json()
        events += page["events"]
        cursor = page["next_cursor"]
        if not page["has_more"]:
            return events, cursor, page["high_watermark"]


@DB
@pytest.mark.asyncio
async def test_ack_drives_health_background_numbers_events_and_read_path_stays_correct_int023_024():
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.services.ecosystem_feed import maintain
    env = await seed()
    co = await _company()
    pid = await _price()
    admin = SimpleNamespace(id=await make_user(superuser=True), username="admin", email="a@povu.example", full_name="admin", is_superuser=True,
                            is_active=True, access_scopes=[], roles=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        # the background pass numbers and prunes without any client read
        async with AsyncSessionLocal() as db:
            high, _ = await maintain(db, co)
            await db.commit()
        async with AsyncSessionLocal() as db:
            from sqlalchemy import text
            assert (await db.execute(text("SELECT count(*) FROM sync_change_events WHERE company_id = :c AND sequence IS NULL"), {"c": co})).scalar() == 0
        # a change committed after the background pass is still seen by the very next read (the read path numbers it itself)
        await _set_price(pid, 181)
        events, cursor, head = await _drain(c, env["hdr"])
        assert any(e["record_id"] == str(pid) and e["version"] == 2 for e in events) and head > high - 1
        # sync health: reading is not applying; lag follows the acknowledged sequence
        app.dependency_overrides[get_current_user] = lambda: admin
        try:
            def acct(h):
                return next(a for a in h["accounts"] if a["client_id"] == f"packlab-{env['s']}")
            h = (await c.get("/api/v1/identity/sync-health")).json()
            a = acct(h)
            assert a["last_feed_sequence"] == head and a["acked_sequence"] is None and a["lag"] == head and a["read_lag"] == 0
            r = await c.post(ACK, json={"sequence": head + 5}, headers=env["hdr"])
            assert r.status_code == 422 and r.json()["code"] == "validation_failed"
            r = await c.post(ACK, json={"sequence": head - 1}, headers=env["hdr"])
            assert r.status_code == 200 and r.json()["acked_sequence"] == head - 1
            assert acct((await c.get("/api/v1/identity/sync-health")).json())["lag"] == 1
            r = await c.post(ACK, json={"sequence": 1}, headers=env["hdr"])          # never moves backwards
            assert r.json()["acked_sequence"] == head - 1
            r = await c.post(ACK, json={"sequence": head}, headers=env["hdr"])
            assert r.json() == {"acked_sequence": head, "high_watermark": head}
            assert acct((await c.get("/api/v1/identity/sync-health")).json())["lag"] == 0
            feed_only = {"Authorization": f"Bearer {token(str(uuid4()), azp=f'packlab-{env['s']}', scope='commands.write')}"}
            assert (await c.post(ACK, json={"sequence": 1}, headers=feed_only)).status_code == 403     # needs feed.read
        finally:
            app.dependency_overrides.pop(get_current_user, None)


@DB
@pytest.mark.asyncio
async def test_retention_keeps_what_an_open_snapshot_needs_and_restore_expires_old_cursors_int025_160_164():
    from sqlalchemy import text

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.services.ecosystem_feed import prune
    env = await seed()
    co = await _company()
    pid = await _price()
    admin = SimpleNamespace(id=await make_user(superuser=True), username="admin", email="a@povu.example", full_name="admin", is_superuser=True,
                            is_active=True, access_scopes=[], roles=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        events, cursor0, head0 = await _drain(c, env["hdr"])
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        sid = snap["snapshot_id"]

        async def snap_price():
            pages = (await c.get(f"{SNAP}/{sid}/supplier_price", headers=env["hdr"])).json()
            return {e["record_id"]: e for e in pages["events"]}.get(str(pid))
        before = await snap_price()
        assert before["data"]["unit_price"] == 180.0 and before["version"] == 1
        await _set_price(pid, 181)
        await _set_price(pid, 182)
        await _drain(c, env["hdr"], cursor0)
        # retention far in the past would delete the superseded versions - but the open snapshot is pinned
        async with AsyncSessionLocal() as db:
            n = await prune(db, co, retention_days=-1)
            await db.commit()
            left = (await db.execute(text("SELECT count(*) FROM sync_change_events WHERE record_id = :r"), {"r": pid})).scalar()
        # version 2 is read by no snapshot (it was superseded before the next one existed) and goes; version 1 is the snapshot's
        assert (await snap_price())["data"]["unit_price"] == 180.0 and left == 2 and n >= 1, (n, left)
        # once the snapshot has expired the superseded versions may go; the latest stays
        async with AsyncSessionLocal() as db:
            await db.execute(text("UPDATE sync_snapshots SET expires_at = now() - interval '1 hour' WHERE id = :i"), {"i": sid})
            await db.commit()
        async with AsyncSessionLocal() as db:
            await prune(db, co, retention_days=-1)
            await db.commit()
            rows = (await db.execute(text("SELECT version FROM sync_change_events WHERE record_id = :r ORDER BY sequence"), {"r": pid})).all()
        assert [r[0] for r in rows] == [3]
        assert (await c.get(f"{SNAP}/{sid}/supplier_price", headers=env["hdr"])).status_code == 410   # expired snapshot: take a new one
        # a client whose cursor points before the pruned events is cursor_expired -> snapshot -> resume (INT-164)
        r = await c.get(FEED, params={"cursor": cursor0}, headers=env["hdr"])
        assert r.status_code == 410 and r.json()["code"] == "cursor_expired"
        snap2 = (await c.post(SNAP, headers=env["hdr"])).json()
        r = await c.get(FEED, params={"cursor": snap2["resume_cursor"]}, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["events"] == []
        _, cur_ok, head = await _drain(c, env["hdr"], snap2["resume_cursor"])
        # restore: a cursor past the end of the feed (history lost) is cursor_expired
        forged = base64.urlsafe_b64encode(f"v1:{co}:{head + 50}".encode()).decode().rstrip("=")
        assert (await c.get(FEED, params={"cursor": forged}, headers=env["hdr"])).status_code == 410
        # restore with a divergent history behind the cursor: the operator bumps the epoch, every older cursor expires,
        # the snapshot resume cursor of the new epoch works
        app.dependency_overrides[get_current_user] = lambda: admin
        try:
            r = await c.post("/api/v1/identity/sync-epoch/bump")
            assert r.status_code == 200 and r.json()["epoch"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        for old in (cur_ok, snap2["resume_cursor"]):
            r = await c.get(FEED, params={"cursor": old}, headers=env["hdr"])
            assert r.status_code == 410 and r.json()["code"] == "cursor_expired"
        snap3 = (await c.post(SNAP, headers=env["hdr"])).json()
        r = await c.get(FEED, params={"cursor": snap3["resume_cursor"]}, headers=env["hdr"])
        assert r.status_code == 200
        await _set_price(pid, 183)
        events, cur_new, _ = await _drain(c, env["hdr"], snap3["resume_cursor"])
        assert [e["version"] for e in events if e["record_id"] == str(pid)] == [4]
        from app.services.ecosystem_contract import validate
        for e in events:
            validate("change_event", e)


@DB
@pytest.mark.asyncio
async def test_packlab_and_formulab_read_entities_exist_and_need_feed_read():
    """PackLab (bom, lot, stock_balance) and FormuLab (lot, stock_balance MATERIAL, bom, bom_line) read these feed entities."""
    from decimal import Decimal as D

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.bom import AdvancedBOM, AdvancedBOMLine
    from app.models.master import UnitOfMeasure
    from tests.m60_g2_support import add_material
    env = await seed()
    mat = await add_material(env, UnitOfMeasure.KG, "FEEDRM", cost=None, lots=("LOT-F",), qty=25)
    async with AsyncSessionLocal() as db:
        bom = AdvancedBOM(bom_code=f"BOM-{env['s']}", bom_name="POVU feed BOM", product_id=env["ids"]["prod"], base_qty=D(1), base_uom="PCS")
        db.add(bom)
        await db.flush()
        db.add(AdvancedBOMLine(bom_id=bom.id, line_no=1, item_id=mat[0], item_code=mat[1], required_qty=D(2), required_uom="KG"))
        await db.commit()
        bom_id = bom.id
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        sid = (await c.post(SNAP, headers=env["hdr"])).json()["snapshot_id"]

        async def entity(name):
            out, page = [], 1
            while True:
                evs = (await c.get(f"{SNAP}/{sid}/{name}", params={"page": page}, headers=env["hdr"])).json()["events"]
                out += evs
                if len(evs) < 500:
                    return out
                page += 1
        lots, boms, lines, balances = await entity("lot"), await entity("bom"), await entity("bom_line"), await entity("stock_balance")
        assert str(mat[2]["LOT-F"]) in {e["record_id"] for e in lots} and str(bom_id) in {e["record_id"] for e in boms}
        assert any(e["data"]["bom_id"] == str(bom_id) for e in lines)
        sb = [e for e in balances if e["data"].get("material_id") == str(mat[0])]
        assert sb and sb[0]["data"]["stock_type"] == "MATERIAL" and float(sb[0]["data"]["quantity_on_hand"]) == 25.0
        no_scope = {"Authorization": f"Bearer {token(str(uuid4()), azp=f'packlab-{env['s']}', scope='commands.write')}"}
        assert (await c.get(FEED, headers=no_scope)).status_code == 403
        assert (await c.post(SNAP, headers=no_scope)).status_code == 403


@DB
@pytest.mark.asyncio
async def test_r008_ack_is_bound_to_what_was_read_and_to_the_restore_epoch():
    """INT-R008: an ack of changes never handed to the account is refused; an ack carrying a cursor of an older epoch is 410; an
    epoch bump (restore) clears the account's read and acknowledged positions."""
    from app.core.deps import get_current_user
    from app.main import app
    env = await seed()
    pid = await _price()
    await _set_price(pid, 191)
    admin = SimpleNamespace(id=await make_user(superuser=True), username="admin", email="a@povu.example", full_name="admin", is_superuser=True,
                            is_active=True, access_scopes=[], roles=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        r = await c.post(ACK, json={"sequence": 1}, headers=env["hdr"])              # nothing read yet by this new account
        assert r.status_code == 422 and "never read" in r.json()["detail"], r.text
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        await _set_price(pid, 192)                                                    # one more change after the snapshot
        _events, cursor, head = await _drain(c, env["hdr"], snap["resume_cursor"])
        assert head > snap["as_of_sequence"]
        r = await c.post(ACK, json={"sequence": head, "cursor": snap["resume_cursor"]}, headers=env["hdr"])
        assert r.status_code == 422 and "past the given cursor" in r.json()["detail"]
        r = await c.post(ACK, json={"sequence": head, "cursor": cursor}, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["acked_sequence"] == head, r.text
        app.dependency_overrides[get_current_user] = lambda: admin
        try:
            assert (await c.post("/api/v1/identity/sync-epoch/bump")).status_code == 200
            acct = next(a for a in (await c.get("/api/v1/identity/sync-health")).json()["accounts"]
                        if a["client_id"] == f"packlab-{env['s']}")
            assert acct["acked_sequence"] is None and acct["last_feed_sequence"] is None
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        r = await c.post(ACK, json={"sequence": head, "cursor": cursor}, headers=env["hdr"])   # a late ack from before the restore
        assert r.status_code == 410 and r.json()["code"] == "cursor_expired", r.text
        r = await c.post(ACK, json={"sequence": head}, headers=env["hdr"])
        assert r.status_code == 422                                                   # nothing read in the new epoch yet
        snap2 = (await c.post(SNAP, headers=env["hdr"])).json()
        # INT-N010: this account acked with a cursor above, so it is strict: the snapshot is handed when it is confirmed complete
        assert (await c.post(f"{SNAP}/{snap2['snapshot_id']}/complete", headers=env["hdr"])).status_code == 200
        r = await c.post(ACK, json={"sequence": snap2["as_of_sequence"], "cursor": snap2["resume_cursor"]}, headers=env["hdr"])
        assert r.status_code == 200


@DB
@pytest.mark.asyncio
async def test_r009_feed_pages_use_the_pruned_watermark_not_a_count_and_still_expire_pruned_cursors():
    """INT-R009: no count(*) over the rest of the feed per page; a cursor before pruned events is still cursor_expired, a cursor
    after them is served."""
    from sqlalchemy import event

    from app.db.session import AsyncSessionLocal, engine
    from app.main import app
    from app.services.ecosystem_feed import prune, pruned_through
    env = await seed()
    co = await _company()
    pid = await _price()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        _e, before, _h = await _drain(c, env["hdr"], snap["resume_cursor"])
        await _set_price(pid, 201)
        await _set_price(pid, 202)                                                    # supersedes 201
        _e, mid, _h = await _drain(c, env["hdr"], before)
        async with AsyncSessionLocal() as db:
            assert await prune(db, co, retention_days=-1) >= 1
            top = await pruned_through(db, co)
            await db.commit()
        seen = []

        def spy(conn, cursor, statement, params, context, executemany):
            seen.append(statement)
        event.listen(engine.sync_engine, "before_cursor_execute", spy)
        try:
            r = await c.get(FEED, params={"cursor": mid}, headers=env["hdr"])
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", spy)
        assert r.status_code == 200, r.text
        assert not [s for s in seen if "count(*)" in s.lower() and "sync_change_events" in s], seen
        r = await c.get(FEED, params={"cursor": before}, headers=env["hdr"])
        assert top > 0 and r.status_code == 410 and r.json()["code"] == "cursor_expired"


@DB
@pytest.mark.asyncio
async def test_r022_a_restore_closes_open_snapshots_and_expired_snapshots_are_deleted():
    """INT-R022: a snapshot taken before a restore (epoch bump) still served pages of the lost history until it expired, and expired
    snapshot rows were never deleted. Now the bump closes the company's open snapshots (410: take a new one) and the background
    maintenance deletes snapshots that expired more than a day ago."""
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.services.ecosystem_feed import bump_epoch, maintain
    env = await seed()
    co = await _company()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        sid = (await c.post(SNAP, headers=env["hdr"])).json()["snapshot_id"]
        assert (await c.get(f"{SNAP}/{sid}/supplier_price", headers=env["hdr"])).status_code == 200
        async with AsyncSessionLocal() as db:
            await bump_epoch(db, "r022")
            await db.commit()
        r = await c.get(f"{SNAP}/{sid}/supplier_price", headers=env["hdr"])
        assert r.status_code == 410 and r.json()["code"] == "cursor_expired"
        fresh = (await c.post(SNAP, headers=env["hdr"])).json()["snapshot_id"]                  # one of the new epoch works
        assert (await c.get(f"{SNAP}/{fresh}/supplier_price", headers=env["hdr"])).status_code == 200
    async with AsyncSessionLocal() as db:
        await db.execute(text("UPDATE sync_snapshots SET expires_at = now() - interval '2 days' WHERE id = :i"), {"i": sid})
        await db.commit()
    async with AsyncSessionLocal() as db:
        await maintain(db, co)
        await db.commit()
        left = {str(r[0]) for r in (await db.execute(text("SELECT id FROM sync_snapshots WHERE id IN (:a, :b)"),
                                                     {"a": sid, "b": fresh})).all()}
    assert left == {fresh}                                         # the long-expired one is gone, the open one stays


@DB
@pytest.mark.asyncio
async def test_r022_prune_waits_for_a_snapshot_being_created_and_then_keeps_what_it_pins():
    """INT-R022: a snapshot row is invisible to other transactions until it commits. A prune running beside an uncommitted snapshot
    deleted an event that snapshot pins (its page then lost the record). Creation and pruning now take turns per company."""
    import asyncio
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.services.ecosystem_feed import create_snapshot, prune, sequence_pending
    env = await seed()
    co = await _company()
    pid = await _price()
    await _set_price(pid, 191)
    async with AsyncSessionLocal() as db:                                       # number what is pending, so the snapshot holds no
        await sequence_pending(db, co)                                          # sequencing lock of its own
        await db.commit()
    async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
        snap = await create_snapshot(a, co)                                     # not committed yet
        await _set_price(pid, 192)                                              # the snapshot's version is now superseded
        await sequence_pending(b, co)
        await b.commit()
        pruning = asyncio.ensure_future(prune(b, co, retention_days=-1))
        await asyncio.sleep(1.0)
        assert not pruning.done()                                               # waits for the snapshot's transaction
        await a.commit()
        await asyncio.wait_for(pruning, 30)
        await b.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        page = (await c.get(f"{SNAP}/{snap['snapshot_id']}/supplier_price", headers=env["hdr"])).json()
    got = {e["record_id"]: e for e in page["events"]}.get(str(pid))
    assert got is not None and got["data"]["unit_price"] == 191.0, got


@DB
@pytest.mark.asyncio
async def test_a08_rereading_an_older_page_does_not_move_the_read_position_back():
    """Own audit A08: the feed stored the cursor of the page just served as the account's read position, so re-reading an older page
    (a retry after a timeout) moved it backwards and a valid ack of what had already been handed out was refused."""
    from app.main import app
    env = await seed()
    pid = await _price()
    await _set_price(pid, 193)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        snap = (await c.post(SNAP, headers=env["hdr"])).json()
        await _set_price(pid, 194)
        await _set_price(pid, 195)                                                         # two changes after the snapshot
        _events, cursor, head = await _drain(c, env["hdr"], snap["resume_cursor"])
        assert head > snap["as_of_sequence"]
        r = await c.get(FEED, params={"cursor": snap["resume_cursor"], "limit": 1}, headers=env["hdr"])     # the retry of an older page
        assert r.status_code == 200
        r = await c.post(ACK, json={"sequence": head, "cursor": cursor}, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["acked_sequence"] == head, r.text


@DB
@pytest.mark.asyncio
async def test_n009_maintenance_and_snapshot_creation_take_their_locks_in_one_order(monkeypatch):
    """INT-N009: maintain() took the sequencing lock and then (in prune) the snapshot lock; create_snapshot() takes them the other way
    round. Both at once could deadlock and one of them failed. Maintenance now takes the snapshot lock first."""
    import asyncio
    from app.db.session import AsyncSessionLocal
    from app.services import ecosystem_feed as ef
    await seed()
    co = await _company()
    pid = await _price()
    await _set_price(pid, 201)                                                  # events waiting to be numbered
    real_prune, holding, go = ef.prune, asyncio.Event(), asyncio.Event()

    async def slow_prune(db, company_id, retention_days=None):                 # maintenance pauses with what it holds so far
        holding.set()
        await go.wait()
        return await real_prune(db, company_id, retention_days)
    monkeypatch.setattr(ef, "prune", slow_prune)
    async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
        m = asyncio.ensure_future(ef.maintain(a, co))
        await asyncio.wait_for(holding.wait(), 30)
        s = asyncio.ensure_future(ef.create_snapshot(b, co))
        await asyncio.sleep(1.0)                                                # the snapshot now waits for a lock maintenance holds
        go.set()
        high, _pruned = await asyncio.wait_for(m, 30)
        await a.commit()
        snap = await asyncio.wait_for(s, 30)
        await b.commit()
    assert snap["as_of_sequence"] >= high
