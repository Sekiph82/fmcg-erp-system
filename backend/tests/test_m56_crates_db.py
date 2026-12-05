"""M56.S02.T003 order crates and scan-to-load on a disposable DB (ECO_DB=1), app as a NON-superuser role.

Synthetic POVU data only. Labels go through the real pdf-render sidecar (node). Covers: packing a 3-crate order prints 3 labels
1/3..3/3 with route/stop, customer and order (EN and TR); loading order is the last stop first; a crate of another trip and an
unknown label are refused; the trip cannot depart (field app start or dispatcher PATCH) with an unscanned crate; a loaded crate
cannot be repacked; the POD (field app and staff) delivers the crates and moves the shop's returnable crate balance by the empties
collected; company isolation and FORCE RLS on the new tables.
"""
import asyncio
import json
import os
import socket
import subprocess
import tempfile
import time
import uuid
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
ROLE, ROLE_PW = "m56cr_app", "m56crapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import

D = "/api/v1/delivery"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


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

    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company, UserCompanyAccess
    from app.models.delivery import DeliveryTrip, TripOrder
    from app.models.master import Warehouse, WarehouseType
    from app.models.role import Permission, Role
    from app.models.sales import Customer, CustomerChannel, SalesOrder, Shipment, ShipmentStatus, SOStatus
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)   # rows below go to the default company A
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        B = Company(name=f"POVU Coast {s}", short_code=f"PK{s}"[:20], country="Kenya", base_currency="KES", is_active=True)
        db.add(B)

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        disp_p = [await perm(c) for c in ("sales.view", "sales.create", "sales.edit")]
        r_disp = Role(name=f"m56-cr-dispatch-{s}", description="synthetic", permissions=disp_p)
        r_drv = Role(name=f"m56-cr-driver-{s}", description="synthetic", permissions=[disp_p[0]])
        users = {}
        for key, role, comp in (("disp", r_disp, A), ("drv", r_drv, A), ("coast", r_disp, B)):
            u = User(email=f"m56cr-{key}-{s}@example.com", username=f"m56cr{key}{s}", full_name=f"POVU {key}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = (u, comp)
        wh = Warehouse(code=f"WH-CR-{s}", name="POVU dispatch dock", warehouse_type=WarehouseType.FINISHED_GOODS, is_active=True)
        shops = [Customer(code=f"DUKA{i}-{s}", name=f"Duka Safi {i} {s}", channel=CustomerChannel.RETAIL, currency="KES",
                          address=f"Kawangware Market stall {i}", phone="0700000000") for i in (1, 2, 3)]
        db.add_all([wh, *shops])
        await db.flush()
        for u, comp in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=comp.id, is_default=True))
        ships = []
        for i, shop in enumerate(shops, 1):
            so = SalesOrder(order_no=f"SO-CR{i}-{s}", customer_id=shop.id, order_date=date.today(),
                            requested_delivery_date=date.today(), currency="KES", status=SOStatus.CONFIRMED)
            db.add(so)
            await db.flush()
            sh = Shipment(shipment_no=f"SH-CR{i}-{s}", so_id=so.id, warehouse_id=wh.id, status=ShipmentStatus.PENDING,
                          scheduled_date=date.today())
            db.add(sh)
            ships.append(sh)
        await db.flush()
        t1 = DeliveryTrip(trip_no=f"TRIP-CR1-{s}", trip_date=date.today(), driver_user_id=users["drv"][0].id, vehicle_plate="KDA 001P")
        t2 = DeliveryTrip(trip_no=f"TRIP-CR2-{s}", trip_date=date.today(), vehicle_plate="KDA 002P")
        db.add_all([t1, t2])
        await db.flush()
        stops = [TripOrder(trip_id=t1.id, shipment_id=ships[0].id, delivery_sequence=1),
                 TripOrder(trip_id=t1.id, shipment_id=ships[1].id, delivery_sequence=2),
                 TripOrder(trip_id=t2.id, shipment_id=ships[2].id, delivery_sequence=1)]
        db.add_all(stops)
        await db.flush()
        await db.execute(text("UPDATE user_role SET company_id = :b WHERE user_id = :u"), {"b": B.id, "u": users["coast"][0].id})
        await db.commit()
        w.update(A=A.id, B=B.id, t1=t1.id, t2=t2.id, ships=[x.id for x in ships], ship_no=[x.shipment_no for x in ships],
                 shops=[x.id for x in shops], stops=[x.id for x in stops], **{k: u.id for k, (u, _) in users.items()})
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


SIDECAR = Path(__file__).resolve().parents[2] / "services" / "pdf-render"
TOKEN = "m56-crates-" + uuid.uuid4().hex


@pytest.fixture(scope="module")
def sidecar():
    if not RUN:
        pytest.skip("ECO_DB not set")
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    proc = subprocess.Popen(["node", "server.mjs"], cwd=SIDECAR, env={**os.environ, "INTERNAL_SERVICE_TOKEN": TOKEN, "PORT": str(port),
                                                                         "HOST": "127.0.0.1"}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    proc.terminate()
    proc.wait(10)


@pytest.fixture(autouse=True)
async def _env(monkeypatch, request, tmp_path):
    from app.core import provider_http
    from app.core.config import settings
    monkeypatch.setattr(settings, "DOCUMENT_STORAGE_PATH", str(tmp_path))
    if "sidecar" in request.fixturenames:
        url = request.getfixturevalue("sidecar")
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_MODE", "local")
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_HOSTS", url.split("//")[1])
        monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", TOKEN)
        monkeypatch.setattr(settings, "PDF_RENDER_URL", url)
    provider_http.set_test_transport(None)
    yield
    from app.db.session import engine
    await engine.dispose()


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m56cr.test",
                             headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def _extract(pdf: bytes) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(pdf)
    try:
        out = subprocess.run(["node", "test/extract.mjs", f.name], cwd=SIDECAR, capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert out.returncode == 0, out.stderr[-500:]
        return json.loads(out.stdout)
    finally:
        os.unlink(f.name)


@pytest.mark.asyncio
async def test_pack_three_crates_prints_three_labels_with_route_and_k_of_n(world, sidecar):
    w = world
    async with client(w["disp"]) as c:
        r = await c.post(f"{D}/shipments/{w['ships'][0]}/crates", json={"count": 3})
        assert r.status_code == 201, r.text
        assert [x["code"] for x in r.json()] == [f"{w['ship_no'][0]}-{i:02d}" for i in (1, 2, 3)]
        assert (await c.post(f"{D}/shipments/{w['ships'][0]}/crates", json={"count": 0})).status_code == 422
        for loc, stop in (("en", "Stop"), ("tr", "Durak")):
            r = await c.get(f"/api/v1/document-templates/render/CRATE_LABEL/{w['ships'][0]}?locale={loc}")
            assert r.status_code == 200 and r.headers["content-type"] == "application/pdf", r.text
            pdf = _extract(r.content)
            assert pdf["pages"] == 3, "one label per crate"
            page = " ".join((" ".join(pdf["texts"]) if isinstance(pdf["texts"], list) else str(pdf["texts"])).split())
            for k in ("1/3", "2/3", "3/3", f"TRIP-CR1-{w['s']} · {stop} 1", f"Duka Safi 1 {w['s']}", "Kawangware Market stall 1",
                      f"SO-CR1-{w['s']}", f"{w['ship_no'][0]}-03"):
                assert k in page, (loc, k)
        # a shipment with no crates has nothing to print
        assert (await c.get(f"/api/v1/document-templates/render/CRATE_LABEL/{w['ships'][2]}")).status_code == 409


@pytest.mark.asyncio
async def test_scan_to_load_blocks_wrong_trip_and_departure_with_missing_crates(world):
    w = world
    async with client(w["disp"]) as c:
        if not (await c.get(f"{D}/shipments/{w['ships'][0]}/crates")).json():
            await c.post(f"{D}/shipments/{w['ships'][0]}/crates", json={"count": 3})
        await c.post(f"{D}/shipments/{w['ships'][1]}/crates", json={"count": 2})
        await c.post(f"{D}/shipments/{w['ships'][2]}/crates", json={"count": 1})
        load = (await c.get(f"{D}/trips/{w['t1']}/load")).json()
        assert load["expected"] == 5 and load["loaded"] == 0
        assert [x["stop"] for x in load["crates"]] == [2, 2, 1, 1, 1], "the last stop is loaded first"
        # a crate of trip 2 on trip 1, and an unknown label
        r = await c.post(f"{D}/trips/{w['t1']}/load-scan", json={"code": f"{w['ship_no'][2]}-01"})
        assert r.status_code == 409 and "not for this trip" in r.json()["detail"]
        assert (await c.post(f"{D}/trips/{w['t1']}/load-scan", json={"code": "SH-NOPE-99"})).status_code == 404
        first = await c.post(f"{D}/trips/{w['t1']}/load-scan", json={"code": f"{w['ship_no'][1]}-01"})
        assert first.status_code == 200 and first.json() == {"code": f"{w['ship_no'][1]}-01", "stop": 2, "seq": 1, "duplicate": False}
        again = await c.post(f"{D}/trips/{w['t1']}/load-scan", json={"code": f"{w['ship_no'][1]}-01"})
        assert again.json()["duplicate"] is True
        assert (await c.get(f"{D}/trips/{w['t1']}")).json()["status"] == "LOADING"
        # a loaded order cannot be repacked
        assert (await c.post(f"{D}/shipments/{w['ships'][1]}/crates", json={"count": 4})).status_code == 409
        # departure refused with 4 crates missing: dispatcher PATCH ...
        r = await c.patch(f"{D}/trips/{w['t1']}", json={"status": "IN_TRANSIT"})
        assert r.status_code == 409 and "4 crate(s)" in r.json()["detail"]
    async with client(w["drv"]) as c:                    # ... and the driver's Start in the field app
        r = await c.post(f"/api/v1/field/trips/{w['t1']}/start")
        assert r.status_code == 409 and "not scanned" in r.json()["detail"]
    async with client(w["disp"]) as c:
        for code in (f"{w['ship_no'][1]}-02", *(f"{w['ship_no'][0]}-{i:02d}" for i in (1, 2, 3))):
            assert (await c.post(f"{D}/trips/{w['t1']}/load-scan", json={"code": code})).status_code == 200
        load = (await c.get(f"{D}/trips/{w['t1']}/load")).json()
        assert load["loaded"] == 5 and load["missing"] == []
    async with client(w["drv"]) as c:
        assert (await c.post(f"/api/v1/field/trips/{w['t1']}/start")).json()["status"] == "IN_TRANSIT"
    async with client(w["disp"]) as c:                   # after departure nothing more is loaded onto it
        assert (await c.post(f"{D}/trips/{w['t1']}/load-scan", json={"code": f"{w['ship_no'][0]}-01"})).status_code == 409


@pytest.mark.asyncio
async def test_pod_delivers_crates_and_moves_the_shop_crate_balance(world):
    w = world
    async with client(w["drv"]) as c:                    # field app POD for stop 1 with 2 empties collected
        r = await c.post(f"/api/v1/field/trip-orders/{w['stops'][0]}/deliver", data={"received_by": "Duka owner", "crates_returned": "2"},
                         files={"signature": ("sig.png", PNG, "image/png")})
        assert r.status_code == 201, r.text
    async with client(w["disp"]) as c:
        assert {x["status"] for x in (await c.get(f"{D}/shipments/{w['ships'][0]}/crates")).json()} == {"DELIVERED"}
        bal = (await c.get(f"{D}/customers/{w['shops'][0]}/crates")).json()
        assert (bal["delivered"], bal["returned"], bal["balance"]) == (3, 2, 1)
        # staff POD for stop 2 (no empties): the shop holds both crates
        r = await c.post(f"{D}/pod", json={"shipment_id": str(w["ships"][1]), "trip_order_id": str(w["stops"][1]),
                                           "received_by": "Duka owner 2"})
        assert r.status_code == 201, r.text
        assert (await c.get(f"{D}/customers/{w['shops'][1]}/crates")).json()["balance"] == 2
        assert (await c.get(f"{D}/trips/{w['t1']}/load")).json()["empties_collected"] == 2
        assert (await c.post(f"{D}/pod", json={"shipment_id": str(w["ships"][1]), "crates_returned": -1})).status_code == 422


@pytest.mark.asyncio
async def test_company_isolation_on_crate_tables(world):
    w = world
    async with client(w["disp"]) as c:
        if not (await c.get(f"{D}/shipments/{w['ships'][2]}/crates")).json():
            await c.post(f"{D}/shipments/{w['ships'][2]}/crates", json={"count": 1})
    async with client(w["coast"]) as c:                  # company B, same sales rights
        assert (await c.get(f"{D}/shipments/{w['ships'][2]}/crates")).json() == []
        assert (await c.post(f"{D}/shipments/{w['ships'][2]}/crates", json={"count": 2})).status_code == 404
        assert (await c.get(f"{D}/trips/{w['t2']}/load")).status_code == 404
        assert (await c.post(f"{D}/trips/{w['t2']}/load-scan", json={"code": f"{w['ship_no'][2]}-01"})).status_code == 404
        assert (await c.get(f"{D}/customers/{w['shops'][0]}/crates")).json()["balance"] == 0
        assert (await c.get(f"/api/v1/document-templates/render/CRATE_LABEL/{w['ships'][2]}")).status_code == 404
    for t in ("shipment_crates", "crate_movements"):
        forced = await _sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = :t", t=t)
        assert forced[0][0], f"{t} has forced row level security"
        assert (await _sql(f"SELECT count(*) FROM {t} WHERE company_id IS NULL"))[0][0] == 0
