"""M60 G7 / INT-120..122 (C1, C2): what FormuLab reads and sends. Disposable DB (ECO_DB=1), synthetic POVU data.

lot feed data carries retest_date / retest_overdue / qc_status through quarantine and release; the CoA is feed entity coa_result;
a reviewed stability study arrives by command formula_release.stability_result (idempotent, conflict-safe, visible on recipe and
product); the final-SDS artifact of a release becomes the product's SDS record."""
import copy
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from test_m60_g7_pilot_db import _release
from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)

FIX = Path(__file__).resolve().parents[2] / "contracts" / "v1" / "fixtures" / "valid"
G, R = "/api/v1/shelf-life", "/api/v1/recipes"


async def _last_lot_event(lot_id):
    rows = await sql("SELECT data FROM sync_change_events WHERE entity='lot' AND record_id=:i ORDER BY id DESC LIMIT 1", i=lot_id)
    return rows[0][0]


@DB
async def test_lot_feed_shows_retest_and_qc_status_and_coa_is_published(world):
    from app.models.inventory import Lot
    from app.models.master import Material, MaterialType
    async with company_db(world["A"]) as db:
        m = Material(code=f"CH-RM-{world['s']}", name="POVU-RM chain", material_type=MaterialType.RAW)
        db.add(m)
        await db.flush()
        lot = Lot(lot_number=f"CH-L-{world['s']}", material_id=m.id)
        db.add(lot)
        await db.commit()
        lot_id = lot.id
    assert (await _last_lot_event(lot_id))["qc_status"] == "released"
    async with client(world["buyer"]) as cb, client(world["qc"]) as cq:
        r = await cb.post(f"{G}/lots/{lot_id}/coa", json={"coa_number": "SUP-9", "retest_date": (date.today() - timedelta(days=1)).isoformat(),
                                                           "results": [{"attribute": "purity", "value": "98.6", "unit": "%", "spec_min": "98"}]})
        assert r.status_code == 201
        ev = await _last_lot_event(lot_id)
        assert ev["retest_date"] == (date.today() - timedelta(days=1)).isoformat() and ev["qc_status"] == "released"
        coa = await sql("SELECT data FROM sync_change_events WHERE entity='coa_result' AND data->>'lot_id'=:l ORDER BY id DESC LIMIT 1", l=str(lot_id))
        assert coa[0][0]["coa_number"] == "SUP-9" and coa[0][0]["results"][0]["in_spec"] is True
        assert str(lot_id) in (await cq.post(f"{G}/retest-sweep")).json()["quarantined"]
        ev = await _last_lot_event(lot_id)
        assert ev["qc_status"] == "quarantine" and ev["retest_overdue"] is True and ev["is_quarantine"] is True
        req = (await sql("SELECT id FROM retest_requests WHERE lot_id=:l", l=lot_id))[0][0]
        new = date.today() + timedelta(days=300)
        assert (await cq.post(f"{G}/retest-request/{req}/result", json={"result_passed": True, "new_retest_date": new.isoformat()})).status_code == 200
        ev = await _last_lot_event(lot_id)
        assert ev["qc_status"] == "released" and ev["retest_overdue"] is False and ev["retest_date"] == new.isoformat()
    async with client(world["qc"]) as cq:     # a failed retest is `rejected`
        async with company_db(world["A"]) as db:
            lot2 = Lot(lot_number=f"CH-L2-{world['s']}", material_id=m.id)
            db.add(lot2)
            await db.commit()
            lot2_id = lot2.id
        await cq.post(f"{G}/lots/{lot2_id}/coa", json={"retest_date": date.today().isoformat()})
        await cq.post(f"{G}/retest-sweep")
        req2 = (await sql("SELECT id FROM retest_requests WHERE lot_id=:l", l=lot2_id))[0][0]
        await cq.post(f"{G}/retest-request/{req2}/result", json={"result_passed": False})
        assert (await _last_lot_event(lot2_id))["qc_status"] == "rejected"
    for e in ("coa_result", "pilot_batch_result", "formula_release_decision"):
        from app.services.ecosystem_feed import FEED_ENTITIES
        assert e in FEED_ENTITIES


def _stab(release_id, **kw):
    p = json.loads((FIX / "stability_study_result_payload.json").read_text(encoding="utf-8"))
    p["release_id"] = release_id
    p.update(kw)
    return p


@DB
async def test_stability_study_command_is_idempotent_conflict_safe_and_visible(world):
    from app.services import ecosystem_commands as cmds
    from app.services.formula_chain_service import apply_stability_result
    assert cmds.RIGHTS["formula_release.stability_result"] == "quality.create"
    x = await _release(world, "st")
    svc = SimpleNamespace(company_id=world["A"], id=uuid.uuid4())
    p = _stab(x["release_id"])
    async with company_db(world["A"]) as db:
        first = await cmds._apply(db, {"type": "formula_release.stability_result", "payload": p}, svc, SimpleNamespace(id=world["qc"]))   # G2: _apply takes the user object
        assert first["status"] == "applied" and first["entity"] == "formula_release"
        again = await apply_stability_result(db, copy.deepcopy(p), svc, world["qc"])
        assert again == first["record_id"]                                                      # idempotent
        for bad, code in (({**p, "conclusion": "different"}, "study_conflict"),
                          (_stab(str(uuid.uuid4())), "unknown_release"),
                          (_stab(x["release_id"], study_id="s2", results=[{**p["results"][0], "condition_code": "NOPE"}]), "unknown_condition_or_time_point")):
            with pytest.raises(HTTPException) as e:
                await apply_stability_result(db, bad, svc, world["qc"])
            assert e.value.detail["code"] == code
        with pytest.raises(HTTPException):                                                      # contract-invalid payload
            await apply_stability_result(db, {**p, "study_id": "s3", "results": [{**p["results"][0], "pass_fail": "maybe"}]}, svc, world["qc"])
        await db.commit()
    async with client(world["qc"]) as c:
        studies = (await c.get(f"{R}/{x['recipe']}/stability")).json()
        assert len(studies) == 1 and studies[0]["study_id"] == "stab-2026-014" and studies[0]["results"][0]["pass_fail"] == "pass"
        assert studies[0]["conclusion"] and studies[0]["conditions"][0]["code"] == "LT25"
        prod = (await c.get(f"{R}/product/{x['prod']}/stability")).json()
        assert prod[0]["formula_code"].startswith("F-") and prod[0]["version_number"] == 2


@DB
async def test_corrected_stability_study_supersedes_the_earlier_one_once_contract_180(world):
    from app.services.formula_chain_service import apply_stability_result
    x = await _release(world, "sup")
    svc = SimpleNamespace(company_id=world["A"], id=uuid.uuid4())
    p = _stab(x["release_id"])
    fix = _stab(x["release_id"], study_id="stab-2026-015", conclusion="Corrected: viscosity re-measured at 25 C.")
    async with company_db(world["A"]) as db:
        await apply_stability_result(db, p, svc, world["qc"])
        for bad, code in (({**fix, "supersedes_study_id": "stab-2026-015"}, "invalid_supersedes"),
                          ({**fix, "supersedes_study_id": "never-sent"}, "unknown_study")):
            with pytest.raises(HTTPException) as e:
                await apply_stability_result(db, bad, svc, world["qc"])
            assert e.value.detail["code"] == code
        new_id = await apply_stability_result(db, {**fix, "supersedes_study_id": "stab-2026-014"}, svc, world["qc"])
        assert await apply_stability_result(db, {**fix, "supersedes_study_id": "stab-2026-014"}, svc, world["qc"]) == new_id   # idempotent
        third = _stab(x["release_id"], study_id="stab-2026-016", supersedes_study_id="stab-2026-014")
        with pytest.raises(HTTPException) as e:                                                 # a study is superseded once
            await apply_stability_result(db, third, svc, world["qc"])
        assert e.value.detail["code"] == "study_already_superseded"
        await db.commit()
    async with client(world["qc"]) as c:
        studies = {s["study_id"]: s for s in (await c.get(f"{R}/{x['recipe']}/stability")).json()}
        assert studies["stab-2026-014"]["superseded"] is True and studies["stab-2026-014"]["conclusion"]      # old content kept
        assert studies["stab-2026-015"]["superseded"] is False and studies["stab-2026-015"]["supersedes_study_id"] == "stab-2026-014"


@DB
async def test_release_sds_artifact_becomes_the_product_sds_record(world):
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.master import Product
    from app.services.formula_import import _link_sds
    x = await _release(world, "sd")
    art = uuid.uuid4()
    sha = uuid.uuid4().hex + uuid.uuid4().hex
    await sql("INSERT INTO ecosystem_artifacts (id, content_sha256, byte_size, media_type, file_name, kind, status) "
              "VALUES (:i, :s, 1234, 'application/pdf', 'POVU-DW-SDS.pdf', 'sds', 'READY')", i=art, s=sha)
    doc = {"released_at": "2026-12-10T08:00:00.000Z",
           "artifacts": [{"artifact_id": str(art), "media_type": "application/pdf", "byte_size": 1234, "content_sha256": sha,
                          "file_name": "POVU-DW-SDS.pdf", "kind": "sds", "language": "sw", "revision_date": "2026-12-01"},
                         {"artifact_id": str(uuid.uuid4()), "media_type": "application/pdf", "byte_size": 1, "content_sha256": "b" * 64,
                          "file_name": "lab.pdf", "kind": "lab_report"}]}
    async with company_db(world["A"]) as db:
        imp = (await db.execute(__import__("sqlalchemy").select(FormulaReleaseImport).where(FormulaReleaseImport.id == uuid.UUID(x["imp"])))).scalar_one()
        prod = await db.get(Product, uuid.UUID(x["prod"]))
        await _link_sds(db, doc, prod, imp)
        await _link_sds(db, doc, prod, imp)               # same file again: skipped, no failure, no second row
        await db.commit()
    async with client(world["qc"]) as c:
        rows = (await c.get("/api/v1/shelf-life/sds", params={"product_id": x["prod"], "history": "true"})).json()
    assert len(rows) == 1 and rows[0]["source"] == "formulab" and rows[0]["language"] == "sw" and rows[0]["revision_date"] == "2026-12-01"
    assert rows[0]["artifact_id"] == str(art) and rows[0]["content_sha256"] == sha and rows[0]["review_due_date"] == "2029-12-01"
