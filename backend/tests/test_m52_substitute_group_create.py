"""M52 G31: creating a BOM substitute group answered 500 (the response serialised the not-loaded `substitutes` relationship:
MissingGreenlet in the async session), so no substitute group could be created from the UI or the API.
DB part needs ECO_DB=1 and DATABASE_URL to a disposable, migrated PostgreSQL. Synthetic POVU data only."""
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires a disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


@DB
@pytest.mark.asyncio
async def test_create_substitute_group_then_add_a_substitute():
    from app.core.deps import get_current_user
    from app.main import app

    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in ("bom.view", "bom.create", "bom.edit")]
    user = SimpleNamespace(id=uuid4(), username="m52_sub_planner", email="planner@povu-demo.example.com", full_name="POVU planner",
                           is_superuser=False, is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])
    app.dependency_overrides[get_current_user] = lambda: user
    s = uuid4().hex[:8]
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/api/v1/bom/substitute-groups", json={"group_name": f"POVU surfactants {s}", "policy": "BOTH_REQUIRED"})
            assert r.status_code == 201, r.text
            gid = r.json()["id"]
            assert r.json()["substitutes"] == []
            r = await c.post("/api/v1/bom/substitutes", json={"group_id": gid, "item_type": "MATERIAL", "item_name": f"POVU LABSA 96% {s}"})
            assert r.status_code == 201, r.text
            groups = (await c.get("/api/v1/bom/substitute-groups")).json()
            mine = next(g for g in groups if g["id"] == gid)
            assert [x["item_name"] for x in mine["substitutes"]] == [f"POVU LABSA 96% {s}"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@DB
@pytest.mark.asyncio
async def test_substitution_request_created_and_decided_by_someone_else():
    # creating the request answered 500 too (its response lists `decisions` and `substitute`, not loaded after the insert)
    from app.core.deps import get_current_user
    from app.main import app

    codes = ("bom.view", "bom.create", "bom.edit", "bom.approve", "quality.approve", "materials.view", "materials.create")

    from app.db.session import AsyncSessionLocal
    from app.models.user import User

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:   # real users: records keep created_by foreign keys
        rows = {n: User(email=f"{n}-{s}@povu-demo.example.com", username=f"{n}{s}", full_name=f"POVU {n}", hashed_password="x") for n in ("requester", "planner")}
        db.add_all(rows.values())
        await db.commit()

    def person(u):
        perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
        return SimpleNamespace(id=u.id, username=u.username, email=u.email, full_name=u.full_name, is_superuser=False,
                               is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])
    requester, planner = person(rows["requester"]), person(rows["planner"])
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", follow_redirects=True) as c:
            app.dependency_overrides[get_current_user] = lambda: requester
            async def made(url, body):
                r = await c.post(url, json=body)
                assert r.status_code == 201, f"{url}: {r.status_code} {r.text[:300]}"
                return r.json()["id"]
            m1 = await made("/api/v1/materials", {"code": f"M52-SA-{s}", "name": f"POVU SLES {s}", "material_type": "RAW"})
            m2 = await made("/api/v1/materials", {"code": f"M52-SB-{s}", "name": f"POVU LABSA {s}", "material_type": "RAW"})
            grp = await made("/api/v1/bom/substitute-groups", {"group_name": f"POVU surfactants {s}", "policy": "BOTH_REQUIRED"})
            bom = await made("/api/v1/bom", {"bom_name": f"POVU dish soap {s}"})
            line = await c.post(f"/api/v1/bom/{bom}/lines", json={"line_no": 1, "item_type": "MATERIAL", "item_id": m1, "item_name": f"POVU SLES {s}",
                                                                  "required_qty": "100", "required_uom": "KG", "substitute_group_id": grp, "substitution_policy": "BOTH_REQUIRED"})
            assert line.status_code == 201, line.text
            sub = await c.post("/api/v1/bom/substitutes", json={"group_id": grp, "item_type": "MATERIAL", "item_id": m2, "item_name": f"POVU LABSA {s}"})
            assert sub.status_code == 201, sub.text
            r = await c.post("/api/v1/bom/substitution-requests", json={"bom_id": bom, "bom_line_id": line.json()["id"], "substitute_id": sub.json()["id"],
                                                                         "target_qty": "100", "context_reference": f"M52-SUB-{s}", "reason": "POVU SLES shortage"})
            assert r.status_code == 201, r.text
            assert r.json()["decisions"] == [] and r.json()["substitute"]["id"] == sub.json()["id"]
            rid = r.json()["id"]
            assert (await c.post(f"/api/v1/bom/substitution-requests/{rid}/planner-decision", json={"decision": "APPROVED", "reason": "own request"})).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: planner
            d = await c.post(f"/api/v1/bom/substitution-requests/{rid}/planner-decision", json={"decision": "APPROVED", "reason": "POVU checked, equivalent"})
            assert d.status_code == 200, d.text
            assert [x["approver_role"] for x in d.json()["decisions"]] == ["PLANNER"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)
