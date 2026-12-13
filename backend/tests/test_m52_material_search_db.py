"""The materials search reaches every material, not only the first page (M52 walk, 2026-12-13), on a disposable PostgreSQL (M52_DB=1).

The materials page loaded 500 materials and searched them in the browser: a plant with more materials than that could not find the
newer ones (codes sorting after the first 500), so they could be neither opened nor deleted. The list endpoint now takes `search`
and matches code or name over all active materials. Synthetic POVU data only.
"""
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_search_finds_a_material_past_the_first_page():
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.master import Material, MaterialType

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        # 30 materials whose codes sort first, then the one searched for; a page of 10 holds none of the latter
        db.add_all([Material(code=f"A-{s}-{i:02d}", name=f"POVU fragrance base {i:02d}", material_type=MaterialType.RAW) for i in range(30)])
        db.add(Material(code=f"Z-{s}", name=f"POVU surfactant {s}", material_type=MaterialType.RAW))
        db.add(Material(code=f"Z-{s}-OLD", name=f"POVU surfactant {s} old", material_type=MaterialType.RAW, is_active=False))
        await db.commit()

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid.uuid4(), is_superuser=True, is_active=True)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            by_name = (await c.get("/api/v1/materials/", params={"limit": 10, "search": f"surfactant {s}"})).json()
            assert [m["code"] for m in by_name] == [f"Z-{s}"]          # found by name; the inactive one stays out
            by_code = (await c.get("/api/v1/materials/", params={"limit": 10, "search": f"z-{s}"})).json()
            assert [m["code"] for m in by_code] == [f"Z-{s}"]          # code match ignores case
            both = (await c.get("/api/v1/materials/", params={"limit": 10, "search": f"Z-{s}", "include_inactive": True})).json()
            assert [m["code"] for m in both] == [f"Z-{s}", f"Z-{s}-OLD"]
            first = (await c.get("/api/v1/materials/", params={"limit": 10, "search": f"-{s}-"})).json()
            assert len(first) == 10 and all(m["code"].startswith(f"A-{s}-") for m in first)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
