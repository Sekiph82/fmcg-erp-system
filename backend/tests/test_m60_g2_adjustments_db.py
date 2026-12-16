"""M60 D2/D3/D4: raw-material stock commands and manager-approved adjustments (needs ECO_DB=1). Mock FormuLab/PackLab/IdP."""
import asyncio
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException

from tests.m60_g2_support import (DB, add_bins, add_material, add_product, approve_all, decide_as, make_user, mock_idp,  # noqa: F401
                                  seed, stock_qty, stock_rows)

URL = "/api/v1/sync/commands"


async def _post(c, env, doc):
    r = await c.post(URL, json=doc, headers=env["hdr"])
    assert r.status_code == 200, r.text
    from app.services.ecosystem_contract import validate
    validate("command_result", r.json())
    return r.json()


def _mv(env, mat, qty, unit="kg", **extra):
    return {"item": {"id": str(mat[0]), "code": mat[1]}, "warehouse": {"id": str(env["ids"]["wh"]), "code": f"WH-FG-{env['s']}"},
            "quantity": {"value": str(qty), "unit": unit}, "reason": "Lab/cycle work (synthetic)", **extra}


async def _on_hand(mat, lot_id=None):
    from app.models.inventory import Stock
    rows = await stock_rows(Stock.material_id, mat[0])
    return {r.lot_id: r.quantity_on_hand for r in rows} if lot_id is None else next(r.quantity_on_hand for r in rows if r.lot_id == lot_id)


async def _adj(adj_id):
    from app.db.session import AsyncSessionLocal
    from app.models.stock_adjustment import StockAdjustment
    async with AsyncSessionLocal() as db:
        return await db.get(StockAdjustment, UUID(str(adj_id)))


@DB
@pytest.mark.asyncio
async def test_material_commands_limited_lot_mandatory_and_pending_d2_d3_d4():
    from app.main import app
    from app.models.master import UnitOfMeasure
    env = await seed()
    mat = await add_material(env, UnitOfMeasure.KG, "SLES", cost=Decimal("100"), lots=("LOT-A", "LOT-B"), qty=1000)
    lot_a = mat[2]["LOT-A"]
    wm, pm, qm, plant = [await make_user([r]) for r in ("warehouse_manager", "production_manager", "quality_manager", "factory_manager")]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        # goods receipt / consumption stay ERP processes
        for extra in ({"direction": "in"}, {"direction": "out"}, {"direction": "in", "reason_code": "SCRAP"}):
            r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 5, lot_no=f"LOT-A-{env['s']}", **extra)))
            assert r["status"] == "rejected" and "goods receipt" in r["error"]["detail"], r
        # lot is mandatory
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, mat, 1010)))
        assert r["status"] == "rejected" and "lot" in r["error"]["detail"].lower()
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 5, reason_code="SCRAP", direction="out")))
        assert r["status"] == "rejected" and "lot" in r["error"]["detail"].lower()

        # count: pending, nothing booked; level 1 (0.5 % and KES 500) -> warehouse manager only
        doc = env["cmd"]("stock.count", _mv(env, mat, 1005, lot_no=f"LOT-A-{env['s']}"))
        r = await _post(c, env, doc)
        assert r["status"] == "pending_approval" and await _on_hand(mat, lot_a) == 1000
        adj_id = r["approval_request_id"]
        a = await _adj(adj_id)
        assert a.level_required == 1 and a.l1_role == "warehouse_manager" and a.delta == 5 and a.status == "PENDING_1"
        for who in (pm, qm):                                               # wrong role
            with pytest.raises(HTTPException) as e:
                await decide_as(who, UUID(adj_id))
            assert e.value.status_code == 403
        with pytest.raises(HTTPException) as e:                           # the requester (superuser boss) cannot decide it
            await decide_as(env["ids"]["boss"], UUID(adj_id))
        assert e.value.status_code == 403
        out = await decide_as(wm, UUID(adj_id))
        assert out["status"] == "APPROVED" and await _on_hand(mat, lot_a) == 1005
        with pytest.raises(HTTPException) as e:
            await decide_as(wm, UUID(adj_id))
        assert e.value.status_code == 409
        again = await c.post(URL, json=doc, headers=env["hdr"])           # the resend learns the outcome
        assert again.json()["status"] == "applied" and again.headers["Idempotent-Replay"] == "true"

        # large difference (>= 2 % of book) -> plant manager too; rejection leaves stock unchanged
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, mat, 900, lot_no=f"LOT-A-{env['s']}")))
        big = r["approval_request_id"]
        assert (await _adj(big)).level_required == 2
        assert (await decide_as(wm, UUID(big)))["status"] == "PENDING_2" and await _on_hand(mat, lot_a) == 1005
        with pytest.raises(HTTPException) as e:
            await decide_as(wm, UUID(big))                                # level 2 is not a warehouse manager's
        assert e.value.status_code in (403, 409)
        out = await decide_as(plant, UUID(big), approve=False, note="Recount first")
        assert out["status"] == "REJECTED" and await _on_hand(mat, lot_a) == 1005

        # scrap -> production manager; sample draw and lab draws -> QC manager (LAB_TRIAL needs its trial id)
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 1, reason_code="SCRAP", lot_no=f"LOT-A-{env['s']}")))
        assert (await _adj(r["approval_request_id"])).l1_role == "production_manager"
        scrap = r["approval_request_id"]
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 0.5, reason_code="LAB_TRIAL", lot_no=f"LOT-A-{env['s']}")))
        assert r["status"] == "rejected" and "reference" in r["error"]["detail"]
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 0.5, reason_code="LAB_TRIAL", reference="TRIAL-0042",
                                                                 lot_no=f"LOT-A-{env['s']}")))
        assert (await _adj(r["approval_request_id"])).l1_role == "quality_manager"
        lab = r["approval_request_id"]
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 500, "g", reason_code="LAB_SAMPLE", lot_no=f"LOT-A-{env['s']}")))
        lab2 = r["approval_request_id"]
        assert (await _adj(lab2)).quantity == Decimal("0.5") and await _on_hand(mat, lot_a) == 1005
        assert (await decide_as(pm, UUID(scrap)))["status"] == "APPROVED"
        assert (await decide_as(qm, UUID(lab)))["status"] == "APPROVED"
        assert await _on_hand(mat, lot_a) == Decimal("1005") - 1 - Decimal("0.5")
        a = await _adj(lab2)
        assert a.status == "PENDING_1"                                    # 0.5 kg of 1003.5: below 2 %, KES 50

        # in-warehouse transfer bin -> bin
        bins = await add_bins(env, ("R1", "R2"), zone_type="RAW_MATERIAL")
        mat2 = await add_material(env, UnitOfMeasure.KG, "GLYC", cost=None, lots=("LOT-T",), qty=200, loc=bins["R1"])
        r = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat2, 50, reason_code="TRANSFER", location_code="R1",
                                                                 to_location_code="R2", lot_no=f"LOT-T-{env['s']}")))
        assert r["status"] == "pending_approval"
        assert (await decide_as(wm, UUID(r["approval_request_id"])))["status"] == "APPROVED"
        from app.models.inventory import Stock
        rows = {x.location_id: x.quantity_on_hand for x in await stock_rows(Stock.material_id, mat2[0])}
        assert rows == {bins["R1"]: 150, bins["R2"]: 50}


@DB
@pytest.mark.asyncio
async def test_value_threshold_company_setting_concurrent_decisions_and_stale_booking():
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import UnitOfMeasure
    from app.services import stock_adjustments as sa
    env = await seed()
    mat = await add_material(env, UnitOfMeasure.KG, "PEG", cost=Decimal("100"), lots=("LOT-V",), qty=100000)
    lot = f"LOT-V-{env['s']}"
    wm, wm2 = await make_user(["warehouse_manager"]), await make_user(["warehouse_manager"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        # 300 kg x KES 100 = 30,000 >= 25,000 but only 0.3 % of the book: level 2 by value
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, mat, 100300, lot_no=lot)))
        assert (await _adj(r["approval_request_id"])).level_required == 2
        async with AsyncSessionLocal() as db:                              # the company raises its thresholds
            await sa.settings_put(db, {"escalate_value_kes": 1000000, "escalate_pct": 5}, "test")
            await db.commit()
        r = await _post(c, env, env["cmd"]("stock.count", _mv(env, mat, 100300, lot_no=lot)))
        pend = r["approval_request_id"]
        assert (await _adj(pend)).level_required == 1
        # two managers decide at once: exactly one wins, the other gets 409
        res = await asyncio.gather(decide_as(wm, UUID(pend)), decide_as(wm2, UUID(pend)), return_exceptions=True)
        assert sum(isinstance(x, dict) for x in res) == 1 and sum(isinstance(x, HTTPException) and x.status_code == 409 for x in res) == 1
        assert await _on_hand(mat, next(iter(mat[2].values()))) == 100300
        # stock moved since the entry: a scrap that no longer fits fails honestly and books nothing
        sc = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 100000, reason_code="SCRAP", lot_no=lot)))
        c2 = await _post(c, env, env["cmd"]("stock.count", _mv(env, mat, 10, lot_no=lot)))
        await approve_all(c2["approval_request_id"])                      # on hand is now 10
        pm, plant = await make_user(["production_manager"]), await make_user(["factory_manager"])
        assert (await decide_as(pm, UUID(sc["approval_request_id"])))["status"] == "PENDING_2"      # 100 t: plant manager too
        out = await decide_as(plant, UUID(sc["approval_request_id"]))
        assert out["status"] == "FAILED" and "Not enough stock" in out["error"] and await _on_hand(mat, next(iter(mat[2].values()))) == 10
        again = await c.post(URL, json=env["cmd"]("stock.count", _mv(env, mat, 10, lot_no=lot)), headers=env["hdr"])
        assert again.json()["status"] == "applied"                        # counted = book: nothing to approve


@DB
@pytest.mark.asyncio
async def test_handheld_api_enter_list_and_decide():
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import UnitOfMeasure
    from tests.m60_g2_support import load_user
    env = await seed()
    mat = await add_material(env, UnitOfMeasure.KG, "TIO2", cost=Decimal("10"), lots=("LOT-H",), qty=500)
    operator = await make_user(superuser=True)      # the seeded warehouse_operator role is not in a bare test DB; any entry right works
    wm = await make_user(["warehouse_manager"])
    cur = {}

    async def who():
        async with AsyncSessionLocal() as db:
            return await load_user(db, cur["id"])
    app.dependency_overrides[get_current_user] = who
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            body = {"reason_code": "SCRAP", "item_type": "material", "item_id": str(mat[0]), "warehouse_id": str(env["ids"]["wh"]),
                    "lot_id": str(mat[2]["LOT-H"]), "quantity": "2", "reason": "Spilled bag (synthetic)"}
            cur["id"] = operator
            r = await c.post("/api/v1/stock-adjustments", json={**body, "lot_id": None})          # no lot on a raw material
            assert r.status_code == 422 and "lot" in r.text.lower()
            r = await c.post("/api/v1/stock-adjustments", json=body)
            assert r.status_code == 201 and r.json()["status"] == "PENDING_1" and r.json()["awaiting_role"] == "production_manager", r.text
            aid = r.json()["id"]
            assert (await c.get("/api/v1/stock-adjustments?scope=mine")).json()[0]["id"] == aid
            assert aid not in [x["id"] for x in (await c.get("/api/v1/stock-adjustments?scope=to_decide")).json()]   # never one's own request
            r = await c.post(f"/api/v1/stock-adjustments/{aid}/decide", json={"approve": True})
            assert r.status_code == 403
            pm = await make_user(["production_manager"])
            cur["id"] = pm
            assert aid in [x["id"] for x in (await c.get("/api/v1/stock-adjustments?scope=to_decide")).json()]
            r = await c.post(f"/api/v1/stock-adjustments/{aid}/decide", json={"approve": False})
            assert r.status_code == 422                                                            # a rejection needs a reason
            r = await c.post(f"/api/v1/stock-adjustments/{aid}/decide", json={"approve": True, "note": "seen"})
            assert r.status_code == 200 and r.json()["status"] == "APPROVED"
            assert await _on_hand(mat, mat[2]["LOT-H"]) == 498
            # a count equal to the book quantity has nothing to approve; units convert (g -> kg)
            cur["id"] = operator
            r = await c.post("/api/v1/stock-adjustments", json={**body, "reason_code": "COUNT", "quantity": "498000", "unit": "g"})
            assert r.status_code == 201 and r.json()["status"] == "no_difference"
            cur["id"] = wm
            r = await c.put("/api/v1/stock-adjustments/settings", json={"escalate_pct": 3})
            assert r.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _ledger_world(s):
    """An open period and the inventory/STOCK_ADJUSTMENT rule (expense / inventory), as the cycle count uses it."""
    from datetime import date, timedelta
    from sqlalchemy import select, update
    from app.db.session import AsyncSessionLocal
    from app.models.finance import AccountingPeriod, AccountingPostingRule, AccountType, ChartOfAccount, PeriodStatus
    today = date.today()
    async with AsyncSessionLocal() as db:
        loss = ChartOfAccount(code=f"XSA{s}", name="POVU stock adjustment expense", account_type=AccountType.EXPENSE, currency="KES")
        stock = ChartOfAccount(code=f"XIN{s}", name="POVU raw material inventory", account_type=AccountType.ASSET, currency="KES")
        db.add_all([loss, stock])
        await db.flush()
        await db.execute(update(AccountingPostingRule).where(AccountingPostingRule.source_event == "STOCK_ADJUSTMENT").values(is_active=False))
        db.add(AccountingPostingRule(source_module="inventory", source_event="STOCK_ADJUSTMENT", rule_name=f"adj {s}",
                                     debit_account_id=loss.id, credit_account_id=stock.id, priority=1, is_active=True))
        if not await db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.period_ym == today.strftime("%Y-%m"))):
            db.add(AccountingPeriod(period_ym=today.strftime("%Y-%m"), period_start=today.replace(day=1),
                                    period_end=(today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1),
                                    status=PeriodStatus.OPEN, notes="Synthetic R021 period."))
        await db.commit()
        return loss.id, stock.id


async def _journal(adj_id):
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.finance import JournalEntry, JournalLine
    async with AsyncSessionLocal() as db:
        e = (await db.execute(select(JournalEntry).where(JournalEntry.source_id == UUID(str(adj_id))))).scalar_one_or_none()
        if e is None:
            return None
        return {(ln.account_id, Decimal(ln.debit), Decimal(ln.credit))
                for ln in (await db.execute(select(JournalLine).where(JournalLine.entry_id == e.id))).scalars()}


@DB
@pytest.mark.asyncio
async def test_r021_scrap_sample_and_count_are_costed_fifo_journalled_and_quarantined_lots_can_be_scrapped():
    """INT-R021: an approved scrap / sample draw / count used to change the stock only: no cost on the movement, the FIFO layers
    kept the stock's value and no journal was posted, unlike a cycle count. A quarantined lot (available = 0) could not be scrapped
    at all. Now the movement is costed from the FIFO layers, the layers are consumed (a count surplus adds a standard-cost layer)
    and the inventory/STOCK_ADJUSTMENT journal is posted; scrap and sample draws work on quarantined stock."""
    from datetime import date
    from sqlalchemy import select, update
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.inventory import CostLayer, Lot, StockMovement, StockType
    from app.models.master import UnitOfMeasure
    from app.services import inventory_service as inv
    env = await seed()
    loss, stock = await _ledger_world(env["s"])
    mat = await add_material(env, UnitOfMeasure.KG, "SLS", cost=Decimal("50"), lots=("LOT-F",), qty=100)
    lot, lot_no = mat[2]["LOT-F"], f"LOT-F-{env['s']}"
    async with AsyncSessionLocal() as db:                    # received at KES 40/kg: the FIFO value, not the KES 50 standard
        await inv.create_cost_layer(db, stock_type=StockType.MATERIAL, product_id=None, material_id=mat[0], lot_id=lot,
                                    warehouse_id=env["ids"]["wh"], movement_id=None, receipt_date=date.today(), qty=Decimal(100),
                                    unit_cost=Decimal(40))
        await db.commit()

    async def layer_left():
        async with AsyncSessionLocal() as db:
            return sum(Decimal(x.qty_remaining) for x in (await db.execute(select(CostLayer).where(CostLayer.material_id == mat[0]))).scalars())

    async def movement(adj):
        async with AsyncSessionLocal() as db:
            return await db.get(StockMovement, (await _adj(adj)).movement_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        sc = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 10, reason_code="SCRAP", lot_no=lot_no)))
        assert (await approve_all(sc["approval_request_id"]))["status"] == "APPROVED"
        mv = await movement(sc["approval_request_id"])
        assert (Decimal(mv.unit_cost), Decimal(mv.total_cost)) == (Decimal(40), Decimal(400))
        assert await layer_left() == 90
        assert await _journal(sc["approval_request_id"]) == {(loss, Decimal(400), Decimal(0)), (stock, Decimal(0), Decimal(400))}

        async with AsyncSessionLocal() as db:                # QC puts the lot in quarantine: available drops to 0
            await db.execute(update(Lot).where(Lot.id == lot).values(is_quarantine=True, qc_status="quarantine"))
            await db.commit()
        sd = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 5, reason_code="SAMPLE_DRAW", lot_no=lot_no)))
        assert sd.get("approval_request_id"), sd                 # a QC sample of quarantined stock can be entered ...
        assert (await approve_all(sd["approval_request_id"]))["status"] == "APPROVED"
        q = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 20, reason_code="SCRAP", lot_no=lot_no)))
        assert (await approve_all(q["approval_request_id"]))["status"] == "APPROVED"   # ... and the rejected rest scrapped
        assert await _on_hand(mat, lot) == 65 and await layer_left() == 65
        assert (await _journal(q["approval_request_id"])) == {(loss, Decimal(800), Decimal(0)), (stock, Decimal(0), Decimal(800))}

        async with AsyncSessionLocal() as db:
            await db.execute(update(Lot).where(Lot.id == lot).values(is_quarantine=False, qc_status="released"))
            await db.commit()
        ct = await _post(c, env, env["cmd"]("stock.count", _mv(env, mat, 70, lot_no=lot_no)))     # 5 kg found: surplus at standard
        assert (await approve_all(ct["approval_request_id"]))["status"] == "APPROVED"
        mv = await movement(ct["approval_request_id"])
        assert Decimal(mv.total_cost) == Decimal(250) and await layer_left() == 70
        assert await _journal(ct["approval_request_id"]) == {(stock, Decimal(250), Decimal(0)), (loss, Decimal(0), Decimal(250))}

        # own audit A02: the journalled movement cannot be undone by a plain stock reversal (that would leave the journal standing)
        from fastapi import HTTPException
        async with AsyncSessionLocal() as db:
            mv = await db.get(StockMovement, (await _adj(sc["approval_request_id"])).movement_id)
            assert mv.journal_entry_id is not None and mv.accounting_status.value == "POSTED"
            with pytest.raises(HTTPException) as ei:
                await inv.reverse_movement_record(db, mv.id, env["ids"]["boss"])
            assert ei.value.status_code == 409 and ei.value.detail["code"] == "MOVEMENT_POSTED_TO_GL"

        # own audit A01: a WMS quarantine holds the whole row as reserved (is_blocked, reserved = on hand). Scrapping it used to be
        # refused (nothing "movable"); now it is booked, the hold shrinks with the stock and the row stays unavailable.
        from app.models.inventory import Stock
        async with AsyncSessionLocal() as db:
            await db.execute(update(Stock).where(Stock.material_id == mat[0], Stock.lot_id == lot).values(
                is_blocked=True, quantity_reserved=Stock.quantity_on_hand, quantity_available=0))
            await db.commit()
        wq = await _post(c, env, env["cmd"]("stock.movement", _mv(env, mat, 10, reason_code="SCRAP", lot_no=lot_no)))
        assert wq.get("approval_request_id"), wq
        assert (await approve_all(wq["approval_request_id"]))["status"] == "APPROVED"
        async with AsyncSessionLocal() as db:
            row = (await db.execute(select(Stock).where(Stock.material_id == mat[0], Stock.lot_id == lot))).scalar_one()
            assert (Decimal(row.quantity_on_hand), Decimal(row.quantity_reserved), Decimal(row.quantity_available)) == (60, 60, 0)
