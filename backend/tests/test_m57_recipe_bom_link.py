"""M57.S01.T002 (audit E1) recipe <-> BOM linkage through the real app (needs ECO_DB=1, a disposable PostgreSQL).

The recipe stays the production source and links one exact immutable BOM version of its own product; every production order
writer gets that link as a snapshot (database trigger), and a snapshot never changes. Synthetic POVU home-care data only.
"""
import os
from datetime import datetime, timezone
from uuid import uuid4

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


@DB
@pytest.mark.asyncio
async def test_recipe_links_frozen_bom_and_orders_snapshot_it():
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.bom import AdvancedBOM, BOMLifecycle
    from app.models.master import Material, MaterialType, Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.production import ProductionOrder
    from app.models.recipe import Recipe, RecipeItem
    from app.models.user import User

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        user = User(email=f"rb-{s}@povu.example", username=f"rb{s}", full_name="POVU planner", hashed_password="x",
                    is_superuser=True)
        dish = Product(sku=f"POVU-DISH-500-{s}", name=f"POVU dishwash liquid 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                       uom=UnitOfMeasure.PCS)
        wash = Product(sku=f"POVU-HAND-250-{s}", name=f"POVU hand wash 250 ml {s}", category=ProductCategory.PERSONAL_CARE,
                       uom=UnitOfMeasure.PCS)
        wh = Warehouse(code=f"POVU-FG-{s}", name=f"POVU FG {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        mat = Material(code=f"POVU-SLES-{s}", name=f"POVU SLES base {s}", material_type=MaterialType.RAW,
                       uom=UnitOfMeasure.KG)
        db.add_all([user, dish, wash, wh, mat])
        await db.flush()
        boms = {k: AdvancedBOM(bom_code=f"BOM-{k}-{s}", bom_name=f"POVU dishwash {k} {s}", product_id=pid, lifecycle=lc,
                               version_no=v)
                for k, pid, lc, v in (("draft", dish.id, BOMLifecycle.DRAFT, "2"), ("approved", dish.id, BOMLifecycle.APPROVED, "1"),
                                      ("other", wash.id, BOMLifecycle.RELEASED, "1"), ("next", dish.id, BOMLifecycle.RELEASED, "3"))}
        db.add_all(boms.values())
        await db.commit()
        ids = {k: str(b.id) for k, b in boms.items()}
        uid, dish_id, wh_id, mat_id = user.id, dish.id, wh.id, mat.id
        app.dependency_overrides[get_current_user] = lambda: user

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            body = {"product_id": str(dish_id), "version": "1", "name": f"POVU dishwash recipe {s}"}
            r = await c.post("/api/v1/recipes/", json={**body, "bom_id": ids["draft"]})
            assert r.status_code == 409 and r.json()["detail"]["code"] == "recipe_bom_not_frozen", r.text
            r = await c.post("/api/v1/recipes/", json={**body, "bom_id": ids["other"]})
            assert r.status_code == 409 and r.json()["detail"]["code"] == "recipe_bom_product_mismatch", r.text
            r = await c.post("/api/v1/recipes/", json={**body, "bom_id": ids["approved"]})
            assert r.status_code == 201 and r.json()["bom_id"] == ids["approved"], r.text
            rid = r.json()["id"]

            async with AsyncSessionLocal() as db:
                db.add(RecipeItem(recipe_id=rid, material_id=mat_id, line_no=1, quantity=120, unit="KG"))
                await db.commit()
            assert (await c.post(f"/api/v1/recipes/{rid}/approve")).status_code == 200
            # an approved recipe's link is frozen with it
            r = await c.patch(f"/api/v1/recipes/{rid}", json={"bom_id": ids["next"]})
            assert r.status_code == 422, r.text

            # API writer: the order snapshots the recipe's BOM version (a bom_id in the body is not accepted input)
            order = {"order_no": f"PO-RB-{s}", "product_id": str(dish_id), "recipe_id": rid, "planned_quantity": "100",
                     "target_warehouse_id": str(wh_id), "scheduled_start": "2026-12-02T08:00:00Z",
                     "scheduled_end": "2026-12-02T16:00:00Z", "bom_id": ids["other"]}
            r = await c.post("/api/v1/production/orders/", json=order)
            assert r.status_code == 201 and r.json()["bom_id"] == ids["approved"], r.text
            api_order = r.json()["id"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    async with AsyncSessionLocal() as db:
        # ORM writer (MPS/MRP style) gets the same snapshot
        po = ProductionOrder(order_no=f"PO-RB2-{s}", product_id=dish_id, recipe_id=rid, planned_quantity=50, uom="PCS",
                             target_warehouse_id=wh_id, created_by=uid,
                             scheduled_start=datetime(2026, 12, 3, 8, tzinfo=timezone.utc),
                             scheduled_end=datetime(2026, 12, 3, 16, tzinfo=timezone.utc))
        db.add(po)
        await db.commit()
        await db.refresh(po)
        assert str(po.bom_id) == ids["approved"]
        # the linked BOM version cannot be deleted while a recipe or order references it
        with pytest.raises(DBAPIError):
            await db.execute(text("DELETE FROM advanced_boms WHERE id = :b"), {"b": ids["approved"]})
        await db.rollback()
        # the snapshot never changes
        with pytest.raises(DBAPIError, match="keeps the BOM version"):
            await db.execute(text("UPDATE production_orders SET bom_id = :b WHERE id = :o"), {"b": ids["next"], "o": api_order})
        await db.rollback()
        # existing recipes without a link keep working: no link, no snapshot, no data change
        legacy = Recipe(product_id=dish_id, version=f"L{s[:4]}", name="POVU legacy recipe")
        db.add(legacy)
        await db.flush()
        po2 = ProductionOrder(order_no=f"PO-RB3-{s}", product_id=dish_id, recipe_id=legacy.id, planned_quantity=5, uom="PCS",
                              target_warehouse_id=wh_id, scheduled_start=datetime(2026, 12, 4, 8, tzinfo=timezone.utc),
                              scheduled_end=datetime(2026, 12, 4, 16, tzinfo=timezone.utc))
        db.add(po2)
        await db.commit()
        await db.refresh(po2)
        assert po2.bom_id is None
