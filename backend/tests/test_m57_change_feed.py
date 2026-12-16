"""M57.S03.T001 commit-ordered change feed and snapshots through the real app (needs ECO_DB=1).

Clients are MOCKED (FormuLab/PackLab servers): a mock-IdP client-credentials token of a service account with feed.read. Every page
and manifest is validated against the released contract (change_feed_page, snapshot_manifest, error). Synthetic POVU data only.
"""
import json
import os
import time
from uuid import uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ISS, AUD = "https://idp.povu.example/realms/povu", "povu-erp-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(sub, **extra):
    now = int(time.time())
    return jwt.encode({"iss": ISS, "aud": AUD, "sub": sub, "iat": now, "exp": now + 300, **extra}, KEY, algorithm="RS256",
                      headers={"kid": "k1"})


@pytest_asyncio.fixture(autouse=True)
async def _mock_idp(monkeypatch):
    from app.services import ecosystem_identity as eid
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))

    async def fetch(_issuer):
        return {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}

    async def issuer(_db):
        return ISS
    monkeypatch.setattr(eid, "fetch_jwks", fetch)
    monkeypatch.setattr(eid, "_issuer", issuer)
    eid._JWKS.clear()
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def test_cursor_codec_is_company_bound():
    from app.services.ecosystem_feed import FeedError, decode_cursor, encode_cursor
    a, b = uuid4(), uuid4()
    assert decode_cursor(a, encode_cursor(a, 42)) == 42 and decode_cursor(a, "") == 0
    for bad in (encode_cursor(b, 1), "not-a-cursor", encode_cursor(a, -1)):
        with pytest.raises(FeedError) as e:
            decode_cursor(a, bad)
        assert e.value.status_code == 422


@DB
@pytest.mark.asyncio
async def test_change_feed_commit_order_tombstones_versions_snapshot_and_expiry():
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.master import Material, MaterialType, Product, ProductCategory, Supplier, UnitOfMeasure
    from app.models.procurement_suggestion import SupplierItemPrice
    from app.services.ecosystem_contract import validate

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        cid = company.id
        other = Company(name=f"Other {s}", short_code=f"O{s}"[:20])
        db.add(other)
        await db.flush()
        db.add_all([ServiceAccount(name="FormuLab server", client_id=f"formulab-{s}", app="formulab", company_id=cid,
                                   scopes=["feed.read"]),
                    ServiceAccount(name="PackLab importer", client_id=f"packlab-{s}", app="packlab", company_id=cid,
                                   scopes=["packaging_release.import"])])
        # another company's change never appears in this company's feed (explicit company filter, on top of RLS)
        await db.execute(text("INSERT INTO sync_change_events (company_id, entity, record_id, op) VALUES (:o, 'product', :r, 'tombstone')"),
                         {"o": other.id, "r": uuid4()})
        await db.commit()

    svc = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'formulab-{s}', scope='feed.read')}"}
    no_scope = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='packaging_release.import')}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        async def feed(cursor="", limit=500, ok=200):
            r = await c.get("/api/v1/sync/feed", params={"cursor": cursor, "limit": limit}, headers=svc)
            assert r.status_code == ok, r.text
            if ok == 200:
                validate("change_feed_page", r.json())
            else:
                validate("error", r.json())
            return r.json()

        assert (await c.get("/api/v1/sync/feed")).status_code == 401
        assert (await c.get("/api/v1/sync/feed", headers=no_scope)).status_code == 403

        # first load: snapshot (the migration's baseline upserts of existing rows are in it), then follow the feed
        r = await c.post("/api/v1/sync/snapshots", headers=svc)
        assert r.status_code == 201, r.text
        manifest = r.json()
        validate("snapshot_manifest", manifest)
        cursor = manifest["resume_cursor"]
        assert (await feed(cursor))["events"] == []

        async with AsyncSessionLocal() as db:
            sup = Supplier(code=f"SUP-SURF-{s}", name=f"POVU surfactant supplier {s}", tax_id="P000000000X",
                           mpesa_phone_number="254700000000")
            mat = Material(code=f"PK-BTL-500-{s}", name=f"POVU 500 ml bottle {s}", material_type=MaterialType.PACKAGING,
                           uom=UnitOfMeasure.PCS)
            prod = Product(sku=f"POVU-DW-500-{s}", name=f"POVU dishwash 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                           uom=UnitOfMeasure.PCS, standard_cost=12, selling_price=99)
            db.add_all([sup, mat, prod])
            await db.flush()
            price = SupplierItemPrice(supplier_id=sup.id, material_id=mat.id, unit_price=14.5, currency="KES")
            db.add(price)
            await db.commit()
            ids = {"sup": str(sup.id), "mat": str(mat.id), "prod": str(prod.id), "price": str(price.id)}

        page = await feed(cursor)
        evs = page["events"]
        assert {(e["entity"], e["record_id"]) for e in evs} == {("supplier", ids["sup"]), ("packaging_item", ids["mat"]),
                                                               ("product", ids["prod"]), ("supplier_price", ids["price"])}
        evs = sorted(evs, key=lambda e: ["supplier", "packaging_item", "product", "supplier_price"].index(e["entity"]))
        assert all(e["op"] == "upsert" and e["version"] == 1 for e in evs)
        seqs = sorted(e["sequence"] for e in evs)
        assert seqs == list(range(seqs[0], seqs[0] + 4)) and page["high_watermark"] == seqs[-1] and not page["has_more"]
        assert "tax_id" not in evs[0]["data"] and "mpesa_phone_number" not in evs[0]["data"]     # published projection only
        assert "selling_price" not in evs[2]["data"] and "standard_cost" not in evs[2]["data"]
        assert evs[3]["data"]["unit_price"] == 14.5
        cursor = page["next_cursor"]

        # commit order, not insert order: A writes first but commits after B; a client past B still receives A
        a_db, b_db = AsyncSessionLocal(), AsyncSessionLocal()
        try:
            pa = Product(sku=f"POVU-HW-250-{s}", name=f"POVU hand wash {s}", category=ProductCategory.PERSONAL_CARE, uom=UnitOfMeasure.PCS)
            a_db.add(pa)
            await a_db.flush()                       # A's event row exists (lower id), uncommitted
            pb = Product(sku=f"POVU-FC-1L-{s}", name=f"POVU floor cleaner {s}", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
            b_db.add(pb)
            await b_db.commit()
            page = await feed(cursor)
            assert [e["record_id"] for e in page["events"]] == [str(pb.id)]
            cursor = page["next_cursor"]
            await a_db.commit()
        finally:
            await a_db.close()
            await b_db.close()
        page = await feed(cursor)
        assert [e["record_id"] for e in page["events"]] == [str(pa.id)]
        assert page["events"][0]["sequence"] == page["high_watermark"] == seqs[-1] + 2       # gap-free
        cursor = page["next_cursor"]

        # versions, no event for unpublished changes, tombstones (deactivate, delete, entity change)
        async with AsyncSessionLocal() as db:
            p = await db.get(Product, pa.id)
            p.name = f"POVU hand wash 250 ml {s}"
            p.selling_price = 120                    # not published: no extra event
            (await db.get(Supplier, sup.id)).is_active = False
            (await db.get(Material, mat.id)).material_type = MaterialType.RAW
            await db.commit()
            await db.delete(await db.get(Product, pb.id))
            await db.commit()
        page = await feed(cursor, limit=2)
        assert len(page["events"]) == 2 and page["has_more"]
        rest = await feed(page["next_cursor"])
        evs = page["events"] + rest["events"]
        got = [(e["entity"], e["record_id"], e["op"], e["version"]) for e in evs]
        assert sorted(got) == sorted([("product", str(pa.id), "upsert", 2), ("supplier", ids["sup"], "tombstone", 2),
                                      ("packaging_item", ids["mat"], "tombstone", 2), ("material", ids["mat"], "upsert", 3),
                                      ("product", str(pb.id), "tombstone", 2)]), got
        assert got.index(("packaging_item", ids["mat"], "tombstone", 2)) + 1 == got.index(("material", ids["mat"], "upsert", 3))
        assert got[-1] == ("product", str(pb.id), "tombstone", 2)            # the later transaction comes later
        assert all("data" not in e for e in evs if e["op"] == "tombstone")
        assert next(e for e in evs if e["record_id"] == str(pa.id))["data"]["name"] == f"POVU hand wash 250 ml {s}"
        end = rest["next_cursor"]

        # snapshot = latest state as of its sequence, tombstones excluded
        manifest = (await c.post("/api/v1/sync/snapshots", headers=svc)).json()
        validate("snapshot_manifest", manifest)
        assert manifest["as_of_sequence"] == rest["high_watermark"]
        counts = {e["entity"]: e for e in manifest["entities"]}
        assert counts["supplier_price"]["count"] >= 1 and counts["supplier_price"]["pages"] >= 1

        async def snap_records(entity):
            out, n = {}, 1
            while n <= max(1, counts[entity]["pages"]):
                r = await c.get(f"/api/v1/sync/snapshots/{manifest['snapshot_id']}/{entity}", params={"page": n}, headers=svc)
                assert r.status_code == 200, r.text
                for e in r.json()["events"]:
                    validate("change_event", e)
                    out[e["record_id"]] = e
                n += 1
            return out
        products, materials, suppliers = await snap_records("product"), await snap_records("material"), await snap_records("supplier")
        assert products[str(pa.id)]["version"] == 2 and str(pb.id) not in products and ids["prod"] in products
        assert ids["mat"] in materials and ids["sup"] not in suppliers
        assert len(products) == counts["product"]["count"]

        # retention: superseded events older than the retention are pruned -> an old cursor expires, the latest state stays
        async with AsyncSessionLocal() as db:
            await db.execute(text("UPDATE sync_change_events SET committed_at = committed_at - interval '40 days' "
                                  "WHERE company_id = :c AND record_id = :r"), {"c": cid, "r": pa.id})
            await db.execute(text("UPDATE sync_snapshots SET expires_at = now() - interval '1 second' WHERE id = :i"),
                             {"i": manifest["snapshot_id"]})
            await db.commit()
        from app.services.ecosystem_feed import maintain
        async with AsyncSessionLocal() as db:                 # M60: retention runs in the background task, not on feed reads
            await maintain(db, cid)
            await db.commit()
        expired = await feed("", ok=410)
        assert expired["code"] == "cursor_expired" and expired["retryable"] is False
        assert (await feed(end))["events"] == []                                     # a recent cursor is unaffected
        r = await c.get(f"/api/v1/sync/snapshots/{manifest['snapshot_id']}/product", headers=svc)
        assert r.status_code == 410 and r.json()["code"] == "cursor_expired"
        fresh = (await c.post("/api/v1/sync/snapshots", headers=svc)).json()
        counts = {e["entity"]: e for e in fresh["entities"]}
        manifest = fresh
        assert (await snap_records("product"))[str(pa.id)]["data"]["name"] == f"POVU hand wash 250 ml {s}"

        # a cursor past the end (e.g. after a restore) and another company's cursor
        from app.services.ecosystem_feed import encode_cursor
        assert (await feed(encode_cursor(cid, 10 ** 9), ok=410))["code"] == "cursor_expired"
        assert (await feed(encode_cursor(uuid4(), 1), ok=422))["code"] == "validation_failed"
        r = await c.get(f"/api/v1/sync/snapshots/{fresh['snapshot_id']}/recipe", headers=svc)
        assert r.status_code == 422


@DB
@pytest.mark.asyncio
async def test_1_4_0_product_barcode_symbology_in_feed_and_snapshot():   # PackLab PL-0518 reads the symbology, never guesses it
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.gs1 import BarcodeType, PackagingLevel, ProductGS1Config
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.services.ecosystem_contract import validate

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        cid = (await db.execute(select(Company.id).limit(1))).scalar_one()
        db.add(ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=cid, scopes=["feed.read"]))
        await db.commit()
    svc = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='feed.read')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        manifest = (await c.post("/api/v1/sync/snapshots", headers=svc)).json()
        assert "product_barcode" in {e["entity"] for e in manifest["entities"]}
        async with AsyncSessionLocal() as db:
            prod = Product(sku=f"POVU-HW-250-{s}", name=f"POVU hand wash 250 ml {s}", category=ProductCategory.PERSONAL_CARE,
                           uom=UnitOfMeasure.PCS)
            db.add(prod)
            await db.flush()
            gs1 = ProductGS1Config(product_id=prod.id, gtin=f"0{int(s, 16) % 10 ** 11:011d}", barcode_type=BarcodeType.UPC_A,
                                   packaging_level=PackagingLevel.UNIT, carton_gtin="1" + "0" * 13,
                                   carton_barcode_type=BarcodeType.ITF14)
            db.add(gs1)
            await db.commit()
            pid, gid, gtin = str(prod.id), str(gs1.id), gs1.gtin
        r = await c.get("/api/v1/sync/feed", params={"cursor": manifest["resume_cursor"]}, headers=svc)
        validate("change_feed_page", r.json())
        ev = [e for e in r.json()["events"] if e["entity"] == "product_barcode"]
        assert [e["record_id"] for e in ev] == [gid] and ev[0]["op"] == "upsert"
        assert ev[0]["data"] == {"id": gid, "product_id": pid, "gtin": gtin, "barcode_type": "UPC_A", "packaging_level": "UNIT",
                                 "carton_gtin": "1" + "0" * 13, "pallet_gtin": None, "is_active": True,
                                 "carton_barcode_type": "ITF14", "pallet_barcode_type": None}
        snap = (await c.post("/api/v1/sync/snapshots", headers=svc)).json()
        page = (await c.get(f"/api/v1/sync/snapshots/{snap['snapshot_id']}/product_barcode", params={"page": 1}, headers=svc)).json()
        assert gid in {e["record_id"] for e in page["events"]}

        # 1.5.0: the GS1 product API sets the pallet symbology (string, as the PATCH body sends it) and the feed publishes it
        from app.schemas.gs1 import ProductGS1ConfigOut, ProductGS1ConfigUpdate
        from app.services import gs1_service
        async with AsyncSessionLocal() as db:
            body = ProductGS1ConfigUpdate(pallet_gtin="2" + "0" * 13, pallet_barcode_type="GS1_128").model_dump(exclude_none=True)
            out = ProductGS1ConfigOut.model_validate(await gs1_service.update_product_config(db, gs1.id, body))
            await db.commit()
        assert out.carton_barcode_type == "ITF14" and out.pallet_barcode_type == "GS1_128"
        r = await c.get("/api/v1/sync/feed", params={"cursor": r.json()["next_cursor"]}, headers=svc)
        ev = [e for e in r.json()["events"] if e["entity"] == "product_barcode"]
        assert ev[-1]["version"] == 2 and ev[-1]["data"]["pallet_barcode_type"] == "GS1_128"


@DB
@pytest.mark.asyncio
async def test_1_6_0_bom_lot_stock_and_filling_target_in_feed():   # PackLab PL-0508 read projections, no costs published
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.bom import AdvancedBOM, AdvancedBOMLine, BOMConversionProfile, BOMType, ComponentType
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.inventory import Lot, Stock, StockType
    from app.models.master import Material, MaterialType, Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.services.ecosystem_contract import validate

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        cid = (await db.execute(select(Company.id).limit(1))).scalar_one()
        db.add(ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=cid, scopes=["feed.read"]))
        await db.commit()
    svc = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='feed.read')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        manifest = (await c.post("/api/v1/sync/snapshots", headers=svc)).json()
        assert {"bom", "bom_line", "lot", "stock_balance", "filling_target"} <= {e["entity"] for e in manifest["entities"]}
        async with AsyncSessionLocal() as db:
            prod = Product(sku=f"POVU-DW-500-{s}", name=f"POVU dishwash 500 ml {s}", category=ProductCategory.HOUSEHOLD,
                           uom=UnitOfMeasure.PCS)
            mat = Material(code=f"PK-BTL-500-{s}", name=f"POVU 500 ml bottle {s}", material_type=MaterialType.PACKAGING,
                           uom=UnitOfMeasure.PCS)
            wh = Warehouse(code=f"WH-PK-{s}", name="POVU packaging store", warehouse_type=WarehouseType.RAW_MATERIAL, is_active=True)
            db.add_all([prod, mat, wh])
            await db.flush()
            bom = AdvancedBOM(bom_code=f"BOM-PK-{s}", bom_name="POVU dishwash 500 ml pack", bom_type=BOMType.PACKAGING,
                              product_id=prod.id, base_qty=1, base_uom="PCS", standard_batch_cost=5, total_packaging_cost=4)
            db.add(bom)
            await db.flush()
            line = AdvancedBOMLine(bom_id=bom.id, line_no=1, component_type=ComponentType.PACKAGING, item_id=mat.id,
                                   item_code=mat.code, required_qty=1, required_uom="PCS", unit_cost=3, extended_cost=3)
            lot = Lot(lot_number=f"LOT-{s}", material_id=mat.id, is_quarantine=True)
            prof = BOMConversionProfile(profile_code=f"FILL-{s}", profile_name="POVU dishwash 500 ml fill", target_product_id=prod.id,
                                        standard_fill_volume=500, fill_volume_uom="ML", fill_tolerance_pct=1.5,
                                        density_g_per_ml=1.02, linked_packaging_bom_id=bom.id)
            db.add_all([line, lot, prof])
            await db.flush()
            st = Stock(stock_type=StockType.MATERIAL, warehouse_id=wh.id, material_id=mat.id, lot_id=lot.id,
                       quantity_on_hand=1200, quantity_available=1200)
            db.add(st)
            await db.commit()
            ids = {"bom": str(bom.id), "bom_line": str(line.id), "lot": str(lot.id), "stock_balance": str(st.id),
                   "filling_target": str(prof.id)}
        r = await c.get("/api/v1/sync/feed", params={"cursor": manifest["resume_cursor"]}, headers=svc)
        validate("change_feed_page", r.json())
        got = {e["entity"]: e for e in r.json()["events"] if e["entity"] in ids}
        assert {k: v["record_id"] for k, v in got.items()} == ids
        costs = {"standard_batch_cost", "total_packaging_cost", "standard_cost_per_uom", "unit_cost", "extended_cost", "notes"}
        assert not any(costs & set(e["data"]) for e in got.values())
        assert got["bom"]["data"]["bom_type"] == "PACKAGING" and got["bom"]["data"]["product_id"] == str(prod.id)
        assert got["bom_line"]["data"]["bom_id"] == ids["bom"] and got["bom_line"]["data"]["item_code"] == f"PK-BTL-500-{s}"
        assert got["lot"]["data"]["is_quarantine"] is True
        assert got["stock_balance"]["data"]["lot_id"] == ids["lot"] and float(got["stock_balance"]["data"]["quantity_on_hand"]) == 1200
        f = got["filling_target"]["data"]
        assert (float(f["standard_fill_volume"]), f["fill_volume_uom"], float(f["fill_tolerance_pct"])) == (500, "ML", 1.5)
        assert f["linked_packaging_bom_id"] == ids["bom"]

        cursor = r.json()["next_cursor"]
        async with AsyncSessionLocal() as db:   # stock moves -> new version; a deleted line -> tombstone
            st = await db.get(Stock, st.id)
            st.quantity_on_hand, st.quantity_available = 1100, 1100
            await db.delete(await db.get(AdvancedBOMLine, line.id))
            await db.commit()
        r = await c.get("/api/v1/sync/feed", params={"cursor": cursor}, headers=svc)
        ev = {e["entity"]: e for e in r.json()["events"] if e["record_id"] in ids.values()}
        assert ev["stock_balance"]["version"] == 2 and float(ev["stock_balance"]["data"]["quantity_on_hand"]) == 1100
        assert ev["bom_line"]["op"] == "tombstone"
        snap = (await c.post("/api/v1/sync/snapshots", headers=svc)).json()
        page = (await c.get(f"/api/v1/sync/snapshots/{snap['snapshot_id']}/filling_target", params={"page": 1}, headers=svc)).json()
        assert ids["filling_target"] in {e["record_id"] for e in page["events"]}
