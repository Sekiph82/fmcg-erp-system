"""M60 G7 / INT-120 (C1): versioned SDS documents for products and raw materials; warehouse lot view, shipping (dangerous goods /
on request) and supplier-vs-our-record comparison. Disposable DB (ECO_DB=1), synthetic POVU data."""
from datetime import date, timedelta

from m60_g7_kit import DB, _env, client, company_db, sql, world  # noqa: F401  (world, _env are fixtures)

S = "/api/v1/shelf-life/sds"


async def _seed(w, tag):
    from app.models.documents import Document, DocumentCategory
    from app.models.inventory import Lot
    from app.models.master import Material, MaterialType, Product, ProductCategory
    async with company_db(w["A"]) as db:
        m = Material(code=f"SDS-RM-{tag}-{w['s']}", name="POVU-RM solvent", material_type=MaterialType.RAW)
        p = Product(sku=f"POVU-ALC-{tag}-{w['s']}", name="POVU alcohol 1L", category=list(ProductCategory)[0])
        db.add_all([m, p])
        await db.flush()
        docs = []
        for i in range(3):
            d = Document(title=f"SDS file {i}", category=DocumentCategory.QC_DOCUMENT, mime_type="application/pdf",
                         file_name=f"sds{i}.pdf", file_checksum_sha256=f"{i}" * 64)
            db.add(d)
            docs.append(d)
        txt = Document(title="not a pdf", category=DocumentCategory.QC_DOCUMENT, mime_type="text/plain", file_name="x.txt")
        db.add(txt)
        lot = Lot(lot_number=f"SDS-L-{tag}-{w['s']}", material_id=m.id)
        db.add(lot)
        await db.commit()
        return {"m": str(m.id), "p": str(p.id), "docs": [str(d.id) for d in docs], "txt": str(txt.id), "lot": str(lot.id)}


@DB
async def test_versions_supersede_keep_history_and_default_review_three_years(world):
    x = await _seed(world, "V")
    async with client(world["qc"]) as c:
        body = {"material_id": x["m"], "source": "supplier", "language": "en", "revision_date": "2026-03-01",
                "document_id": x["docs"][0], "dangerous_goods": True, "un_number": "UN1987", "hazard_class": "3",
                "sds_data": {"product_name": "Ethanol", "cas_numbers": ["64-17-5"], "signal_word": "Danger"}}
        r1 = await c.post(S, json=body)
        assert r1.status_code == 201, r1.text
        assert r1.json()["review_due_date"] == "2029-03-01" and r1.json()["revision_no"] == 1
        # a newer revision supersedes; history keeps both
        r2 = await c.post(S, json={**body, "revision_date": "2026-09-01", "document_id": x["docs"][1], "revision_label": "R2"})
        assert r2.status_code == 201 and r2.json()["revision_no"] == 2
        cur = (await c.get(S, params={"material_id": x["m"]})).json()
        assert [r["revision_no"] for r in cur] == [2]
        hist = (await c.get(S, params={"material_id": x["m"], "history": "true"})).json()
        assert sorted((r["revision_no"], r["status"]) for r in hist) == [(1, "superseded"), (2, "current")]
        # older than current, same file again, missing file, not a PDF, FormuLab material SDS, both subjects: refused
        assert (await c.post(S, json={**body, "revision_date": "2026-05-01", "document_id": x["docs"][2]})).status_code == 409
        assert (await c.post(S, json={**body, "revision_date": "2026-10-01", "document_id": x["docs"][1]})).status_code == 409
        assert (await c.post(S, json={**body, "document_id": None})).status_code == 422
        assert (await c.post(S, json={**body, "document_id": x["txt"], "revision_date": "2026-10-01"})).status_code == 422
        assert (await c.post(S, json={**body, "source": "formulab", "revision_date": "2026-10-01"})).status_code == 422
        assert (await c.post(S, json={**body, "product_id": x["p"], "revision_date": "2026-10-01"})).status_code == 422
        assert (await c.post(S, json={**body, "revision_date": (date.today() + timedelta(days=3)).isoformat()})).status_code == 422
        # a different language is its own line of revisions
        sw = await c.post(S, json={**body, "language": "sw", "revision_date": "2026-09-01", "document_id": x["docs"][2]})
        assert sw.status_code == 201 and sw.json()["revision_no"] == 1


@DB
async def test_warehouse_lot_view_and_wms_scan_show_current_sds(world):
    x = await _seed(world, "W")
    async with client(world["qc"]) as c:
        empty = (await c.get(f"{S}/lots/{x['lot']}")).json()
        assert empty["missing"] is True and empty["sds"] == []
        await c.post(S, json={"material_id": x["m"], "source": "supplier", "revision_date": "2026-03-01", "document_id": x["docs"][0],
                              "dangerous_goods": True})
        lot = (await c.get(f"{S}/lots/{x['lot']}")).json()
        assert lot["missing"] is False and lot["dangerous_goods"] is True and lot["sds"][0]["source"] == "supplier"
        lot_number = (await sql("SELECT lot_number FROM lots WHERE id=:i", i=x["lot"]))[0][0]
        scan = await c.get(f"/api/v1/wms/scan/lot/{lot_number}")
        assert scan.status_code == 200 and scan.json()["sds"]["sds"][0]["dangerous_goods"] is True


@DB
async def test_shipping_lists_dangerous_goods_sds_and_all_on_request(world):
    from datetime import date as d

    from app.models.inventory import Lot
    from app.models.master import Product, ProductCategory, Warehouse, WarehouseType
    from app.models.sales import Customer, SalesOrder, Shipment, ShipmentLine
    x = await _seed(world, "S")
    async with company_db(world["A"]) as db:
        safe = Product(sku=f"POVU-SAFE-{world['s']}-S", name="POVU safe 1L", category=list(ProductCategory)[0])
        wh = Warehouse(code=f"M60S{world['s']}", name="POVU FG", warehouse_type=WarehouseType.FINISHED_GOODS)
        cu = Customer(code=f"M60C{world['s']}", name="POVU Demo Shop")
        db.add_all([safe, wh, cu])
        await db.flush()
        so = SalesOrder(order_no=f"M60-SO-{world['s']}", customer_id=cu.id, order_date=d.today(), requested_delivery_date=d.today())
        db.add(so)
        await db.flush()
        sh = Shipment(shipment_no=f"M60-SH-{world['s']}", so_id=so.id, warehouse_id=wh.id, scheduled_date=d.today())
        db.add(sh)
        await db.flush()
        db.add_all([ShipmentLine(shipment_id=sh.id, product_id=x["p"], quantity=5), ShipmentLine(shipment_id=sh.id, product_id=safe.id, quantity=5)])
        await db.commit()
        sid, safe_id = str(sh.id), str(safe.id)
    async with client(world["qc"]) as c:
        for pid, dg, doc in ((x["p"], True, x["docs"][0]), (safe_id, False, x["docs"][1])):
            r = await c.post(S, json={"product_id": pid, "source": "formulab", "revision_date": "2026-06-01", "document_id": doc,
                                      "dangerous_goods": dg})
            assert r.status_code == 201, r.text
        dg = (await c.get(f"{S}/shipments/{sid}")).json()
        assert [i["product_id"] for i in dg["sds"]] == [x["p"]] and dg["products_without_sds"] == []
        every = (await c.get(f"{S}/shipments/{sid}", params={"all_products": "true"})).json()
        assert {i["product_id"] for i in every["sds"]} == {x["p"], safe_id}
    async with company_db(world["A"]) as db:      # the delivery note carries the DG sheet reference
        from app.services.sds_service import sds_note_for_shipment
        note = await sds_note_for_shipment(db, sid)
        assert note.startswith("Safety data sheets:") and "sds0.pdf" in note and "sds1.pdf" not in note


@DB
async def test_compare_supplier_sds_against_our_record_and_review_reminder(world):
    x = await _seed(world, "C")
    async with client(world["qc"]) as c:
        none = (await c.get(f"{S}/materials/{x['m']}/compare")).json()
        assert "no_supplier_sds" in none["flags"]
        base = {"material_id": x["m"], "language": "en"}
        await c.post(S, json={**base, "source": "internal", "revision_date": "2026-01-10", "document_id": x["docs"][0], "un_number": "UN1987",
                              "sds_data": {"product_name": "Ethanol", "cas_numbers": ["64-17-5"], "signal_word": "Danger"}})
        await c.post(S, json={**base, "source": "supplier", "revision_date": "2026-08-10", "document_id": x["docs"][1], "un_number": "UN1987",
                              "sds_data": {"product_name": "Ethanol", "cas_numbers": ["64-17-5", "67-56-1"], "signal_word": "Warning"}})
        cmp_ = (await c.get(f"{S}/materials/{x['m']}/compare")).json()["comparisons"][0]
        assert cmp_["revision_gap_days"] == 212 and "supplier_revision_newer" in cmp_["flags"] and "data_mismatch" in cmp_["flags"]
        assert {d["field"] for d in cmp_["differences"]} == {"cas_numbers", "signal_word"}
        # an SDS due for review inside 60 days is reminded once
        await c.post(S, json={**base, "language": "tr", "source": "supplier", "revision_date": "2023-12-20", "document_id": x["docs"][2]})
        first = (await c.post(f"{S}/review-sweep")).json()["notified"]
        assert first >= 1 and (await c.post(f"{S}/review-sweep")).json()["notified"] == 0
