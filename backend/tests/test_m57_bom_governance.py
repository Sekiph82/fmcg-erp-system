"""M57.S01.T001 BOM governance through the real app (DB part needs ECO_DB=1, a disposable PostgreSQL).

Frozen versions: once a BOM is APPROVED its header (except ending the effectivity) and its lines can no longer change; the
change path is clone -> new DRAFT version. Four-eyes: the author cannot approve their own BOM, the approver cannot release it,
and the reviewer is recorded (audit D7). Synthetic POVU home-care data only.
"""
import os
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ALL = ("bom.view", "bom.create", "bom.edit", "bom.delete", "bom.approve", "bom.release")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _as(user, *codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name, is_superuser=False,
                           is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


@DB
@pytest.mark.asyncio
async def test_frozen_bom_versions_and_four_eyes_lifecycle():
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.bom import AdvancedBOM, AdvancedBOMLine
    from app.models.user import User

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        users = {k: User(email=f"{k}-{s}@povu.example", username=f"bom{k}{s}", full_name=f"POVU {k}", hashed_password="x")
                 for k in ("author", "reviewer", "releaser")}
        db.add_all(users.values())
        await db.commit()
        U = {k: _as(u, *ALL) for k, u in users.items()}
        ids = {k: u.id for k, u in users.items()}

    def who(k):
        app.dependency_overrides[get_current_user] = lambda: U[k]

    line = {"line_no": 1, "item_name": "POVU surfactant base", "required_qty": "120", "required_uom": "KG"}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            who("author")
            r = await c.post("/api/v1/bom", json={"bom_name": f"POVU dishwash liquid 500 ml {s}", "version_no": "1"})
            assert r.status_code == 201, r.text
            bid = r.json()["id"]
            r = await c.post(f"/api/v1/bom/{bid}/lines", json=line)
            assert r.status_code == 201, r.text
            lid = r.json()["id"]
            assert (await c.patch(f"/api/v1/bom/lines/{lid}", json={"required_qty": "125"})).status_code == 200

            assert (await c.post(f"/api/v1/bom/{bid}/advance")).json()["lifecycle"] == "UNDER_REVIEW"
            assert (await c.patch(f"/api/v1/bom/lines/{lid}", json={"required_qty": "124"})).status_code == 200  # still editable in review

            r = await c.post(f"/api/v1/bom/{bid}/advance")                  # author approving own BOM
            assert r.status_code == 403 and "authored" in r.json()["detail"], r.text

            who("reviewer")
            r = await c.post(f"/api/v1/bom/{bid}/advance")
            assert r.status_code == 200 and r.json()["lifecycle"] == "APPROVED", r.text

            # frozen from APPROVED on: lines and header cannot change, even for the reviewer
            assert (await c.patch(f"/api/v1/bom/lines/{lid}", json={"required_qty": "1"})).status_code == 409
            assert (await c.delete(f"/api/v1/bom/lines/{lid}")).status_code == 409
            assert (await c.post(f"/api/v1/bom/{bid}/lines", json={**line, "line_no": 2})).status_code == 409
            assert (await c.patch(f"/api/v1/bom/{bid}", json={"base_qty": "1"})).status_code == 409
            assert (await c.patch(f"/api/v1/bom/{bid}", json={"effective_to": "2099-12-31"})).status_code == 200

            r = await c.post(f"/api/v1/bom/{bid}/advance")                  # approver releasing
            assert r.status_code == 403 and "approved" in r.json()["detail"], r.text

            who("releaser")
            r = await c.post(f"/api/v1/bom/{bid}/advance")
            assert r.status_code == 200 and r.json()["lifecycle"] == "RELEASED", r.text
            assert (await c.delete(f"/api/v1/bom/lines/{lid}")).status_code == 409

            # the change path: clone to a new DRAFT version, which is editable again
            r = await c.post(f"/api/v1/bom/{bid}/clone", params={"new_version": "2"})
            assert r.status_code == 200 and r.json()["lifecycle"] == "DRAFT", r.text
            new_id = r.json()["id"]
            new_lines = (await c.get(f"/api/v1/bom/{new_id}/lines")).json()
            assert len(new_lines) == 1
            assert (await c.patch(f"/api/v1/bom/lines/{new_lines[0]['id']}", json={"required_qty": "130"})).status_code == 200

            assert (await c.post(f"/api/v1/bom/{uuid4()}/lines", json=line)).status_code == 404

        async with AsyncSessionLocal() as db:
            bom = await db.get(AdvancedBOM, UUID(bid))
            assert bom.created_by_id == ids["author"]
            assert bom.reviewed_by_id == ids["reviewer"] and bom.approved_by_id == ids["reviewer"]
            assert bom.released_by_id == ids["releaser"]
            frozen = await db.get(AdvancedBOMLine, UUID(lid))
            assert frozen.required_qty == Decimal("124")                    # the refused edits left the released line untouched
    finally:
        app.dependency_overrides.pop(get_current_user, None)
