"""M60.G4 (INT-061..075) data-sync targets against a disposable PostgreSQL (ECO_DB=1), app as a NON-superuser role (RLS on).

Covers per group: read export with natural keys, write upsert through the domain rule (machines, warehouses/zones/locations,
distributors, utility readings), propose -> second-person approval -> domain function (supplier prices with revision history,
maintenance work orders, courier data on shipments), permission refusals, the switched-off employee export, and company isolation
(a second company sees none of the first company's rows and cannot decide its proposals). Synthetic POVU data only.
"""
import asyncio
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m60g4_app", "m60g4app"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import


async def _setup():
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                             f"CREATE ROLE {ROLE} LOGIN PASSWORD '{ROLE_PW}' NOSUPERUSER NOBYPASSRLS; END IF; END $$"))
        for g in ("GRANT USAGE ON SCHEMA public TO {r}", "GRANT ALL ON ALL TABLES IN SCHEMA public TO {r}",
                  "GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {r}", "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {r}"):
            await c.execute(text(g.format(r=ROLE)))
        from app.db import tenancy as T
        await c.run_sync(lambda b: T.revoke_app_role_writes(b, ROLE))
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PC{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)
        await db.commit()
        w = {"s": s.upper(), "A": A.id, "B": B.id}
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
async def _env():
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()


def _S():
    from app.db.session import engine
    return async_sessionmaker(engine, expire_on_commit=False)()


async def _user(db, tag, perms=(), superuser=False):
    from app.models.user import User
    u = User(username=f"{tag}-{uuid.uuid4().hex[:6]}", email=f"{tag}-{uuid.uuid4().hex[:6]}@povu-demo.test", full_name=tag.title(),
             hashed_password="x", is_active=True, is_superuser=superuser)
    db.add(u)
    await db.flush()
    plist = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in perms]
    return SimpleNamespace(id=u.id, username=u.username, email=u.email, full_name=u.full_name, is_superuser=superuser,
                           access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True, permissions=plist, access_scopes=[])])


def _sync(name, target, key, mapping, direction="IN", **kw):
    from app.models.data_sync import SyncDefinition
    return SyncDefinition(name=name, direction=direction, **{"source_kind": "UPLOAD", **kw}, target=target, key_field=key, mapping=mapping,
                          history=[], created_by="syncowner")


def _m(*fields):
    return [{"target": f, "source": f, "transforms": []} for f in fields]


async def _export(db, target, since=None):
    from app.services import data_sync_service as dss
    from app.services import m50_sync as m50
    spec = await m50.spec_for(db, target, {})
    return await m50.export_rows(db, spec, since, {}, actor=None)


async def _approve(db, pid, user):
    from app.api.v1.endpoints import data_sync as api
    from app.models.m50_data_sso import SyncProposal
    from app.services import m50_sync
    prop = (await db.execute(select(SyncProposal).where(SyncProposal.id == pid).execution_options(populate_existing=True))).scalar_one()
    return await api.approve_proposal(pid, api.ApproveIn(payload_hash=m50_sync.payload_hash(prop)), db, user)


# ── every exporter runs against the real schema ──────────────────────────────

@DB
@pytest.mark.asyncio
async def test_every_new_target_exports_without_error_on_the_real_schema(world):
    from app.core.tenant_context import company_context
    from app.services import data_sync_service as dss
    from app.services import m60_sync_targets as m60
    async with _S() as db:
        with company_context(world["A"]):
            await m60.set_employees_enabled(db, True)
            for t in sorted(m60.SPECS):
                if m60.SPECS[t].get("exporter") or m60.SPECS[t].get("mode", "write") == "write":
                    rows = await _export(db, t)
                    assert isinstance(rows, list), t
                    for _ts, r in rows:
                        assert set(r) <= set(dss.TARGETS[t]["fields"]) | {"lines"}, (t, set(r) - set(dss.TARGETS[t]["fields"]))
            await db.rollback()


# ── write targets: through the domain rule ───────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_warehouse_zone_location_chain_machines_and_distributors_are_written_and_read_back(world):
    from app.core.tenant_context import company_context
    from app.models.distribution import Distributor
    from app.models.machine_operator import Machine
    from app.models.master import Warehouse
    from app.models.wms import StorageLocation, WarehouseZone
    from app.services import data_sync_service as dss
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            wh = _sync(f"wh {s}", "warehouses", "code", _m("code", "name", "warehouse_type", "city"))
            zn = _sync(f"zn {s}", "warehouse_zones", "code", _m("code", "warehouse_code", "name", "zone_type"))
            lc = _sync(f"lc {s}", "storage_locations", "code", _m("code", "zone_code", "name", "location_type"))
            mc = _sync(f"mc {s}", "machines", "machine_code", _m("machine_code", "machine_name", "machine_family", "status"))
            ds = _sync(f"ds {s}", "distributors", "code", _m("code", "name", "email", "credit_limit"))
            db.add_all([wh, zn, lc, mc, ds])
            await db.commit()
            # zone before its warehouse: refused with the dependency named; nothing written
            r = await dss.run_in(db, zn, [{"code": f"Z-{s}", "warehouse_code": f"WH-{s}", "name": "Chilled", "zone_type": "finished goods"}],
                                 dry_run=False, user="t")
            assert r.counts["error"] == 1 and "synchronise warehouses first" in r.errors[0]["error"]
            await db.commit()
            r = await dss.run_in(db, wh, [{"code": f"WH-{s}", "name": "POVU Nairobi DC", "warehouse_type": "finished goods", "city": "Nairobi"}],
                                 dry_run=False, user="t")
            assert r.counts["create"] == 1
            await db.commit()
            zn = (await db.execute(select(type(zn)).where(type(zn).name == f"zn {s}"))).scalar_one()
            r = await dss.run_in(db, zn, [{"code": f"Z-{s}", "warehouse_code": f"WH-{s}", "name": "Chilled", "zone_type": "finished goods"}],
                                 dry_run=False, user="t")
            assert r.counts["create"] == 1, r.errors
            await db.commit()
            lc = (await db.execute(select(type(lc)).where(type(lc).name == f"lc {s}"))).scalar_one()
            r = await dss.run_in(db, lc, [{"code": f"L-{s}-01", "zone_code": f"Z-{s}", "name": "Rack 1", "location_type": "rack"}],
                                 dry_run=False, user="t")
            assert r.counts["create"] == 1, r.errors
            await db.commit()
            loc = (await db.execute(select(StorageLocation).where(StorageLocation.code == f"L-{s}-01"))).scalar_one()
            assert loc.location_type.value == "RACK"
            # read back with natural keys (zone code, warehouse code)
            rows = dict((r_["code"], r_) for _t, r_ in await _export(db, "storage_locations"))
            assert rows[f"L-{s}-01"]["zone_code"] == f"Z-{s}" and rows[f"L-{s}-01"]["location_type"] == "RACK"
            z = {r_["code"]: r_ for _t, r_ in await _export(db, "warehouse_zones")}
            assert z[f"Z-{s}"]["warehouse_code"] == f"WH-{s}"
            # machines and distributors: upsert, update on the second run, credit terms are admin-run (controlled field)
            mc = (await db.execute(select(type(mc)).where(type(mc).name == f"mc {s}"))).scalar_one()
            r = await dss.run_in(db, mc, [{"machine_code": f"MC-{s}", "machine_name": "Filler 1", "machine_family": "filling", "status": "active"}],
                                 dry_run=False, user="t")
            assert r.counts["create"] == 1, r.errors
            r = await dss.run_in(db, mc, [{"machine_code": f"MC-{s}", "machine_name": "Filler 1 (line 2)", "machine_family": "filling", "status": "maintenance"}],
                                 dry_run=False, user="t")
            assert r.counts["update"] == 1
            await db.commit()
            m = (await db.execute(select(Machine).where(Machine.machine_code == f"MC-{s}"))).scalar_one()
            assert m.status.value == "MAINTENANCE" and m.machine_name.endswith("(line 2)")
            ds = (await db.execute(select(type(ds)).where(type(ds).name == f"ds {s}"))).scalar_one()
            r = await dss.run_in(db, ds, [{"code": f"DIST-{s}", "name": "Mombasa Dealer", "email": "orders@povu-demo.test", "credit_limit": "500000"},
                                          {"code": f"DIST-BAD-{s}", "name": "Bad Mail", "email": "nope"}], dry_run=False, user="t")
            assert r.counts["create"] == 1 and r.counts["error"] == 1
            await db.commit()
            d = (await db.execute(select(Distributor).where(Distributor.code == f"DIST-{s}"))).scalar_one()
            assert d.credit_limit == Decimal("500000.00") and d.status.value == "ACTIVE"
            # rollback of the machine update restores the name
            runs = (await db.execute(select(type(r)).where(type(r).sync_id == mc.id).order_by(type(r).started_at))).scalars().all()
            out = await dss.rollback(db, runs[-1], "t")
            await db.commit()
            assert (await db.execute(select(Machine.machine_name).where(Machine.machine_code == f"MC-{s}"))).scalar_one() == "Filler 1"
            assert out["restored"] >= 1 or out.get("removed") is not None
            assert (await db.execute(select(Warehouse.id).where(Warehouse.code == f"WH-{s}"))).first()
            assert (await db.execute(select(WarehouseZone.id).where(WarehouseZone.code == f"Z-{s}"))).first()


@DB
@pytest.mark.asyncio
async def test_meter_readings_go_through_the_reading_service_and_are_append_only(world):
    from app.core.tenant_context import company_context
    from app.models.utility_management import UtilityAssetCategory, UtilityDevice, UtilityReading
    from app.services import data_sync_service as dss
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            dev = (await db.execute(select(UtilityDevice).limit(1))).scalar_one_or_none()
            if dev is None:
                from app.models.utility_management import DeviceType, UtilityType
                dev = UtilityDevice(device_code=f"MTR-{s}", name="POVU main water meter", device_type=list(DeviceType)[0],
                                    utility_type=list(UtilityType)[0], unit_of_measure="m3")
                db.add(dev)
                await db.flush()
            code = dev.device_code
            sync = _sync(f"ur {s}", "utility_readings", "reading_no", _m("reading_no", "device_code", "reading_datetime", "raw_value", "unit_of_measure"))
            db.add(sync)
            await db.commit()
            rows = [{"reading_no": f"RD-{s}-1", "device_code": code, "reading_datetime": "2026-12-01T08:00:00+00:00", "raw_value": "100.5", "unit_of_measure": "m3"},
                    {"reading_no": f"RD-{s}-2", "device_code": code, "reading_datetime": "2026-12-01T08:00:00+00:00", "raw_value": "101", "unit_of_measure": "m3"},
                    {"reading_no": f"RD-{s}-3", "device_code": "NOPE", "reading_datetime": "2026-12-02T08:00:00+00:00", "raw_value": "1", "unit_of_measure": "m3"}]
            r = await dss.run_in(db, sync, rows, dry_run=False, user="t", actor=await _user(db, "meter", ("utility_management.create",)))
            await db.commit()
            assert r.counts["error"] == 2, (r.counts, r.errors)
            msgs = " ".join(e["error"] for e in r.errors)
            assert "Duplicate reading" in msgs and "synchronise utility_devices first" in msgs
            got = (await db.execute(select(UtilityReading).where(UtilityReading.reading_no == f"RD-{s}-1"))).scalar_one()
            assert got.raw_value == Decimal("100.5000") and got.validated_status is not None
            assert (await db.execute(select(UtilityReading).where(UtilityReading.reading_no == f"RD-{s}-2"))).first() is None
            # an already-synced reading is never changed
            r = await dss.run_in(db, sync, [{**rows[0], "raw_value": "999"}], dry_run=False, user="t", full_snapshot=False)
            assert r.counts["update"] == 0
            await db.commit()
            exported = {r_["reading_no"]: r_ for _t, r_ in await _export(db, "utility_readings")}
            assert exported[f"RD-{s}-1"]["device_code"] == code


# ── propose targets: second-person approval through the domain ───────────────

@DB
@pytest.mark.asyncio
async def test_supplier_price_proposal_is_approved_by_a_second_person_and_history_keeps_the_old_price(world):
    from fastapi import HTTPException
    from app.core.tenant_context import company_context
    from app.models.m50_data_sso import SyncProposal
    from app.models.master import Material, Supplier
    from app.models.procurement_suggestion import SupplierItemPrice, SupplierItemPriceRevision
    from app.services import data_sync_service as dss
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            sup, mat = Supplier(code=f"SP-{s}", name="Pack Supplies Ltd"), Material(code=f"PM-{s}", name="POVU pouch film", material_type="PACKAGING")
            db.add_all([sup, mat])
            sync = _sync(f"sp {s}", "supplier_prices", "price_key", _m("supplier_code", "material_code", "unit_price", "currency", "moq"))
            proposer = await _user(db, "buyer1", ("procurement.create",))
            approver = await _user(db, "buyer2", ("procurement.create",))
            viewer = await _user(db, "viewer", ("procurement.view",))
            db.add(sync)
            await db.commit()
            sync_id, sup_id = sync.id, sup.id
            row = {"supplier_code": f"SP-{s}", "material_code": f"PM-{s}", "unit_price": "12.50", "currency": "KES", "moq": "100"}
            dry = await dss.run_in(db, sync, [row], dry_run=True, user=proposer.username)
            assert dry.counts["propose"] == 1
            await db.rollback()
            assert (await db.execute(select(SyncProposal).where(SyncProposal.sync_id == sync_id))).first() is None
            sync = await db.get(type(sync), sync_id)
            bad = await dss.run_in(db, sync, [{**row, "unit_price": "-1"}, {**row, "supplier_code": "NOPE"}], dry_run=False, user=proposer.username)
            await db.commit()
            assert bad.counts["error"] == 2 and bad.counts["propose"] == 0
            await dss.run_in(db, sync, [row], dry_run=False, user=proposer.username)
            await db.commit()
            prop = (await db.execute(select(SyncProposal).where(SyncProposal.sync_id == sync_id))).scalar_one()
            pid = prop.id
            assert prop.status == "PENDING" and prop.key == f"SP-{s}|PM-{s}"
            assert (await db.execute(select(SupplierItemPrice).where(SupplierItemPrice.unit_price == Decimal("12.50")))).first() is None
            with pytest.raises(HTTPException) as e:
                await _approve(db, pid, proposer)
            assert e.value.status_code == 403
            await db.rollback()
            with pytest.raises(HTTPException) as e:
                await _approve(db, pid, viewer)
            assert e.value.status_code == 403
            await db.rollback()
            assert (await _approve(db, pid, approver))["status"] == "APPLIED"
            price = (await db.execute(select(SupplierItemPrice).where(SupplierItemPrice.supplier_id == sup_id))).scalar_one()
            price_id = price.id
            assert price.unit_price == Decimal("12.5000") and price.changed_by == approver.id
            # a later price for the same pair is a new proposal; approving updates the price and the history keeps both
            await dss.run_in(db, sync, [{**row, "unit_price": "13.75"}], dry_run=False, user=proposer.username, full_snapshot=False)
            await db.commit()
            prop2 = (await db.execute(select(SyncProposal).where(SyncProposal.sync_id == sync_id).execution_options(populate_existing=True))).scalar_one()
            assert prop2.status == "PENDING"
            assert (await _approve(db, pid, approver))["status"] == "APPLIED"
            await db.commit()
            revs = (await db.execute(select(SupplierItemPriceRevision.unit_price).where(SupplierItemPriceRevision.price_id == price_id)
                                     .order_by(SupplierItemPriceRevision.revision_no))).scalars().all()
            assert [str(x) for x in revs] == ["12.5000", "13.7500"]
            exported = {r_["price_key"]: r_ for _t, r_ in await _export(db, "supplier_prices")}
            assert exported[f"SP-{s}|PM-{s}"]["unit_price"] == Decimal("13.7500")
            revrows = [r_ for _t, r_ in await _export(db, "supplier_price_revs") if r_["supplier_code"] == f"SP-{s}"]
            assert sorted(r_["revision_no"] for r_ in revrows) == [1, 2]


@DB
@pytest.mark.asyncio
async def test_maintenance_order_and_courier_update_proposals_apply_through_the_domain(world):
    from app.core.tenant_context import company_context
    from app.models.maintenance import Asset, PMPlan, PMWorkOrder
    from app.models.m50_data_sso import SyncProposal
    from app.models.master import Product, Warehouse
    from app.models.sales import Customer, SalesOrder, Shipment
    from app.services import data_sync_service as dss
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            asset = Asset(asset_no=f"AS-{s}", name="POVU Filler 1")
            db.add(asset)
            await db.flush()
            db.add(PMPlan(asset_id=asset.id, name="Monthly lubrication"))
            wh = Warehouse(code=f"SW-{s}", name="Ship WH", warehouse_type="FINISHED_GOODS")
            cust = Customer(code=f"SC-{s}", name="Duka Ship")
            db.add_all([wh, cust])
            await db.flush()
            so = SalesOrder(order_no=f"SSO-{s}", customer_id=cust.id, order_date=date(2026, 12, 1), requested_delivery_date=date(2026, 12, 5))
            db.add(so)
            await db.flush()
            sh = Shipment(shipment_no=f"SH-{s}", so_id=so.id, warehouse_id=wh.id, scheduled_date=date(2026, 12, 3))
            db.add(sh)
            mo = _sync(f"mo {s}", "maintenance_orders", "wo_no", _m("wo_no", "asset_no", "plan_name", "scheduled_date"))
            sy = _sync(f"sh {s}", "shipments", "shipment_no", _m("shipment_no", "carrier", "tracking_number", "courier_status", "note"))
            p1 = await _user(db, "cmms", ("maintenance.create", "logistics.edit"))
            p2 = await _user(db, "planner", ("maintenance.create", "logistics.edit"))
            nobody = await _user(db, "nobody", ("maintenance.view",))
            db.add_all([mo, sy])
            await db.commit()
            wo = {"wo_no": f"WO-{s}", "asset_no": f"AS-{s}", "plan_name": "Monthly lubrication", "scheduled_date": "2026-12-10"}
            r = await dss.run_in(db, mo, [wo, {**wo, "wo_no": f"WO-X-{s}", "plan_name": "No such plan"}], dry_run=False, user=p1.username)
            await db.commit()
            assert r.counts["propose"] == 1 and r.counts["error"] == 1
            prop = (await db.execute(select(SyncProposal).where(SyncProposal.sync_id == mo.id))).scalar_one()
            pid = prop.id
            assert (await db.execute(select(PMWorkOrder).where(PMWorkOrder.wo_no == f"WO-{s}"))).first() is None
            from fastapi import HTTPException
            with pytest.raises(HTTPException) as e:
                await _approve(db, pid, nobody)
            assert e.value.status_code == 403
            await db.rollback()
            assert (await _approve(db, pid, p2))["status"] == "APPLIED"
            await db.commit()
            w = (await db.execute(select(PMWorkOrder).where(PMWorkOrder.wo_no == f"WO-{s}"))).scalar_one()
            assert w.status.value == "PENDING"
            assert f"WO-{s}" in {r_["wo_no"] for _t, r_ in await _export(db, "maintenance_orders")}
            # courier update: tracking data and a note only, never the shipment status
            r = await dss.run_in(db, sy, [{"shipment_no": f"SH-{s}", "carrier": "POVU Courier", "tracking_number": "TRK-1", "courier_status": "out for delivery", "note": "driver en route"},
                                          {"shipment_no": "NOPE", "tracking_number": "x"}, {"shipment_no": f"SH-{s}", "courier_status": "teleported"}],
                                 dry_run=False, user=p1.username)
            await db.commit()
            assert r.counts["propose"] == 1 and r.counts["error"] == 2
            pid = (await db.execute(select(SyncProposal.id).where(SyncProposal.sync_id == sy.id))).scalar_one()
            assert (await _approve(db, pid, p2))["status"] == "APPLIED"
            await db.commit()
            sh = (await db.execute(select(Shipment).where(Shipment.shipment_no == f"SH-{s}"))).scalar_one()
            assert sh.status.value == "PENDING" and sh.tracking_number == "TRK-1" and "OUT_FOR_DELIVERY" in sh.delivery_notes
            ex = {r_["shipment_no"]: r_ for _t, r_ in await _export(db, "shipments")}
            assert ex[f"SH-{s}"]["carrier"] == "POVU Courier" and ex[f"SH-{s}"]["order_no"] == f"SSO-{s}"


# ── read targets with real rows ──────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_production_quality_and_stock_read_targets_return_natural_keys(world):
    from app.core.tenant_context import company_context
    from app.models.bom import AdvancedBOM, AdvancedBOMLine
    from app.models.inventory import Lot, SerialNumber
    from app.models.master import Material, Product, Supplier, Warehouse
    from app.models.production import ProductionOrder
    from app.models.quality import QCInspection, QCTestResult
    from app.models.recipe import Recipe, RecipeItem
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            prod = Product(sku=f"POVU-ALC-{s}", name="POVU AllClean 1 L", category="HOUSEHOLD", selling_price=Decimal("350"))
            mat = Material(code=f"RM-{s}", name="POVU surfactant base", material_type="RAW")
            sup = Supplier(code=f"RS-{s}", name="Chem Supplies")
            wh = Warehouse(code=f"RW-{s}", name="Read WH", warehouse_type="FINISHED_GOODS")
            db.add_all([prod, mat, sup, wh])
            await db.flush()
            bom = AdvancedBOM(bom_code=f"BOM-{s}", bom_name="AllClean formula", bom_type="FORMULA", product_id=prod.id, base_qty=Decimal("100"),
                              base_uom="KG", version_no="1", revision_no="0", lifecycle="DRAFT")
            db.add(bom)
            await db.flush()
            db.add(AdvancedBOMLine(bom_id=bom.id, line_no=1, component_type="RAW", item_type="MATERIAL", item_id=mat.id, item_code=mat.code,
                                   item_name=mat.name, required_qty=Decimal("12.5"), required_uom="KG", basis_type="PER_BATCH"))
            rec = Recipe(product_id=prod.id, version="v1", name="AllClean v1", bom_id=bom.id)
            db.add(rec)
            await db.flush()
            db.add(RecipeItem(recipe_id=rec.id, material_id=mat.id, line_no=1, quantity=Decimal("12.5"), unit="KG"))
            po = ProductionOrder(order_no=f"PRD-{s}", product_id=prod.id, recipe_id=rec.id, bom_id=bom.id, planned_quantity=Decimal("1000"),
                                 uom="PCS", target_warehouse_id=wh.id, scheduled_start=datetime(2026, 12, 8, 6, tzinfo=timezone.utc),
                                 scheduled_end=datetime(2026, 12, 8, 14, tzinfo=timezone.utc))
            lot = Lot(lot_number=f"LOT-{s}", product_id=prod.id, supplier_id=sup.id, expiry_date=date(2027, 12, 1))
            db.add_all([po, lot])
            await db.flush()
            db.add(SerialNumber(serial_no=f"SN-{s}", product_id=prod.id, lot_id=lot.id, warehouse_id=wh.id))
            insp = QCInspection(inspection_no=f"QCI-{s}", qc_type="FINISHED_GOODS", inspection_date=date(2026, 12, 8), lot_number=f"LOT-{s}",
                                production_order_id=po.id)
            db.add(insp)
            await db.flush()
            db.add(QCTestResult(inspection_id=insp.id, parameter_name="pH", parameter_type="NUMERIC", numeric_value=Decimal("7.2"),
                                min_spec=Decimal("6.5"), max_spec=Decimal("8.0"), is_passed=True))
            await db.commit()
            async def one(target, key, value):
                return next(r_ for _t, r_ in await _export(db, target) if r_[key] == value)
            r_ = await one("production_orders", "order_no", f"PRD-{s}")
            assert (r_["sku"], r_["bom_code"], r_["recipe_version"], r_["target_warehouse_code"], r_["status"]) == (
                f"POVU-ALC-{s}", f"BOM-{s}", "v1", f"RW-{s}", "PLANNED")
            assert (await one("recipes", "recipe_key", f"POVU-ALC-{s}|v1"))["bom_code"] == f"BOM-{s}"
            ri = await one("recipe_items", "item_key", f"POVU-ALC-{s}|v1|1")
            assert ri["material_code"] == f"RM-{s}" and ri["quantity"] == Decimal("12.5000")
            assert (await one("boms", "bom_code", f"BOM-{s}"))["sku"] == f"POVU-ALC-{s}"
            assert (await one("bom_lines", "line_key", f"BOM-{s}|1"))["item_code"] == f"RM-{s}"
            lt = await one("lots", "lot_number", f"LOT-{s}")
            assert lt["sku"] == f"POVU-ALC-{s}" and lt["supplier_code"] == f"RS-{s}" and lt["lot_key"] == f"POVU-ALC-{s}|LOT-{s}"
            sn = await one("serial_numbers", "serial_no", f"SN-{s}")
            assert sn["lot_number"] == f"LOT-{s}" and sn["warehouse_code"] == f"RW-{s}"
            qr = await one("qc_results", "result_key", f"QCI-{s}|pH")
            assert qr["is_passed"] is True and qr["lot_number"] == f"LOT-{s}" and qr["qc_type"] == "FINISHED_GOODS"
            # incremental: nothing changed after the newest watermark
            newest = max(t for t, _r in await _export(db, "production_orders"))
            assert await _export(db, "production_orders", since=newest) == []


# ── employees: off by default, HR right ──────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_employee_export_is_off_until_enabled_and_hides_pay_and_bank_data(world):
    from app.core.tenant_context import company_context
    from app.models.hr import Employee
    from app.services import data_sync_service as dss
    from app.services import m60_sync_targets as m60
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            db.add(Employee(employee_code=f"E-{s}", full_name="POVU Test Operator", department="Production", role="Operator",
                            hire_date=date(2026, 1, 5), bank_account="0123456789", mpesa_number="254700000001"))
            await db.commit()
            await m60.set_employees_enabled(db, False)
            await db.commit()
            with pytest.raises(dss.SyncError) as e:
                await _export(db, "employees")
            assert e.value.status == 403 and "personal data" in str(e.value)
            await m60.set_employees_enabled(db, True)
            await db.commit()
            rows = [r_ for _t, r_ in await _export(db, "employees") if r_["employee_code"] == f"E-{s}"]
            assert len(rows) == 1 and rows[0]["full_name"] == "POVU Test Operator"
            assert not ({"bank_account", "mpesa_number", "salary_grade"} & set(rows[0]))
            await m60.set_employees_enabled(db, False)
            await db.commit()


# ── tenancy ──────────────────────────────────────────────────────────────────

@DB
@pytest.mark.asyncio
async def test_a_second_company_sees_none_of_the_first_companys_rows_or_proposals(world):
    from fastapi import HTTPException
    from app.core.tenant_context import company_context
    from app.models.distribution import Distributor
    from app.models.m50_data_sso import SyncProposal
    from app.models.master import Material, Supplier
    from app.services import data_sync_service as dss
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            db.add(Distributor(code=f"TEN-{s}", name="Tenant A Dealer"))
            db.add_all([Supplier(code=f"TS-{s}", name="Tenant A supplier"), Material(code=f"TM-{s}", name="Tenant A film", material_type="PACKAGING")])
            sync = _sync(f"tn {s}", "supplier_prices", "price_key", _m("supplier_code", "material_code", "unit_price"))
            a_user = await _user(db, "ta1", ("procurement.create",))
            a_appr = await _user(db, "ta2", ("procurement.create",))
            db.add(sync)
            await db.commit()
            await dss.run_in(db, sync, [{"supplier_code": f"TS-{s}", "material_code": f"TM-{s}", "unit_price": "5"}], dry_run=False, user=a_user.username)
            await db.commit()
            pid = (await db.execute(select(SyncProposal.id).where(SyncProposal.sync_id == sync.id))).scalar_one()
            assert f"TEN-{s}" in {r_["code"] for _t, r_ in await _export(db, "distributors")}
            await db.rollback()
        with company_context(world["B"]):
            b_user = await _user(db, "tb1", ("procurement.create",))
            assert f"TEN-{s}" not in {r_["code"] for _t, r_ in await _export(db, "distributors")}
            assert await _export(db, "supplier_prices") == []
            assert (await db.execute(select(SyncProposal).where(SyncProposal.id == pid))).first() is None
            from app.api.v1.endpoints import data_sync as api
            with pytest.raises(HTTPException) as e:
                await api.reject_proposal(pid, db, b_user)
            assert e.value.status_code == 404
            await db.rollback()
        with company_context(world["A"]):
            prop = await db.get(SyncProposal, pid)
            assert prop.status == "PENDING"
