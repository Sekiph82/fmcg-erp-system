"""M60 G2 command API: INT-013 version check sees unsequenced changes; INT-014/021/YENI-1 atomic idempotency (needs ECO_DB=1)."""
import asyncio
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from tests.m60_g2_support import DB, approve_all, mock_idp, seed, stock_qty  # noqa: F401  (mock_idp is an autouse fixture)

URL = "/api/v1/sync/commands"


@DB
@pytest.mark.asyncio
async def test_version_check_sees_changes_the_client_has_not_read_int013():
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.services.ecosystem_feed import sequence_pending
    env = await seed()
    s = env["s"]
    async with AsyncSessionLocal() as db:
        sup = Supplier(code=f"SUP-{s}", name=f"POVU surfactant supplier {s}")
        mat = Material(code=f"RM-SLES-{s}", name=f"SLES 70 % {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([sup, mat])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=180, currency="KES")
        db.add(price)
        await db.commit()
        from app.models.company import Company
        co = (await db.execute(select(Company).limit(1))).scalar_one()
        await sequence_pending(db, co.id)
        await db.commit()
        pid = price.id
        price.unit_price = 181                       # a committed change nobody has read from the feed
        await db.commit()
    prop = {"price": {"amount": "190.00", "currency": "KES"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
    target = {"entity": "supplier_price", "id": str(pid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(URL, json=env["cmd"]("supplier_price.propose", prop, target=target, expected_version=1), headers=env["hdr"])
        assert r.status_code == 409 and r.json()["code"] == "version_conflict" and r.json()["current_version"] == 2, r.text
        r = await c.post(URL, json=env["cmd"]("supplier_price.propose", prop, target=target, expected_version=2), headers=env["hdr"])
        assert r.status_code == 200 and r.json()["status"] == "pending_approval", r.text


@DB
@pytest.mark.asyncio
async def test_concurrent_identical_commands_apply_once_and_keys_are_per_company_int014():
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from tests.m60_g2_support import token
    env = await seed()
    doc = env["cmd"]("stock.movement", env["move"]("in", 50))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=120) as c:
        rs = await asyncio.gather(*[c.post(URL, json=doc, headers=env["hdr"]) for _ in range(60)])
        assert {r.status_code for r in rs} == {200}, [r.text for r in rs if r.status_code != 200][:2]
        assert sorted(r.headers["Idempotent-Replay"] for r in rs).count("false") == 1
        assert len({r.json()["record_id"] for r in rs}) == 1 and all(r.json()["status"] == "applied" for r in rs)
        assert await stock_qty(env["ids"]) == Decimal("50")

        # the same key in another company is a different command (no 500)
        async with AsyncSessionLocal() as db:
            co = Company(name=f"Synthetic second {env['s']}", short_code=f"S{env['s']}")
            db.add(co)
            await db.flush()
            db.add(ServiceAccount(name="PackLab B", client_id=f"packlab-b-{env['s']}", app="packlab", company_id=co.id,
                                  scopes=["commands.write"]))
            await db.commit()
            other = str(co.id)
        hdr_b = {"Authorization": f"Bearer {token(str(uuid4()), azp=f'packlab-b-{env['s']}', scope='commands.write')}"}
        doc_b = {**doc, "command_id": str(uuid4()), "company_id": other,
                 "payload": {**doc["payload"], "warehouse": {"id": str(uuid4()), "code": "WH-OTHER"}}}   # unknown there: a stored refusal
        r = await c.post(URL, json=doc_b, headers=hdr_b)
        assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "false" and r.json()["status"] == "rejected", r.text
        assert r.json()["error"]["code"] == "validation_failed"
        r2 = await c.post(URL, json=doc_b, headers=hdr_b)
        assert r2.headers["Idempotent-Replay"] == "true", (r.json(), r2.json())


@DB
@pytest.mark.asyncio
async def test_retryable_failure_is_not_stored_and_resend_runs_again_int021(monkeypatch):
    from app.main import app
    from app.services import ecosystem_commands as ec
    env = await seed()
    doc = env["cmd"]("stock.movement", env["move"]("in", 7))
    real, calls = ec._apply, []

    async def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic lock timeout")
        return await real(*a, **k)
    monkeypatch.setattr(ec, "_apply", flaky)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(URL, json=doc, headers=env["hdr"])
        assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["error"]["retryable"] is True
        assert await stock_qty(env["ids"]) == 0
        r = await c.post(URL, json=doc, headers=env["hdr"])
        assert r.json()["status"] == "applied" and r.headers["Idempotent-Replay"] == "false" and await stock_qty(env["ids"]) == 7
        r = await c.post(URL, json=doc, headers=env["hdr"])
        assert r.headers["Idempotent-Replay"] == "true" and await stock_qty(env["ids"]) == 7


async def _post(c, env, doc, ok=200):
    r = await c.post(URL, json=doc, headers=env["hdr"])
    assert r.status_code == ok, r.text
    from app.services.ecosystem_contract import validate
    validate("command_result" if ok == 200 else "error", r.json())
    return r.json()


def _mv(env, item, wh, qty, unit, **extra):
    return {"item": {"id": str(item[0]), "code": item[1]}, "warehouse": {"id": str(wh[0]), "code": wh[1]},
            "quantity": {"value": str(qty), "unit": unit}, "reason": "Cycle count (synthetic)", **extra}


@DB
@pytest.mark.asyncio
async def test_units_must_match_or_convert_within_one_dimension_int015():
    from app.main import app
    from app.models.inventory import Stock
    from app.models.master import UnitOfMeasure
    from tests.m60_g2_support import add_product, stock_rows
    env = await seed()
    wh = (env["ids"]["wh"], f"WH-FG-{env['s']}")
    kg = await add_product(env, UnitOfMeasure.KG, "KGITEM")
    pcs = (env["ids"]["prod"], f"POVU-DW-500-{env['s']}")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, kg, wh, 2, "kg", direction="in")))
        assert r["status"] == "applied"
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, kg, wh, 500, "g", direction="in")))   # 0.5 kg
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, kg, wh, "0.001", "t", direction="in")))  # 1 kg
        assert [row.quantity_on_hand for row in await stock_rows(Stock.product_id, kg[0])] == [Decimal("3.500")]
        for bad_unit in ("L", "pcs", "mL"):     # other dimension
            r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, kg, wh, 1, bad_unit, direction="in")))
            assert r["status"] == "rejected" and r["error"]["code"] == "unit_mismatch"
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, kg, wh, "0.0004", "kg", direction="in")))   # below stock precision
        assert r["status"] == "rejected" and r["error"]["code"] == "unit_mismatch"
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, pcs, wh, 1, "kg", direction="in")))   # count item sent as mass
        assert r["status"] == "rejected" and r["error"]["code"] == "unit_mismatch"
        assert [row.quantity_on_hand for row in await stock_rows(Stock.product_id, kg[0])] == [Decimal("3.500")]


@DB
@pytest.mark.asyncio
async def test_count_targets_the_row_of_warehouse_bin_and_lot_int016_157_158():
    from app.main import app
    from app.models.inventory import Stock
    from app.models.master import UnitOfMeasure
    from tests.m60_g2_support import add_bins, add_product, add_warehouse, stock_rows
    env = await seed()
    wh1 = (env["ids"]["wh"], f"WH-FG-{env['s']}")
    wh2 = await add_warehouse(env, "B")
    bins1, bins2 = await add_bins(env), await add_bins(env, ("A1",), wh_id=wh2[0])
    pid = (env["ids"]["prod"], f"POVU-DW-500-{env['s']}")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        # INT-157: the same product counted in different warehouse / rack
        for wh, loc, n in ((wh1, "A1", 10), (wh1, "B1", 20), (wh2, "A1", 30)):
            r = await _post(c, env, env["cmd"]("stock.count", _mv(env, pid, wh, n, "pcs", location_code=loc)))
            assert r["status"] == "pending_approval", r
            assert (await approve_all(r["approval_request_id"]))["status"] == "APPROVED"
        rows = {(r.warehouse_id, r.location_id): r.quantity_on_hand for r in await stock_rows(Stock.product_id, pid[0])}
        assert rows == {(wh1[0], bins1["A1"]): 10, (wh1[0], bins1["B1"]): 20, (wh2[0], bins2["A1"]): 30}
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, pid, wh1, 12, "pcs", location_code="A1")))     # recount: same row
        await approve_all(r["approval_request_id"])
        rows = {(r.warehouse_id, r.location_id): r.quantity_on_hand for r in await stock_rows(Stock.product_id, pid[0])}
        assert rows[(wh1[0], bins1["A1"])] == 12 and len(rows) == 3
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, pid, wh1, 5, "pcs", location_code="ZZ9")))   # unknown bin
        assert r["status"] == "rejected" and r["error"]["code"] == "validation_failed" and "location_code" in r["error"]["detail"]
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, pid, wh2, 5, "pcs", location_code="B1")))    # bin of the other warehouse
        assert r["status"] == "rejected"

        # INT-158: lots - same product, same bin, different lots; a lot-tracked item needs a lot
        lp = await add_product(env, UnitOfMeasure.PCS, "LOTITEM")
        for lot, n in (("L-001", 40), ("L-002", 60)):
            r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, lp, wh1, n, "pcs", direction="in", lot_no=lot)))
            assert r["status"] == "applied", r
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, lp, wh1, 41, "pcs")))                        # no lot
        assert r["status"] == "rejected" and "lot_no is required" in r["error"]["detail"]
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, lp, wh1, 41, "pcs", lot_no="L-NOPE")))
        assert r["status"] == "rejected" and "Unknown lot" in r["error"]["detail"]
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, lp, wh1, 41, "pcs", lot_no="L-001")))
        assert r["status"] == "pending_approval"
        await approve_all(r["approval_request_id"])
        assert sorted(x.quantity_on_hand for x in await stock_rows(Stock.product_id, lp[0])) == [41, 60]


@DB
@pytest.mark.asyncio
async def test_r007_command_version_check_waits_for_an_uncommitted_writer_of_the_target():
    """INT-R007: a command arrives while an ERP transaction has changed its target but not committed. The check must wait for it and
    answer version_conflict with the new version, not accept the command against the old one."""
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.services.ecosystem_feed import sequence_pending
    env = await seed()
    s = env["s"]
    async with AsyncSessionLocal() as db:
        sup = Supplier(code=f"SUP7-{s}", name=f"POVU supplier {s}")
        mat = Material(code=f"RM7-{s}", name=f"POVU raw {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([sup, mat])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=180, currency="KES")
        db.add(price)
        await db.commit()
        co = (await db.execute(select(Company).limit(1))).scalar_one()
        await sequence_pending(db, co.id)
        await db.commit()
        pid = price.id
    prop = {"price": {"amount": "190.00", "currency": "KES"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
    target = {"entity": "supplier_price", "id": str(pid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        async with AsyncSessionLocal() as ui:
            row = (await ui.execute(select(SupplierItemPrice).where(SupplierItemPrice.id == pid))).scalar_one()
            row.unit_price = 185
            await ui.flush()
            sent = asyncio.create_task(c.post(URL, json=env["cmd"]("supplier_price.propose", prop, target=target, expected_version=1),
                                              headers=env["hdr"]))
            loop = asyncio.get_running_loop()
            end, blocked = loop.time() + 15, False
            while loop.time() < end and not blocked:
                async with AsyncSessionLocal() as probe:
                    blocked = bool((await probe.execute(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))).scalar())
                if not blocked:
                    if sent.done():
                        break
                    await asyncio.sleep(0.05)
            await ui.commit()
        r = await sent
        assert r.status_code == 409 and r.json()["code"] == "version_conflict" and r.json()["current_version"] == 2, r.text


async def _price_without_feed_history(env, tag):
    """A supplier price whose change events are gone: a record that existed before the feed triggers (version 0)."""
    from sqlalchemy import text

    from app.db.session import AsyncSessionLocal
    from app.models.master import Material, MaterialType, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    s = env["s"]
    async with AsyncSessionLocal() as db:
        sup = Supplier(code=f"SUP{tag}-{s}", name=f"POVU supplier {s}")
        mat = Material(code=f"RM{tag}-{s}", name=f"POVU raw {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        db.add_all([sup, mat])
        await db.flush()
        price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=180, currency="KES")
        db.add(price)
        await db.commit()
        await db.execute(text("DELETE FROM sync_change_events WHERE record_id = :r"), {"r": price.id})
        await db.commit()
        return price.id


@DB
@pytest.mark.asyncio
async def test_r007_record_with_no_feed_history_is_still_locked_before_the_version_check():
    """Re-score of R007: for a record with no change event yet the target row was not locked, so an uncommitted ERP change was not
    waited for and a command against version 0 was accepted. The command's target entity now names the table to lock."""
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.procurement_suggestion import SupplierItemPrice
    env = await seed()
    pid = await _price_without_feed_history(env, "N7")
    prop = {"price": {"amount": "190.00", "currency": "KES"}, "per": {"value": "1", "unit": "kg"}, "effective_from": "2027-01-01"}
    target = {"entity": "supplier_price", "id": str(pid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        async with AsyncSessionLocal() as ui:
            row = (await ui.execute(select(SupplierItemPrice).where(SupplierItemPrice.id == pid))).scalar_one()
            row.unit_price = 185
            await ui.flush()
            sent = asyncio.create_task(c.post(URL, json=env["cmd"]("supplier_price.propose", prop, target=target, expected_version=0),
                                              headers=env["hdr"]))
            loop = asyncio.get_running_loop()
            end, blocked = loop.time() + 15, False
            while loop.time() < end and not blocked:
                async with AsyncSessionLocal() as probe:
                    blocked = bool((await probe.execute(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))).scalar())
                if not blocked:
                    if sent.done():
                        break
                    await asyncio.sleep(0.05)
            await ui.commit()
        r = await sent
        assert r.status_code == 409 and r.json()["code"] == "version_conflict" and r.json()["current_version"] == 1, r.text


@DB
@pytest.mark.asyncio
async def test_r007_lock_target_without_an_entity_locks_a_record_with_no_feed_history():
    """The proposal approval knows only the record id: with no change event the row is found in the feed's source tables."""
    from sqlalchemy import select, text
    from sqlalchemy.exc import DBAPIError

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.services.ecosystem_feed import lock_target
    env = await seed()
    pid = await _price_without_feed_history(env, "L7")
    async with AsyncSessionLocal() as db, AsyncSessionLocal() as other:
        co = (await db.execute(select(Company).limit(1))).scalar_one()
        await lock_target(db, co.id, pid)
        with pytest.raises(DBAPIError, match="could not obtain lock"):
            await other.execute(text("SELECT 1 FROM supplier_item_prices WHERE id = :r FOR UPDATE NOWAIT"), {"r": pid})
        await other.rollback()
        await db.rollback()


@DB
@pytest.mark.asyncio
async def test_100_concurrent_http_requests_of_one_command_apply_it_once_and_100_distinct_commands_lose_nothing():
    """Audit 64fade6f section 7.5: at least 100 concurrent HTTP requests carrying the same command. Exactly one applies it (one
    `Idempotent-Replay: false`), the other 99 get the stored result, the stock moves once. Then 100 different commands on the same
    stock row at once: every one applies and none of the increments is lost."""
    from app.main import app
    env = await seed()
    doc = env["cmd"]("stock.movement", env["move"]("in", 50))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=300) as c:
        rs = await asyncio.gather(*[c.post(URL, json=doc, headers=env["hdr"]) for _ in range(100)])
        assert {r.status_code for r in rs} == {200}, [r.text for r in rs if r.status_code != 200][:2]
        assert [r.headers["Idempotent-Replay"] for r in rs].count("false") == 1
        assert len({r.json()["record_id"] for r in rs}) == 1 and all(r.json()["status"] == "applied" for r in rs)
        assert await stock_qty(env["ids"]) == Decimal("50")
        docs = [env["cmd"]("stock.movement", env["move"]("in", 1)) for _ in range(100)]
        assert len({d["command_id"] for d in docs}) == 100
        rs = await asyncio.gather(*[c.post(URL, json=d, headers=env["hdr"]) for d in docs])
        assert {r.status_code for r in rs} == {200} and all(r.json()["status"] == "applied" for r in rs), \
            [r.text for r in rs if r.status_code != 200 or r.json()["status"] != "applied"][:2]
        assert await stock_qty(env["ids"]) == Decimal("150")


@DB
@pytest.mark.asyncio
async def test_reused_command_id_with_a_new_idempotency_key_is_a_409_not_a_500_r029():
    """R029 gate (sync_commands_pkey): the claim used ON CONFLICT (company_id, idempotency_key), so a clash on the command id
    primary key (a concurrent duplicate racing the arbiter check, or a client reusing a command id under a new key) raised an
    unhandled unique violation (500). Now any clash is a claim miss: a reused id under a new key answers 409 idempotency_conflict
    and nothing is applied twice."""
    from app.main import app
    env = await seed()
    doc = env["cmd"]("stock.movement", env["move"]("in", 5))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        first = await c.post(URL, json=doc, headers=env["hdr"])
        assert first.status_code == 200 and first.json()["status"] == "applied", first.text
        again = dict(doc, idempotency_key=f"packlab-{uuid4().hex}")
        r = await c.post(URL, json=again, headers=env["hdr"])
        assert r.status_code == 409 and r.json()["code"] == "idempotency_conflict", r.text
    assert await stock_qty(env["ids"]) == Decimal("5")
