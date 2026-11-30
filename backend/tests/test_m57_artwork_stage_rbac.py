"""M57.S01.T003 (audit D4): artwork/label approval stages are bound to roles (DB part needs ECO_DB=1).

Through the real app: a marketing approver cannot sign the R&D or Regulatory stage (403), each stage is signed by a holder of its
permission, the deciding user's id is stored, one user cannot sign two stages of the same asset, and the asset becomes
PRINT_READY only after the role-bound Print stage. Synthetic POVU home-care label only.
"""
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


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


def test_every_default_stage_has_a_permission():
    from app.models.brand_assets import APPROVAL_STAGES, STAGE_PERMISSION
    assert set(APPROVAL_STAGES) == set(STAGE_PERMISSION)


@DB
@pytest.mark.asyncio
async def test_stages_are_signed_by_their_roles_and_by_different_people():
    from sqlalchemy import select
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.brand_assets import AssetApprovalStage, BrandAsset
    from app.models.user import User

    s = uuid4().hex[:8]
    roles = {"mkt": ("marketing.view", "marketing.approve"), "rnd": ("npd.approve",), "qa": ("quality.approve",),
             "prod": ("production.approve",), "multi": ("npd.approve", "quality.approve", "marketing.approve")}
    async with AsyncSessionLocal() as db:
        users = {k: User(email=f"{k}-{s}@povu.example", username=f"ba{k}{s}", full_name=f"POVU {k}", hashed_password="x") for k in roles}
        db.add_all(users.values())
        await db.commit()
        U = {k: _as(users[k], *codes) for k, codes in roles.items()}
        ids = {k: u.id for k, u in users.items()}

    def who(k):
        app.dependency_overrides[get_current_user] = lambda: U[k]

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            who("mkt")
            r = await c.post("/api/v1/brand-assets/", json={"name": f"POVU AllClean 5 L back label {s}", "asset_type": "LABEL"})
            assert r.status_code == 201, r.text
            aid = r.json()["id"]
            stages = {x["stage_name"]: x for x in (await c.get(f"/api/v1/brand-assets/{aid}")).json()["approval_stages"]}
            assert stages["Regulatory"]["required_permission"] == "quality.approve"
            st = {k: v["id"] for k, v in stages.items()}

            for name in ("R&D",):                                           # marketing cannot sign R&D, nor reject it
                assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st[name]}/approve", json={})).status_code == 403
                assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st[name]}/reject", json={})).status_code == 403

            who("multi")                                                    # holds three stage rights, may sign only one
            assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['R&D']}/approve", json={})).status_code == 200
            r = await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['Regulatory']}/approve", json={})
            assert r.status_code == 403 and "different approver" in r.json()["detail"], r.text

            who("mkt")                                                      # marketing cannot sign Regulatory
            assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['Regulatory']}/approve", json={})).status_code == 403
            who("qa")
            assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['Regulatory']}/approve", json={})).status_code == 200
            who("mkt")
            assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['Marketing']}/approve", json={})).status_code == 200
            assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['Print']}/approve", json={})).status_code == 403
            assert (await c.get(f"/api/v1/brand-assets/{aid}")).json()["status"] != "PRINT_READY"
            who("prod")
            assert (await c.post(f"/api/v1/brand-assets/{aid}/stages/{st['Print']}/approve", json={})).status_code == 200
            assert (await c.get(f"/api/v1/brand-assets/{aid}")).json()["status"] == "PRINT_READY"

        async with AsyncSessionLocal() as db:
            rows = {x.stage_name: x for x in (await db.execute(
                select(AssetApprovalStage).where(AssetApprovalStage.asset_id == UUID(aid)))).scalars()}
            assert {k: v.approved_by_id for k, v in rows.items()} == {
                "R&D": ids["multi"], "Regulatory": ids["qa"], "Marketing": ids["mkt"], "Print": ids["prod"]}
            assert (await db.get(BrandAsset, UUID(aid))).status.value == "PRINT_READY"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
