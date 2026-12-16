"""M60 G7 / INT-123 (C4): PILOT production of a FormuLab release in the ERP. Disposable DB (ECO_DB=1), synthetic POVU data.

A PILOT order runs the imported DRAFT recipe; measurements with units/limits; QA approval publishes the immutable pilot_batch_result
(feed entity); approving the recipe for regular production needs a passed pilot or an audited QA waiver (same composition only);
the pilot output lot is quarantined; release decisions are published as formula_release_decision."""
import uuid
from datetime import date, datetime, timedelta, timezone

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)

R, P = "/api/v1/recipes", "/api/v1/production/orders"


async def _release(w, tag, *, approved_peer=False, qty_a="12.5", qty_b="87.5"):
    """A product with an imported (DRAFT) FormuLab release recipe, its materials in stock, warehouses."""
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.inventory import Stock, StockType
    from app.models.master import (Material, MaterialType, Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType)
    from app.models.recipe import Recipe, RecipeItem, RecipeStatus
    s = f"{w['s']}{tag}"
    async with company_db(w["A"]) as db:
        prod = Product(sku=f"POVU-DW-{s}", name=f"POVU dishwash {s}", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
        ma = Material(code=f"RM-A-{s}", name=f"POVU RM A {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        mb = Material(code=f"RM-B-{s}", name=f"POVU RM B {s}", material_type=MaterialType.RAW, uom=UnitOfMeasure.KG)
        src = Warehouse(code=f"RM{s}"[:20], name="POVU RM store", warehouse_type=WarehouseType.RAW_MATERIAL)
        dst = Warehouse(code=f"FG{s}"[:20], name="POVU FG store", warehouse_type=WarehouseType.FINISHED_GOODS)
        sa = ServiceAccount(name="FormuLab", client_id=f"fl-{s}", app="formulab", company_id=w["A"], scopes=[])
        db.add_all([prod, ma, mb, src, dst, sa])
        await db.flush()
        for m in (ma, mb):
            db.add(Stock(stock_type=StockType.MATERIAL, warehouse_id=src.id, material_id=m.id, quantity_on_hand=1000,
                         quantity_reserved=0, quantity_available=1000))

        async def recipe(version, status, qa, qb):
            r = Recipe(product_id=prod.id, version=version, name=f"POVU {version}", status=status, is_active=True)
            db.add(r)
            await db.flush()
            db.add_all([RecipeItem(recipe_id=r.id, material_id=ma.id, line_no=1, unit="kg", quantity=qa),
                        RecipeItem(recipe_id=r.id, material_id=mb.id, line_no=2, unit="kg", quantity=qb)])
            return r
        if approved_peer:
            await recipe("V1", RecipeStatus.APPROVED, "12.5", "87.5")
        rec = await recipe("FL2", RecipeStatus.DRAFT, qty_a, qty_b)
        now = datetime.now(timezone.utc)
        imp = FormulaReleaseImport(release_id=uuid.uuid4(), recipe_id=rec.id, product_id=prod.id, formula_id="f1",
                                   formula_code=f"F-{s}", version_id="v2", version_number=2, content_sha256="a" * 64,
                                   approver_subject="fl-approver", approver_user_id=w["qc"], approved_at=now, released_at=now,
                                   service_account_id=sa.id)
        db.add(imp)
        await db.commit()
        return {"prod": str(prod.id), "recipe": str(rec.id), "src": str(src.id), "dst": str(dst.id), "release_id": str(imp.release_id),
                "s": s, "imp": str(imp.id)}


async def _pilot_order(w, x, c_create, c_appr, c_run, qty="10", complete=True):
    now = datetime.now(timezone.utc)
    body = {"order_no": f"PIL-{x['s']}-{uuid.uuid4().hex[:4]}", "product_id": x["prod"], "recipe_id": x["recipe"],
            "planned_quantity": qty, "uom": "KG", "batch_no": f"PB-{x['s']}", "order_type": "PILOT",
            "target_warehouse_id": x["dst"], "source_warehouse_id": x["src"],
            "scheduled_start": now.isoformat(), "scheduled_end": (now + timedelta(hours=4)).isoformat()}
    r = await c_create.post(P + "/", json=body)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    assert r.json()["order_type"] == "PILOT"
    assert (await c_appr.post(f"{P}/{oid}/approve")).status_code == 200
    rel = await c_run.post(f"{P}/{oid}/release")
    assert rel.status_code == 200, rel.text
    assert (await c_run.post(f"{P}/{oid}/start")).status_code == 200
    if complete:
        done = await c_run.post(f"{P}/{oid}/complete", json={"actual_quantity": "9.5", "fg_lot_number": f"PLOT-{x['s']}"})
        assert done.status_code == 200, done.text
    return oid


GOOD = [{"attribute": "ph", "value": "6.8", "unit": "pH", "spec_min": "6.0", "spec_max": "7.5", "method": "meter"},
        {"attribute": "viscosity", "value": "1450", "unit": "mPa.s", "spec_min": "1200", "spec_max": "1800", "temperature_c": "25",
         "spindle": "S3", "speed": "30"},
        {"attribute": "density", "value": "1.04", "unit": "g/mL", "spec_min": "1.02", "spec_max": "1.06"},
        {"attribute": "appearance", "value": "clear green liquid", "in_spec": True}]


@DB
async def test_regular_order_cannot_use_a_draft_recipe_but_pilot_can(world):
    x = await _release(world, "a")
    now = datetime.now(timezone.utc)
    async with client(world["buyer"]) as cb, client(world["qc"]) as cq:
        body = {"order_no": f"REG-{x['s']}", "product_id": x["prod"], "recipe_id": x["recipe"], "planned_quantity": "10", "uom": "KG",
                "target_warehouse_id": x["dst"], "source_warehouse_id": x["src"], "scheduled_start": now.isoformat(),
                "scheduled_end": (now + timedelta(hours=4)).isoformat()}
        oid = (await cb.post(P + "/", json=body)).json()["id"]
        await cq.post(f"{P}/{oid}/approve")
        r = await cq.post(f"{P}/{oid}/release")
        assert r.status_code == 422 and "APPROVED" in r.text
        # a pilot of a recipe that is not a FormuLab release is refused
        bad = (await cb.post(P + "/", json={**body, "order_no": f"PIL-X-{x['s']}", "order_type": "PILOT",
                                            "recipe_id": str(uuid.uuid4())}))
        assert bad.status_code == 422


@DB
async def test_pilot_measurements_approval_publishes_result_and_quarantines_lot(world):
    x = await _release(world, "b")
    async with client(world["buyer"]) as cb, client(world["qc"]) as cq, client(world["qa"]) as qa:
        oid = await _pilot_order(world, x, cb, cq, cq)
        lot_q = (await sql("SELECT is_quarantine FROM lots WHERE lot_number=:l", l=f"PLOT-{x['s']}"))[0][0]
        assert lot_q is True                                                    # pilot output is never sellable stock
        # measurements: unit required with limits, no value = refused (absent, never 0), duplicates refused
        base = f"{R}/pilot/{oid}/measurements"
        assert (await cq.put(base, json={"measurements": [{"attribute": "ph", "value": "", "unit": "pH"}]})).status_code == 422
        assert (await cq.put(base, json={"measurements": [{"attribute": "ph", "value": "6.8", "spec_min": "6"}]})).status_code == 422
        assert (await cq.put(base, json={"measurements": [GOOD[0], GOOD[0]]})).status_code == 422
        ok = await cq.put(base, json={"measurements": GOOD, "scrap_qty": "0.3", "scrap_uom": "kg", "scrap_reason": "line flush"})
        assert ok.status_code == 200, ok.text
        assert [m.get("in_spec") for m in ok.json()["measurements"]] == [True, True, True, True]
        # approval: needs measurements; creator cannot approve; passed_with_deviations needs a note; unknown verdict refused
        assert (await qa.post(f"{R}/pilot/{oid}/approve", json={"verdict": "great"})).status_code == 422
        assert (await qa.post(f"{R}/pilot/{oid}/approve", json={"verdict": "passed_with_deviations"})).status_code == 422
        assert (await cb.post(f"{R}/pilot/{oid}/approve", json={"verdict": "passed"})).status_code == 403   # buyer created the order
        res = await qa.post(f"{R}/pilot/{oid}/approve", json={"verdict": "passed"})
        assert res.status_code == 200, res.text
        out = res.json()
        assert out["release_id"] == x["release_id"] and out["verdict"] == "passed" and out["yield_pct"] == "95.00"
        assert out["actual"] == {"value": "9.500", "unit": "KG"} and out["scrap"] == {"value": "0.300", "unit": "kg"}
        assert out["approver"]["subject"].startswith("erp-user:") and out["approver"]["role"]
        assert out["approved_at"].endswith("Z") and len(out["measurements"]) == 4
        # closed and immutable
        assert (await cq.put(base, json={"measurements": GOOD})).status_code == 409
        assert (await qa.post(f"{R}/pilot/{oid}/approve", json={"verdict": "passed"})).status_code == 409
        # published as feed entity pilot_batch_result keyed by the result id, data echoes release_id
        ev = await sql("SELECT entity, op, data->>'release_id', data->>'verdict' FROM sync_change_events WHERE entity='pilot_batch_result' "
                       "AND data->>'release_id'=:r", r=x["release_id"])
        assert ev == [("pilot_batch_result", "upsert", x["release_id"], "passed")]
        # the gate now holds, and approving the recipe is no longer blocked by the pilot
        gate = (await qa.get(f"{R}/{x['recipe']}/pilot-gate")).json()
        assert gate["pilot_passed"] is True and gate["satisfied"] is True


@DB
async def test_out_of_spec_measurement_cannot_be_passed_and_failed_pilot_does_not_open_the_gate(world):
    x = await _release(world, "c")
    async with client(world["buyer"]) as cb, client(world["qc"]) as cq, client(world["qa"]) as qa:
        oid = await _pilot_order(world, x, cb, cq, cq)
        bad = [{**GOOD[0], "value": "9.1"}, GOOD[1]]
        r = await cq.put(f"{R}/pilot/{oid}/measurements", json={"measurements": bad})
        assert r.json()["measurements"][0]["in_spec"] is False
        assert (await qa.post(f"{R}/pilot/{oid}/approve", json={"verdict": "passed"})).status_code == 422
        assert (await qa.post(f"{R}/pilot/{oid}/approve", json={"verdict": "failed"})).status_code == 200
        gate = (await qa.get(f"{R}/{x['recipe']}/pilot-gate")).json()
        assert gate["pilot_passed"] is False and gate["satisfied"] is False and gate["pilot_results"][0]["verdict"] == "failed"
        # recipe approval blocked by the precondition (409 pilot_required) before any other check passes
        assert (await qa.post(f"{R}/{x['recipe']}/approve")).status_code in (401, 403, 409)


@DB
async def test_qa_waiver_only_for_unchanged_composition_with_reason_and_audit_then_decision_published(world):
    changed = await _release(world, "d", approved_peer=True, qty_a="13.0", qty_b="87.0")
    same = await _release(world, "e", approved_peer=True)
    async with client(world["qa"]) as qa:
        assert (await qa.post(f"{R}/{same['recipe']}/pilot-waiver", json={"reason": "short"})).status_code == 422
        r = await qa.post(f"{R}/{changed['recipe']}/pilot-waiver", json={"reason": "supplier swap, equivalent specification"})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "waiver_not_allowed"
        ok = await qa.post(f"{R}/{same['recipe']}/pilot-waiver", json={"reason": "supplier swap, equivalent specification"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["reason"] and ok.json()["role"] and ok.json()["at"].endswith("Z")
        assert (await qa.post(f"{R}/{same['recipe']}/pilot-waiver", json={"reason": "supplier swap, equivalent specification"})).status_code == 409
        gate = (await qa.get(f"{R}/{same['recipe']}/pilot-gate")).json()
        assert gate["satisfied"] is True and gate["pilot_passed"] is False and gate["waiver"]["reason"]
    assert (await sql("SELECT count(*) FROM audit_logs WHERE event_type='PILOT_WAIVED' AND target_id=:r", r=same["release_id"]))[0][0] == 1
    ev = await sql("SELECT data->>'status', data->'pilot_waiver'->>'reason' FROM sync_change_events WHERE entity='formula_release_decision' "
                   "AND data->>'release_id'=:r ORDER BY id DESC LIMIT 1", r=same["release_id"])
    assert ev[0][0] == "imported" and "supplier swap" in ev[0][1]
    # rejecting a release: recipe goes OBSOLETE and FormuLab sees status rejected with the reason
    async with client(world["qa"]) as qa:
        rej = await qa.post(f"{R}/{changed['recipe']}/reject-release", json={"reason": "composition not accepted"})
        assert rej.status_code == 200 and rej.json()["status"] == "rejected"
    ev = await sql("SELECT data->>'status', data->>'reason' FROM sync_change_events WHERE entity='formula_release_decision' "
                   "AND data->>'release_id'=:r ORDER BY id DESC LIMIT 1", r=changed["release_id"])
    assert ev[0] == ("rejected", "composition not accepted")
