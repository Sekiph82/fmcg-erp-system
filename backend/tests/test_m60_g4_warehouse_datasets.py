"""M60.G4 (YENI-3) warehouse export datasets for the data-sync read targets: shape checks (no DB) and a run against a disposable
PostgreSQL (ECO_DB=1, app as a NON-superuser role) that exports them as Parquet/CSV to a local S3-compatible store (stands in for the
company's own MinIO) incrementally, per company."""
import asyncio
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m60g4w_app", "m60g4wapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

from app.services import parquet_service as pqs  # noqa: E402
from app.services import warehouse_export_service as wes  # noqa: E402

NEW = ["supplier_prices", "recipes", "recipe_items", "boms", "bom_lines", "production_orders", "machines", "maintenance_orders", "qc_specs",
       "qc_inspections", "qc_results", "warehouses", "warehouse_zones", "storage_locations", "lots", "serial_numbers", "shipments", "distributors",
       "utility_readings", "utility_devices"]
PERSONAL = {"email", "phone", "contact_person", "technician", "full_name", "bank_account", "mpesa_number", "salary_grade", "address", "tax_id", "notes"}


def test_new_datasets_match_the_models_and_hold_nothing_personal():
    import app.models  # noqa: F401
    from app.db.base import Base
    from app.services import warehouse_cloud_writers as cw
    assert set(NEW) <= set(wes.DATASETS) and "employees" not in wes.DATASETS
    for d in NEW:
        spec = wes.DATASETS[d]
        t = Base.metadata.tables[spec["table"]]
        assert spec["columns"][0] == "id" and {"id", "updated_at"} <= set(spec["columns"]), d
        assert all(c in t.c for c in spec["columns"]), (d, [c for c in spec["columns"] if c not in t.c])
        assert not PERSONAL & set(spec["columns"]), (d, PERSONAL & set(spec["columns"]))
        assert len(d) <= 40 and "company_id" not in spec["columns"]
        types = pqs.dataset_types(spec["table"], spec["columns"])           # Parquet schema derives
        kinds = cw.erp_types(d, spec["columns"])                           # Snowflake/BigQuery column types derive
        assert set(types) == set(kinds) == set(spec["columns"])
        for kind in kinds.values():
            cw.sf_type(kind)
            cw.bq_type(kind)


def test_every_new_dataset_serializes_in_all_formats():
    for d in NEW:
        spec = wes.DATASETS[d]
        row = {c: None for c in spec["columns"]}
        row["id"] = uuid.uuid4()
        row["updated_at"] = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for fmt in ("csv", "jsonl", "parquet"):
            assert wes.serialize([row], spec["columns"], fmt, spec["table"])
    csv_b = wes.serialize([{"id": "1", "code": "WH-1"}], ["id", "code"], "csv")
    assert csv_b.decode().splitlines() == ["id,code", "1,WH-1"]


def test_cloud_targets_are_still_off_until_configured_and_approved():
    from types import SimpleNamespace
    for kind in ("SNOWFLAKE", "BIGQUERY"):
        with pytest.raises(wes.ExportError) as e:
            wes.writer(SimpleNamespace(kind=kind, secret=None))
        assert "NOT_CONFIGURED" in str(e.value)
    from app.core.config import settings
    assert settings.WAREHOUSE_LIVE_ENABLED is False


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


@DB
@pytest.mark.asyncio
async def test_new_datasets_export_incrementally_to_an_s3_compatible_store_per_company(world, monkeypatch):
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.models.distribution import Distributor
    from app.models.inventory import Lot
    from app.models.machine_operator import Machine
    from app.models.master import Product, Warehouse
    from app.models.warehouse_export import ExportJob, ExportTarget
    from app.models.wms import StorageLocation, WarehouseZone
    from tests.provider_sim import s3_app
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    endpoint = s3_app.serve()
    s = world["s"]
    async with _S() as db:
        with company_context(world["A"]):
            wh = Warehouse(code=f"WX-{s}", name="POVU Export DC", warehouse_type="FINISHED_GOODS", city="Nairobi")
            db.add(wh)
            await db.flush()
            zn = WarehouseZone(warehouse_id=wh.id, code=f"ZX-{s}", name="Dry", zone_type="FINISHED_GOODS")
            prod = Product(sku=f"POVU-ALC-{s}", name="POVU AllClean 1 L", category="HOUSEHOLD", selling_price=Decimal("350"))
            db.add_all([zn, prod, Machine(machine_code=f"MX-{s}", machine_name="Filler", machine_family="FILLING"),
                        Distributor(code=f"DX-{s}", name="Export Dealer", email="secret-dealer@povu-demo.test", phone="+254700000001", credit_limit=Decimal("100000"))])
            await db.flush()
            db.add_all([StorageLocation(zone_id=zn.id, code=f"LX-{s}", name="Rack 1"), Lot(lot_number=f"LOTX-{s}", product_id=prod.id, expiry_date=date(2027, 12, 1))])
            tgt = ExportTarget(name=f"minio-{s}", kind="S3", config={"endpoint_url": endpoint, "bucket": "erp", "prefix": f"povu{s}", "access_key": "k"},
                               secret=wes.encrypt("secret"))
            db.add(tgt)
            await db.flush()
            jobs = {d: ExportJob(target_id=tgt.id, dataset=d, file_format="parquet", known_ids=[], schema_cols=[])
                    for d in ("warehouses", "warehouse_zones", "storage_locations", "machines", "distributors", "lots")}
            db.add_all(jobs.values())
            await db.commit()
            ids = {d: j.id for d, j in jobs.items()}
            for d, jid in ids.items():
                run = await wes.run_job(db, await db.get(ExportJob, jid))
                assert run.status == "DONE" and run.rows >= 1, (d, run.error)
                data_files = [f for f in run.files if f.endswith(".parquet")]
                rows, info = pqs.read(s3_app.STORE[data_files[0].replace("s3://", "")])
                assert info["rows"] == run.rows and {"id", "updated_at"} <= set(rows[0])
            dist = next(r for f, b in s3_app.STORE.items() if "distributors/" in f and f.endswith(".parquet") for r in pqs.read(b)[0] if r["code"] == f"DX-{s}")
            assert "email" not in dist and "phone" not in dist and "secret-dealer" not in str(dist)       # no contact data in the warehouse
            # incremental: nothing new -> nothing written; one change travels alone
            again = await wes.run_job(db, await db.get(ExportJob, ids["machines"]))
            assert again.status == "DONE" and again.rows == 0
            m = (await db.execute(select(Machine).where(Machine.machine_code == f"MX-{s}"))).scalar_one()
            m.machine_name = "Filler 2"
            await db.commit()
            third = await wes.run_job(db, await db.get(ExportJob, ids["machines"]))
            assert third.rows == 1
            changed = pqs.read(s3_app.STORE[[f for f in third.files if f.endswith(".parquet")][0].replace("s3://", "")])[0]
            assert changed[0]["machine_name"] == "Filler 2"
    # another company's job exports only its own rows
    async with _S() as db:
        with company_context(world["B"]):
            tb = ExportTarget(name=f"minio-b-{s}", kind="S3", config={"endpoint_url": endpoint, "bucket": "erp", "prefix": f"coast{s}", "access_key": "k"},
                              secret=wes.encrypt("secret"))
            db.add(tb)
            await db.flush()
            jb = ExportJob(target_id=tb.id, dataset="warehouses", file_format="csv", known_ids=[], schema_cols=[])
            db.add(jb)
            await db.commit()
            run = await wes.run_job(db, await db.get(ExportJob, jb.id))
            assert run.status == "DONE" and run.rows == 0
            assert not any(f.startswith(f"erp/coast{s}/warehouses/") and f.endswith(".csv") and f"WX-{s}".encode() in b for f, b in s3_app.STORE.items())
