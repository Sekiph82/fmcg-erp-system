"""M60 G7 / INT-122 (C3): approved claims of a product, versioned from FormuLab releases, routed to the shop text, marketing AI
copy (guard), label-text update request, and flags when a claim is withdrawn. Disposable DB (ECO_DB=1), synthetic POVU data."""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)
from test_m60_g7_pilot_db import _release

R = "/api/v1/recipes"
PROFILE = SimpleNamespace(terminology={}, banned_terms=[], evidence=[], claim_terms=["kills", "removes"])


async def _apply(w, x, doc, minutes=0):
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.services import claims_service
    async with company_db(w["A"]) as db:
        imp = await db.get(FormulaReleaseImport, uuid.UUID(x["imp"]))
        when = imp.released_at + timedelta(minutes=minutes)
        if minutes:
            imp.released_at = when
        out = await claims_service.apply_release(db, uuid.UUID(x["prod"]), imp.release_id, doc, when)
        await db.commit()
        return out


@DB
async def test_claims_follow_the_latest_release_and_withdrawal_flags_every_use(world):
    from app.models.cms import CsBrandProfile, CsDraft
    from app.models.master import Product
    from app.services import claims_service, content_studio_service as cs
    x = await _release(world, "cl")
    async with company_db(world["A"]) as db:         # existing product text and an approved social draft that use the claims
        (await db.get(Product, uuid.UUID(x["prod"]))).description = "Dishwash liquid. Kills 99.9% of germs. Gentle on hands."
        prof = CsBrandProfile(key=f"m60-{world['s']}-cl", name="POVU", voice="plain", banned_terms=[], terminology={}, claim_terms=[], evidence=[], asset_ids=[])
        db.add(prof)
        await db.flush()
        db.add(CsDraft(profile_id=prof.id, channel="social", template="announcement", brief="x" * 12, body="New POVU dishwash: kills 99.9% of germs!",
                       engine="rules", findings=[], history=[], status="APPROVED", created_by="a"))
        await db.commit()
    r1 = await _apply(world, x, {"approved_claim_details": [
        {"claim": "Kills 99.9% of germs", "status": "supported"},
        {"claim": "Removes grease in cold water", "status": "supported_with_conditions", "conditions": ["light soiling"]}],
        "approved_claims": ["Kills 99.9% of germs", "Removes grease in cold water"]})
    assert sorted(r1["added"]) == ["Kills 99.9% of germs", "Removes grease in cold water"] and r1["withdrawn"] == []
    async with client(world["qc"]) as c:
        got = (await c.get(f"{R}/product/{x['prod']}/claims")).json()
        assert [g["claim"] for g in got] == ["Kills 99.9% of germs", "Removes grease in cold water"]
        assert got[1]["detail"] == "supported_with_conditions" and got[1]["conditions"] == ["light soiling"]
        flags = (await c.get(f"{R}/claims/flags")).json()
        assert [f["kind"] for f in flags if f["product_id"] == x["prod"]] == ["label_text_update"]     # (c) label text request

    async with company_db(world["A"]) as db:
        g = await claims_service.guard_sets(db)
        approved_text = await claims_service.approved_texts(db, [uuid.UUID(x["prod"])])
    assert approved_text == ["Kills 99.9% of germs", "Removes grease in cold water"]
    # (b) AI copy guard: approved claim passes, an invented claim is an error, no claim at all passes
    ok = cs.review(PROFILE, "Kills 99.9% of germs.", "web", g)[1]
    assert ok == []
    bad = cs.review(PROFILE, "Removes 100% of stains. Sold in 500 ml bottles.", "web", g)[1]
    assert [f["code"] for f in bad] == ["unapproved_claim"]
    # (a) shop text: an unapproved claim sentence is dropped
    assert claims_service.public_text("Dishwash liquid. Kills 99.9% of germs. Best in the world.", g) == "Dishwash liquid. Kills 99.9% of germs."

    # release 2 drops the germs claim: it is withdrawn, its uses flagged, label update requested again
    r2 = await _apply(world, x, {"approved_claim_details": [{"claim": "Removes grease in cold water", "status": "supported"}]}, minutes=5)
    assert r2["withdrawn"] == ["Kills 99.9% of germs"] and r2["changed"] == ["Removes grease in cold water"]
    async with client(world["qc"]) as c:
        assert [g_["claim"] for g_ in (await c.get(f"{R}/product/{x['prod']}/claims")).json()] == ["Removes grease in cold water"]
        assert any(g_["status"] == "withdrawn" for g_ in (await c.get(f"{R}/product/{x['prod']}/claims", params={"include_withdrawn": "true"})).json())
        flags = [f for f in (await c.get(f"{R}/claims/flags")).json() if f["product_id"] == x["prod"] and f["kind"] == "withdrawn_use"]
        assert {f["surface"] for f in flags} == {"shop", "social", "label"}
        assert (await c.post(f"{R}/claims/flags/{flags[0]['id']}/resolve")).status_code == 200
    assert (await sql("SELECT count(*) FROM nc_notifications WHERE reference_type='product_claim' AND reference_id LIKE :r", r=f"withdrawn:{x['prod']}%"))[0][0] >= 1
    async with company_db(world["A"]) as db:
        g2 = await claims_service.guard_sets(db)
    assert [f["code"] for f in cs.review(PROFILE, "Kills 99.9% of germs.", "web", g2)[1]] == ["withdrawn_claim"]
    # an OLDER release arriving late must not overwrite the latest claims
    async with company_db(world["A"]) as db:
        late = await claims_service.apply_release(db, uuid.UUID(x["prod"]), uuid.uuid4(), {"approved_claims": ["Old claim"]},
                                                  datetime.now(timezone.utc) - timedelta(days=30))
        await db.commit()
    assert late == {"applied": False, "reason": "older_release"}


@DB
async def test_content_studio_generation_and_approval_use_the_claims_guard(world):
    from app.models.cms import CsBrandProfile
    x = await _release(world, "cs")
    await _apply(world, x, {"approved_claims": ["Gentle on hands"]})
    async with company_db(world["A"]) as db:
        prof = CsBrandProfile(key=f"m60-{world['s']}-cs", name="POVU", voice="plain", banned_terms=[], terminology={},
                              claim_terms=["gentle", "best"], evidence=[], asset_ids=[])
        db.add(prof)
        await db.commit()
        pid = str(prof.id)
    async with client(world["buyer"]) as c, client(world["qc"]) as c2:
        d = await c.post("/api/v1/content-studio/drafts", json={"profile_id": pid, "channel": "web", "template": "announcement",
                                                                "brief": "Gentle on hands and the best in the world"})
        assert d.status_code == 201, d.text
        codes = [f["code"] for f in d.json()["findings"]]
        assert "unapproved_claim" in codes                                  # "best in the world" is not an approved claim
        did = d.json()["id"]
        ed = await c.patch(f"/api/v1/content-studio/drafts/{did}", json={"body": "Gentle on hands."})
        assert ed.status_code == 200 and not [f for f in ed.json()["findings"] if f["level"] == "error"]
        assert (await c.post(f"/api/v1/content-studio/drafts/{did}/submit")).status_code == 200
        dec = await c2.post(f"/api/v1/content-studio/drafts/{did}/decide", json={"ok": True})
        assert dec.status_code == 200, dec.text
