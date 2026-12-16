"""M60 G7 / INT-121 (C2): supplier CoA per lot -> at the retest date the lot is quarantined automatically (stock blocked, not issuable)
and a QC retest task opens; QC pass releases with a NEW retest date, fail keeps it blocked and raises a dispose suggestion.
Disposable DB (ECO_DB=1), synthetic POVU raw materials."""
import uuid
from datetime import date, timedelta

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)

G = "/api/v1/shelf-life"


async def _lot(w, code, retest_in, qty="500"):
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import Material, MaterialType, Warehouse, WarehouseType
    from sqlalchemy import select
    async with company_db(w["A"]) as db:
        wh = (await db.execute(select(Warehouse).where(Warehouse.code == "M60WH"))).scalar_one_or_none()
        if wh is None:
            wh = Warehouse(code="M60WH", name="POVU RM store", warehouse_type=WarehouseType.RAW_MATERIAL)
            db.add(wh)
        m = Material(code=f"{code}-{w['s']}", name=f"POVU-RM {code}", material_type=MaterialType.RAW)
        db.add(m)
        await db.flush()
        lot = Lot(lot_number=f"L-{code}-{w['s']}", material_id=m.id, expiry_date=date.today() + timedelta(days=700))
        db.add(lot)
        await db.flush()
        db.add(Stock(stock_type=StockType.MATERIAL, warehouse_id=wh.id, material_id=m.id, lot_id=lot.id,
                     quantity_on_hand=qty, quantity_reserved=0, quantity_available=qty))
        await db.commit()
        return lot.id, m.id, wh.id


async def _coa(w, lot_id, retest):
    async with client(w["buyer"]) as c:
        r = await c.post(f"{G}/lots/{lot_id}/coa", json={
            "coa_number": "SUP-COA-1", "retest_date": retest.isoformat(),
            "results": [{"attribute": "purity", "value": "98.6", "unit": "%", "spec_min": "98.0", "spec_max": "100"},
                        {"attribute": "water", "value": "1.9", "unit": "%", "spec_max": "1.0"}]})
        assert r.status_code == 201, r.text
        return r.json()


async def _state(lot_id):
    return (await sql("SELECT l.is_quarantine, (SELECT bool_and(is_blocked) FROM stocks WHERE lot_id=l.id), p.shelf_life_status::text, "
                      "p.retest_date FROM lots l JOIN lot_shelf_life_profiles p ON p.lot_id=l.id WHERE l.id=:i", i=lot_id))[0]


@DB
async def test_coa_capture_computes_in_spec_and_sets_retest(world):
    lot, _, _ = await _lot(world, "COA", 0)
    out = await _coa(world, lot, date.today() + timedelta(days=200))
    assert [r["in_spec"] for r in out["results"]] == [True, False]
    assert (await _state(lot))[3] == date.today() + timedelta(days=200)
    async with client(world["qc"]) as c:
        assert len((await c.get(f"{G}/lots/{lot}/coa")).json()) == 1


@DB
async def test_not_due_lot_is_untouched_and_warned_once(world):
    lot, _, _ = await _lot(world, "SOON", 10)
    await _coa(world, lot, date.today() + timedelta(days=10))
    async with client(world["qc"]) as c:
        r1 = (await c.post(f"{G}/retest-sweep")).json()
        r2 = (await c.post(f"{G}/retest-sweep")).json()
    assert str(lot) not in r1["quarantined"] and r1["warned"] >= 1 and r2["warned"] == 0
    assert (await _state(lot))[0] is False


@DB
async def test_due_lot_quarantined_blocked_task_opened_pass_releases(world):
    lot, mat, wh = await _lot(world, "DUE", 0)
    await _coa(world, lot, date.today() - timedelta(days=1))
    async with client(world["qc"]) as c:
        assert str(lot) in (await c.post(f"{G}/retest-sweep")).json()["quarantined"]
        assert str(lot) not in (await c.post(f"{G}/retest-sweep")).json()["quarantined"]      # idempotent
        q, blocked, status, _ = await _state(lot)
        assert q is True and blocked is True and status == "quarantine"
        tasks = await sql("SELECT i.status::text, i.qc_type::text, i.blocks_progression, r.id, r.auto_opened FROM retest_requests r "
                          "JOIN qc_inspections i ON i.id=r.qc_inspection_id WHERE r.lot_id=:l", l=lot)
        assert len(tasks) == 1 and tasks[0][:3] == ("PENDING", "RETEST", True) and tasks[0][4] is True
        iss = (await c.post(f"{G}/fefo/validate-issue", json={"lot_id": str(lot), "quantity": "10", "material_id": str(mat),
                                                              "warehouse_id": str(wh)})).json()
        assert iss["allowed"] is False                                                        # not issuable
        req_id = tasks[0][3]
        # pass needs a future retest date
        assert (await c.post(f"{G}/retest-request/{req_id}/result", json={"result_passed": True})).status_code == 409
        newdate = date.today() + timedelta(days=365)
        ok = await c.post(f"{G}/retest-request/{req_id}/result", json={"result_passed": True, "new_retest_date": newdate.isoformat()})
        assert ok.status_code == 200, ok.text
        assert (await c.post(f"{G}/retest-request/{req_id}/result", json={"result_passed": True, "new_retest_date": newdate.isoformat()})).status_code == 409
    q, blocked, status, rd = await _state(lot)
    assert q is False and blocked is False and status == "retested_released" and rd == newdate
    assert (await sql("SELECT status::text, decision::text FROM qc_inspections WHERE id=(SELECT qc_inspection_id FROM retest_requests WHERE id=:r)", r=req_id))[0] == ("PASSED", "ACCEPT")
    async with client(world["qc"]) as c:       # a sweep after the pass must not re-quarantine it
        assert str(lot) not in (await c.post(f"{G}/retest-sweep")).json()["quarantined"]


@DB
async def test_due_lot_fail_stays_blocked_and_dispose_suggested(world):
    lot, _, _ = await _lot(world, "FAIL", 0)
    await _coa(world, lot, date.today())
    async with client(world["qc"]) as c:
        assert str(lot) in (await c.post(f"{G}/retest-sweep")).json()["quarantined"]
        req_id = (await sql("SELECT id FROM retest_requests WHERE lot_id=:l", l=lot))[0][0]
        assert (await c.post(f"{G}/retest-request/{req_id}/result", json={"result_passed": False, "result_notes": "assay low"})).status_code == 200
        assert str(lot) not in (await c.post(f"{G}/retest-sweep")).json()["quarantined"]
    q, blocked, status, _ = await _state(lot)
    assert q is True and blocked is True and status == "blocked"
    assert (await sql("SELECT status::text, decision::text FROM qc_inspections WHERE lot_id=:l", l=lot))[0] == ("FAILED", "REJECT")
    assert (await sql("SELECT action::text FROM disposition_suggestions WHERE lot_id=:l", l=lot))[0][0] == "scrap"
    assert (await sql("SELECT count(*) FROM nc_notifications WHERE reference_type='lot_retest' AND reference_id=:l", l=str(lot)))[0][0] >= 1   # QC users told


@DB
async def test_unknown_lot_coa_404(world):
    async with client(world["buyer"]) as c:
        assert (await c.post(f"{G}/lots/{uuid.uuid4()}/coa", json={})).status_code == 404
