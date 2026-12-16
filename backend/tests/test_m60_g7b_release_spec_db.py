"""M60 G7b task 2 (FormuLab asks): finished-product release specifications as feed entity `product_release_spec` (+ snapshot) and the
lot QC status on stock_balance. Disposable DB (ECO_DB=1), synthetic POVU data."""
import uuid
from datetime import date, timedelta

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)

G = "/api/v1/shelf-life"


async def _latest(entity, record_id):
    rows = await sql("SELECT op, data FROM sync_change_events WHERE entity=:e AND record_id=:i ORDER BY id DESC LIMIT 1", e=entity, i=record_id)
    return rows[0] if rows else None


@DB
async def test_release_spec_is_a_feed_entity_with_tombstones_and_snapshot(world):
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.models.quality import ParameterType, QCTemplate, QCTemplateParameter, QCTestMethod, QCType
    from app.services.ecosystem_feed import FEED_ENTITIES, create_snapshot, sequence_pending, snapshot_page
    assert "product_release_spec" in FEED_ENTITIES
    s = world["s"]
    async with company_db(world["A"]) as db:
        prod = Product(sku=f"POVU-ALC-1L-{s}", name="POVU all-purpose cleaner 1L", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        meth = QCTestMethod(method_code=f"PH-{s}", name="pH meter, 25 C", standard_reference="ISO 4316")
        db.add_all([prod, meth])
        await db.flush()
        fg = QCTemplate(name=f"POVU-ALC release {s}", qc_type=QCType.FINISHED_GOODS, product_id=prod.id)
        ip = QCTemplate(name=f"POVU-ALC in-process {s}", qc_type=QCType.IN_PROCESS, product_id=prod.id)
        db.add_all([fg, ip])
        await db.flush()
        ph = QCTemplateParameter(template_id=fg.id, parameter_name="pH", parameter_type=ParameterType.NUMERIC, unit="pH", target_value="7.0",
                                 min_value=6, max_value="7.5", is_critical=True, display_order=1, test_method_id=meth.id)
        vis = QCTemplateParameter(template_id=fg.id, parameter_name="Viscosity", parameter_type=ParameterType.NUMERIC, unit="mPa.s",
                                  min_value=1200, display_order=2)
        app_ = QCTemplateParameter(template_id=fg.id, parameter_name="Appearance", parameter_type=ParameterType.TEXT, target_value="clear green",
                                   display_order=3)
        other = QCTemplateParameter(template_id=ip.id, parameter_name="Mixing time", parameter_type=ParameterType.NUMERIC, unit="min", display_order=1)
        db.add_all([ph, vis, app_, other])
        await db.commit()
        ids = {"fg": fg.id, "ip": ip.id, "ph": ph.id, "vis": vis.id, "app": app_.id, "other": other.id, "meth": meth.id, "prod": prod.id}
    ev = await _latest("product_release_spec", ids["ph"])
    assert ev[0] == "upsert"
    assert ev[1] == {"id": str(ids["ph"]), "product_id": str(ids["prod"]), "template_id": str(ids["fg"]), "template_name": f"POVU-ALC release {s}",
                     "attribute": "pH", "parameter_type": "NUMERIC", "unit": "pH", "target": "7.0", "min": "6", "max": "7.5", "is_critical": True,
                     "method_code": f"PH-{s}", "method": "pH meter, 25 C", "method_reference": "ISO 4316", "display_order": 1}
    v = (await _latest("product_release_spec", ids["vis"]))[1]
    assert v["min"] == "1200" and v["max"] is None and v["method"] is None            # a missing limit is null, never 0
    assert (await _latest("product_release_spec", ids["app"]))[1]["target"] == "clear green"
    assert await _latest("product_release_spec", ids["other"]) is None                # only FINISHED_GOODS specifications are published

    n = lambda: sql("SELECT count(*) FROM sync_change_events WHERE entity='product_release_spec' AND record_id=:i", i=ids["ph"])
    before = (await n())[0][0]
    await sql("UPDATE qc_template_parameters SET display_order = display_order WHERE id=:i", i=ids["ph"])
    assert (await n())[0][0] == before                                                # nothing published changed: no new event
    await sql("UPDATE qc_template_parameters SET max_value = 7.4 WHERE id=:i", i=ids["ph"])
    assert (await _latest("product_release_spec", ids["ph"]))[1]["max"] == "7.4"
    await sql("UPDATE qc_templates SET name = :n WHERE id=:i", n=f"POVU-ALC release v2 {s}", i=ids["fg"])
    assert (await _latest("product_release_spec", ids["vis"]))[1]["template_name"] == f"POVU-ALC release v2 {s}"
    await sql("UPDATE qc_test_methods SET name = 'pH meter, 20 C' WHERE id=:i", i=ids["meth"])
    assert (await _latest("product_release_spec", ids["ph"]))[1]["method"] == "pH meter, 20 C"

    async with company_db(world["A"]) as db:                                           # snapshot lists the live lines
        await sequence_pending(db, world["A"])
        snap = await create_snapshot(db, world["A"])
        await db.commit()
        page = await snapshot_page(db, world["A"], uuid.UUID(snap["snapshot_id"]), "product_release_spec", 1)
    mine = [e for e in page["events"] if e["data"]["product_id"] == str(ids["prod"])]
    assert {e["data"]["attribute"] for e in mine} == {"pH", "Viscosity", "Appearance"}
    assert any(x["entity"] == "product_release_spec" and x["count"] >= 3 for x in snap["entities"])

    await sql("UPDATE qc_templates SET is_active = false WHERE id=:i", i=ids["fg"])     # a deactivated specification is withdrawn
    assert [(await _latest("product_release_spec", ids[k]))[0] for k in ("ph", "vis", "app")] == ["tombstone"] * 3
    await sql("UPDATE qc_templates SET is_active = true WHERE id=:i", i=ids["fg"])
    assert (await _latest("product_release_spec", ids["ph"]))[0] == "upsert"
    await sql("DELETE FROM qc_template_parameters WHERE id=:i", i=ids["app"])          # a removed line is a tombstone
    assert (await _latest("product_release_spec", ids["app"]))[0] == "tombstone"
    await sql("UPDATE qc_templates SET qc_type = 'IN_PROCESS' WHERE id=:i", i=ids["fg"])  # no longer a finished-product specification
    assert (await _latest("product_release_spec", ids["ph"]))[0] == "tombstone"


@DB
async def test_stock_balance_carries_the_lot_qc_status(world):
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import Material, MaterialType, UnitOfMeasure, Warehouse, WarehouseType
    s = world["s"]
    async with company_db(world["A"]) as db:
        m = Material(code=f"QS-RM-{s}", name="POVU-RM qc status", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        wh = Warehouse(code=f"QS{s}"[:20], name="POVU RM store", warehouse_type=WarehouseType.RAW_MATERIAL)
        db.add_all([m, wh])
        await db.flush()
        lot = Lot(lot_number=f"QS-L-{s}", material_id=m.id)
        db.add(lot)
        await db.flush()
        st = Stock(stock_type=StockType.MATERIAL, warehouse_id=wh.id, material_id=m.id, lot_id=lot.id, quantity_on_hand=100,
                   quantity_reserved=0, quantity_available=100)
        nolot = Stock(stock_type=StockType.MATERIAL, warehouse_id=wh.id, material_id=m.id, quantity_on_hand=5, quantity_reserved=0,
                      quantity_available=5)
        db.add_all([st, nolot])
        await db.commit()
        lot_id, stock_id, nolot_id = lot.id, st.id, nolot.id
    e = (await _latest("stock_balance", stock_id))[1]
    assert e["qc_status"] == "released" and e["is_blocked"] is False and e["lot_id"] == str(lot_id)
    assert (await _latest("stock_balance", nolot_id))[1]["qc_status"] is None            # no lot: no QC status
    async with client(world["buyer"]) as cb, client(world["qc"]) as cq:
        r = await cb.post(f"{G}/lots/{lot_id}/coa", json={"coa_number": "SUP-QS", "retest_date": (date.today() - timedelta(days=1)).isoformat()})
        assert r.status_code == 201
        assert str(lot_id) in (await cq.post(f"{G}/retest-sweep")).json()["quarantined"]
        e = (await _latest("stock_balance", stock_id))[1]
        assert e["qc_status"] == "quarantine" and e["is_blocked"] is True
        req = (await sql("SELECT id FROM retest_requests WHERE lot_id=:l", l=lot_id))[0][0]
        new = date.today() + timedelta(days=200)
        assert (await cq.post(f"{G}/retest-request/{req}/result", json={"result_passed": True, "new_retest_date": new.isoformat()})).status_code == 200
        e = (await _latest("stock_balance", stock_id))[1]
        assert e["qc_status"] == "released" and e["is_blocked"] is False
    # the status can also change without any stock row change: the lot update republishes its stock
    await sql("UPDATE lots SET qc_status = 'pending' WHERE id=:i", i=lot_id)
    assert (await _latest("stock_balance", stock_id))[1]["qc_status"] == "pending"
    # a stock movement keeps the status
    await sql("UPDATE stocks SET quantity_on_hand = 90, quantity_available = 90 WHERE id=:i", i=stock_id)
    e = (await _latest("stock_balance", stock_id))[1]
    assert e["qc_status"] == "pending" and float(e["quantity_on_hand"]) == 90
