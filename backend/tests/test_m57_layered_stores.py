"""M57.S01.T021 (audit E7, E8, E13, E14) through the database and the real app. Needs ECO_DB=1 (task-owned disposable PostgreSQL).
Synthetic POVU data only.

E7: a brand asset references its canonical document (file served from the document store); the migration links existing assets
whose file_url names a document. E8: legacy trade-spend, social-media and manual ad-performance writes answer 410 with the successor;
reads stay. E13: a GS1 configuration with both pack factors sets products.units_per_carton; v_product_pack_hierarchy flags a
product that disagrees. E14: one authoritative product unit cost (closed-period actual, else period standard, else product standard).
"""
import os
import subprocess
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
BACKEND = Path(__file__).resolve().parents[1]


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _staff(*codes):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    return SimpleNamespace(id=uuid.uuid4(), username="mkt", email="marketing@povu.example", full_name="POVU marketing",
                           is_superuser=False, is_active=True, access_scopes=[],
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


def _alembic(*args):
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, capture_output=True, text=True, env=os.environ.copy())
    assert r.returncode == 0, r.stderr[-2000:]


@DB
@pytest.mark.asyncio
async def test_layered_assets_legacy_read_only_pack_hierarchy_and_unit_cost():
    from sqlalchemy import text

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal, engine
    from app.main import app
    from app.services.costing_authority import product_unit_cost

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET session_replication_role = replica"))
        doc = (await db.execute(text(
            "INSERT INTO documents (id, title, category, version, is_latest, status, confidentiality_level, legal_hold, "
            " file_scan_status, file_locked, storage_provider, storage_key, file_name, mime_type, file_size_bytes, created_at, "
            " updated_at) VALUES (gen_random_uuid(), 'POVU AllClean 1 L front label', 'MARKETING_CREATIVE', 1, true, 'APPROVED', "
            " 'INTERNAL', false, 'CLEAN', false, 'local', :k, 'allclean-1l-front.pdf', 'application/pdf', 204800, now(), now()) "
            "RETURNING id"), {"k": f"documents/{s}/allclean-1l-front.pdf"})).scalar_one()
        legacy_asset = (await db.execute(text(
            "INSERT INTO brand_assets (id, asset_ref, name, asset_type, version, is_latest, bom_change_flag, file_url, status, "
            " created_at, updated_at) VALUES (gen_random_uuid(), :r, 'POVU AllClean 1 L label (legacy)', 'LABEL', 1, true, false, "
            " :u, 'DRAFT', now(), now()) RETURNING id"), {"r": f"DA-{s}", "u": f"/api/v1/documents/{doc}/file"})).scalar_one()
        prod = (await db.execute(text(
            "INSERT INTO products (id, sku, name, category, uom, units_per_carton, reorder_point, is_active, standard_cost, "
            " created_at, updated_at) VALUES (gen_random_uuid(), :k, 'POVU DishGlow 500 ml (synthetic)', 'HOUSEHOLD', 'PCS', 12, 0, "
            " true, 95.5, now(), now()) RETURNING id"), {"k": f"POVU-DG-{s}"})).scalar_one()
        await db.execute(text("SET session_replication_role = origin"))
        await db.commit()

    # E13: the canonical GS1 configuration sets the carton quantity for every writer
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "INSERT INTO product_gs1_configs (id, product_id, barcode_type, packaging_level, requires_serialization, "
            " requires_lot_tracking, requires_expiry_tracking, units_per_inner_pack, inner_packs_per_carton, cartons_per_pallet, "
            " is_active, created_at, updated_at) VALUES (gen_random_uuid(), :p, 'EAN13', 'UNIT', false, true, true, 6, 4, 50, true, "
            " now(), now())"), {"p": prod})
        await db.commit()
        assert (await db.execute(text("SELECT units_per_carton FROM products WHERE id = :p"), {"p": prod})).scalar() == 24
        await db.execute(text("UPDATE products SET units_per_carton = 20 WHERE id = :p"), {"p": prod})   # a writer outside GS1
        await db.commit()
        row = (await db.execute(text("SELECT units_per_carton, units_per_pallet, mismatch, source FROM v_product_pack_hierarchy "
                                     "WHERE product_id = :p"), {"p": prod})).one()
        assert row == (24, 1200, True, "gs1_config")

    # E14: one authoritative unit cost
    async with AsyncSessionLocal() as db:
        assert await product_unit_cost(db, prod) == (Decimal("95.5000"), "products.standard_cost")
        await db.execute(text(
            "INSERT INTO product_costs (id, product_id, period_ym, raw_material_cost, packaging_cost, labor_cost, utility_cost, "
            " overhead_cost, total_units_produced, standard_cost_per_unit, actual_cost_per_unit, created_at, updated_at) VALUES "
            "(gen_random_uuid(), :p, '2026-10', 0, 0, 0, 0, 0, 1000, 96, 98.25, now(), now()), "
            "(gen_random_uuid(), :p, '2026-11', 0, 0, 0, 0, 0, 0, 97, NULL, now(), now())"), {"p": prod})
        await db.commit()
        assert await product_unit_cost(db, prod) == (Decimal("97.0000"), "product_costs:2026-11:standard")
        await db.execute(text("UPDATE product_costs SET actual_cost_per_unit = 99.10 WHERE product_id = :p AND period_ym = '2026-11'"),
                         {"p": prod})
        await db.commit()
        assert await product_unit_cost(db, prod) == (Decimal("99.1000"), "product_costs:2026-11:actual")
        # the price-list margin check reads it (it raised AttributeError on ProductCost.unit_cost before)
        from app.schemas.price_list import MarginCheckRequest
        from app.services.price_list_service import check_margin
        res = await check_margin(db, MarginCheckRequest(product_id=prod, proposed_price=Decimal("90"), quantity=Decimal("1")))
        assert res["margin_status"] == "BELOW_COST" and res["cost_price"] == Decimal("99.1000")

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            # E7: a brand asset takes its file from the canonical document store
            app.dependency_overrides[get_current_user] = lambda: _staff("marketing.view", "marketing.create", "documents.view")
            r = await c.post("/api/v1/brand-assets/", json={"name": "POVU DishGlow 500 ml label", "document_id": str(doc)})
            assert r.status_code == 201, r.text
            a = r.json()
            assert a["document_id"] == str(doc) and a["file_url"] == f"/api/v1/documents/{doc}/file" and a["file_format"] == "PDF"
            r = await c.post("/api/v1/brand-assets/", json={"name": "x", "document_id": str(uuid.uuid4())})
            assert r.status_code == 422, r.text
            # E8: legacy registers are read-only history
            app.dependency_overrides[get_current_user] = lambda: _staff(
                "trade_spend.view", "trade_spend.create", "trade_spend.edit", "social_media.view", "social_media.edit",
                "ad_performance.view", "ad_performance.edit")
            for method, path in (("post", "/api/v1/marketing/trade-spend"), ("patch", f"/api/v1/marketing/trade-spend/{uuid.uuid4()}"),
                                 ("delete", f"/api/v1/marketing/trade-spend/{uuid.uuid4()}"), ("post", "/api/v1/marketing/social-media"),
                                 ("patch", f"/api/v1/marketing/social-media/{uuid.uuid4()}"), ("post", "/api/v1/marketing/ads"),
                                 ("delete", f"/api/v1/marketing/ads/{uuid.uuid4()}")):
                r = await c.request(method.upper(), path, json={} if method != "delete" else None)
                assert r.status_code == 410, (method, path, r.status_code, r.text)
                assert r.json()["detail"]["code"] == "legacy_marketing_read_only"
            for path in ("/api/v1/marketing/trade-spend", "/api/v1/marketing/social-media", "/api/v1/marketing/ads"):
                assert (await c.get(path)).status_code == 200, path
            # E13 reconciliation for a person
            app.dependency_overrides[get_current_user] = lambda: _staff("gs1.view")
            r = await c.get("/api/v1/gs1/pack-hierarchy", params={"mismatch_only": "true"})
            assert r.status_code == 200, r.text
            assert str(prod) in {x["product_id"] for x in r.json()}
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # E7 backfill: the legacy asset's file_url names the document
    await engine.dispose()
    _alembic("downgrade", "20261220_0111")
    _alembic("upgrade", "head")
    async with AsyncSessionLocal() as db:
        assert (await db.execute(text("SELECT document_id FROM brand_assets WHERE id = :i"), {"i": legacy_asset})).scalar() == doc
