"""M60.G6 Brand Vault connector (INT-131..137, INT-163, G-09) on a disposable DB (ECO_DB=1), app as a NON-superuser role (RLS on),
against the REAL Vault server code (POVU-Brand-Vault/server) running in-process (ASGI), no network. Synthetic POVU SKUs only.

Vault location: env POVU_VAULT_SERVER_DIR, default C:/Users/sekip/Desktop/POVU-Brand-Vault/server (sibling checkout; the Vault is
its own repository). The test fails loudly if it is missing.

Covers: credentials via Provider keys; SKU push (ERP is master); signed webhook intake (bad/old signature 401, duplicate no-op) and
the feed-poll fallback; sha256 verification (tampered Vault blob -> checksum_failed + critical difference, never active); ERP approval
step (only marketing.approve; pending is never served by the Shop/product API); supersede + full history + re-published old revision
decided again; local tamper detected; requests ERP -> Vault -> delivered -> accepted/rejected, Vault down -> retried; reconciliation
differences routed to the manager (no auto-fix, no duplicates, decisions kept); CONNECT/Shop card comparison; automatic requests
(new SKU without packshot, SKU discontinued) idempotent; RBAC."""
import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m60bv_app", "m60bvapp"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import
    VAULT_DIR = os.environ.get("POVU_VAULT_SERVER_DIR", "C:/Users/sekip/Desktop/POVU-Brand-Vault/server")
    assert Path(VAULT_DIR, "povu_vault", "app.py").is_file(), f"Brand Vault server code not found at {VAULT_DIR}"
    sys.path.insert(0, VAULT_DIR)

B = "/api/v1/brand-vault"
PNG = b"\x89PNG\r\n\x1a\n" + b"POVU-ALC-1L-front" * 40
ADMIN_KEY, WEBHOOK_SECRET = "m60-vault-admin-key-0123456789", "m60-webhook-secret-0123456789"


def _migrate():
    """The shared template DB predates this milestone's migration: apply everything newer (this also exercises the migration)."""
    import subprocess
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=Path(__file__).resolve().parents[1],
                       env={**os.environ, "DATABASE_URL": SUPER_URL}, capture_output=True, text=True)
    assert r.returncode == 0, (r.stderr or r.stdout)[-1500:]


async def _setup():
    await asyncio.to_thread(_migrate)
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
    from app.models.master import Product, ProductCategory
    from app.models.role import Permission, Role
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    w = {"s": s}
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()

        async def perm(code):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            return p or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".", 1)[1])
        view, edit, appr = [await perm(c) for c in ("marketing.view", "marketing.edit", "marketing.approve")]
        roles = {"viewer": Role(name=f"m60-viewer-{s}", description="synthetic", permissions=[view]),
                 "editor": Role(name=f"m60-editor-{s}", description="synthetic", permissions=[view, edit]),
                 "manager": Role(name=f"m60-manager-{s}", description="synthetic", permissions=[view, edit, appr]),
                 "none": Role(name=f"m60-none-{s}", description="synthetic", permissions=[])}
        users = {}
        for key, role, sup in (("root", "none", True), ("viewer", "viewer", False), ("editor", "editor", False),
                               ("manager", "manager", False), ("none", "none", False)):
            u = User(email=f"m60-{key}-{s}@example.com", username=f"m60{key}{s}", full_name=f"POVU {key.title()} {s}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, is_superuser=sup, roles=[roles[role]])
            db.add(u)
            users[key] = u
        await db.flush()
        for u in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=A.id, is_default=True))
        for sku, name in ((f"POVU-ALC-1L-{s}", "POVU Alcohol Gel 1L"), (f"POVU-AFM-30ML-{s}", "POVU Antifoam 30ML"),
                          (f"POVU-BBW-48-{s}", "POVU Bubble Wash 48"), (f"POVU-CRD-10G-{s}", "POVU Cord 10G"),
                          (f"POVU-DSC-5L-{s}", "POVU Disc 5L")):
            db.add(Product(sku=sku, name=name, category=ProductCategory.HOUSEHOLD, selling_price=100, is_active=True))
        await db.commit()
        w.update(A=A.id, **{k: u.id for k, u in users.items()})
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
    from app.db.session import engine
    await engine.dispose()


def client(user_id=None):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    kw = {"cookies": {settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)}} if user_id else {}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m60bv.test",
                             headers={"Origin": "http://localhost:3000"}, **kw)


async def _sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


# ── the real Vault, in-process ─────────────────────────────────────────────────────────────────────────
class Vault:
    def __init__(self):
        from povu_vault.app import create_app
        from povu_vault.config import Settings
        self.tmp = tempfile.mkdtemp(prefix="m60-vault-")
        self.sent: list[tuple[bytes, dict]] = []
        self.down = False
        s = Settings(database_url=f"sqlite:///{self.tmp}/v.db", storage_path=f"{self.tmp}/blobs", bootstrap_admin_key=ADMIN_KEY,
                     webhook_worker=False)
        self.app = create_app(s)
        self.engine = self.app.state.engine
        self.blobs = Path(self.tmp) / "blobs"

    def http(self, key=None):
        outer = self

        class T(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                if outer.down:
                    raise httpx.ConnectError("vault down")
                return await httpx.ASGITransport(app=outer.app).handle_async_request(request)
        return httpx.AsyncClient(transport=T(), base_url="http://vault.test", headers={"Authorization": f"Bearer {key or ADMIN_KEY}"})

    async def key(self, role):
        async with self.http() as c:
            return (await c.post("/v1/admin/api-keys", json={"name": role, "role": role})).json()["api_key"]

    async def deliver(self, to_erp_client):
        """Run the Vault's webhook worker once; capture what it sends and POST it to the ERP like the network would."""
        from povu_vault import webhooks
        captured = []

        def handler(req: httpx.Request):
            captured.append(req)
            return httpx.Response(200)
        await asyncio.to_thread(webhooks.deliver_pending, self.engine, httpx.Client(transport=httpx.MockTransport(handler)))
        out = []
        for r in captured:
            out.append(await to_erp_client.post("/api/v1/public/brand-vault/webhook", content=r.content,
                                                headers={"X-Vault-Signature": r.headers["x-vault-signature"]}))
        return out


@pytest.fixture(scope="module")
def vault():
    if not RUN:
        pytest.skip("ECO_DB not set")
    v = Vault()
    yield v
    from app.core import provider_http
    provider_http.set_test_transport(None)
    v.engine.dispose()
    shutil.rmtree(v.tmp, ignore_errors=True)
    from app.services import brand_vault_service as S
    shutil.rmtree(S.blob_root(), ignore_errors=True)   # disk hygiene: only this feature's test copies live here


async def _connect(w, vault):
    """Enter the Vault settings like the owner would (Integrations > Provider keys) and plug the in-process Vault in as its network."""
    from app.core import provider_http
    keys = w.setdefault("vk", {})
    if not keys:
        for r in ("erp", "designer", "approver"):
            keys[r] = await vault.key(r)

    class _Net(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return await _via(vault, request)
    provider_http.set_test_transport(_Net())
    await _save_creds(w, {"base_url": "http://vault.test", "api_key": keys["erp"], "webhook_secret": WEBHOOK_SECRET})
    return keys


async def _save_creds(w, values):
    """What Integrations > Provider keys > Brand Vault does (the superuser UI needs 2FA, so the service is called directly)."""
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import provider_credentials as pc
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            await pc.save(db, "brand_vault", values, None)
            await db.commit()


async def _via(vault, req):
    if vault.down:
        raise httpx.ConnectError("vault down")
    return await httpx.ASGITransport(app=vault.app).handle_async_request(req)


async def _vault_publish(vault, keys, sku, kind="packshot", slot="front", body=PNG, approve=True):
    async with vault.http(keys["designer"]) as d, vault.http(keys["approver"]) as a:
        r = await d.post("/v1/assets/versions", params={"kind": kind, "slot": slot, "sku": sku}, content=body,
                         headers={"Content-Type": "image/png"})
        assert r.status_code == 201, r.text
        v = r.json()
        if approve:
            assert (await a.post(f"/v1/assets/versions/{v['id']}/status", json={"status": "approved"})).status_code == 200
        return v


async def _push(w, vault):
    async with client(w["editor"]) as c:
        r = await c.post(f"{B}/sync")
        assert r.status_code == 200, r.text
        return r.json()


async def _vers(w, **q):
    async with client(w["viewer"]) as c:
        return (await c.get(f"{B}/versions", params=q)).json()


@DB
async def test_credentials_status_and_rbac(world, vault):
    w = world
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import provider_credentials as pc

    async def _bv():
        with company_context(w["A"]):
            async with AsyncSessionLocal() as db:
                return next(p for p in await pc.status(db) if p["provider"] == "brand_vault")
    assert not (await _bv())["configured"]
    async with client(w["editor"]) as c:   # not configured yet: a clear message, not a crash
        r = await c.post(f"{B}/sync")
        assert r.status_code == 200 and r.json() == {"configured": False}
    await _connect(w, vault)
    bv = await _bv()
    assert bv["configured"] and all(f["value"] is None for f in bv["fields"] if f["secret"])   # secrets never come back
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ei:
        await _save_creds(w, {"base_url": "ftp://x"})
    assert ei.value.status_code == 422
    for who, path, code in (("none", "/status", 403), ("viewer", "/status", 200)):
        async with client(w[who]) as c:
            assert (await c.get(B + path)).status_code == code
    async with client(w["viewer"]) as c:
        assert (await c.post(f"{B}/sync")).status_code == 403
        assert (await c.post(f"{B}/requests", json={"type": "image_needed", "sku": "X"})).status_code == 403
        assert (await c.post(f"{B}/reconcile")).status_code == 403
    async with client() as c:
        assert (await c.get(f"{B}/status")).status_code in (401, 403)


@DB
async def test_sku_push_and_webhook_intake_and_checksum(world, vault):
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-ALC-1L-{s}"
    out = await _push(w, vault)
    assert out["sku_push"]["skus"] >= 5
    async with vault.http(keys["erp"]) as v:
        got = (await v.get(f"/v1/skus/{sku}")).json()
        assert got["name"] == "POVU Alcohol Gel 1L" and got["status"] == "active"
    ver = await _vault_publish(vault, keys, sku)
    async with client() as pub:
        # bad / missing signature, stale timestamp, tampered body
        assert (await pub.post("/api/v1/public/brand-vault/webhook", content=b"{}")).status_code == 401
        assert (await pub.post("/api/v1/public/brand-vault/webhook", content=b"{}", headers={"X-Vault-Signature": "t=1,v1=00"})).status_code == 401
        res = await vault.deliver(pub)
        assert res and all(r.status_code == 200 for r in res), [r.text for r in res]
    vs = [v for v in await _vers(w, sku=sku)]
    assert len(vs) == 1
    v = vs[0]
    assert v["erp_status"] == "pending_approval" and v["content_verified"] and v["sha256"] == hashlib.sha256(PNG).hexdigest()
    assert v["vault_version_id"] == ver["id"] and v["kind"] == "packshot"
    # pending is NOT served: product card API and the public media route both refuse it
    async with client(w["viewer"]) as c:
        assert (await c.get(f"{B}/products/{sku}/media")).json() == []
    async with client() as pub:
        assert (await pub.get(f"/api/v1/public/brand-vault/media/{v['id']}")).status_code == 404
    # the manager got a notice
    assert (await _sql("SELECT count(*) FROM nc_notifications WHERE reference_type = 'brand_vault' AND CAST(user_id AS text) = :u", u=str(w["manager"])))[0][0] >= 1
    # duplicate delivery (same events again through the feed poll) changes nothing
    again = await _push(w, vault)
    assert len(await _vers(w, sku=sku)) == 1 and again["feed"]["events"] >= 0
    # only marketing.approve may decide
    for who in ("viewer", "editor"):
        async with client(w[who]) as c:
            assert (await c.post(f"{B}/versions/{v['id']}/approve", json={})).status_code == 403
    async with client(w["manager"]) as c:
        r = await c.post(f"{B}/versions/{v['id']}/approve", json={"note": "ok"})
        assert r.status_code == 200 and r.json()["erp_status"] == "active" and r.json()["erp_decided_by"].startswith("POVU Manager")
        assert (await c.post(f"{B}/versions/{v['id']}/approve", json={})).status_code == 409   # not twice
        media = (await c.get(f"{B}/products/{sku}/media")).json()
        assert [m["id"] for m in media] == [v["id"]]
        body = await c.get(f"{B}/versions/{v['id']}/content")
        assert body.content == PNG and body.headers["x-content-sha256"] == v["sha256"]
    async with client() as pub:
        r = await pub.get(media[0]["url"])
        assert r.status_code == 200 and r.content == PNG


@DB
async def test_tampered_vault_blob_is_checksum_failed_and_reported(world, vault):
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-AFM-30ML-{s}"
    await _push(w, vault)
    ver = await _vault_publish(vault, keys, sku, body=PNG + b"original")
    blob = next(p for p in vault.blobs.rglob(ver["sha256"]))
    blob.write_bytes(PNG + b"CORRUPTED!")                     # storage damaged after the Vault hashed it
    await _push(w, vault)                                      # feed poll fetches and verifies
    v = (await _vers(w, sku=sku))[0]
    assert v["erp_status"] == "checksum_failed" and not v["content_verified"]
    async with client(w["manager"]) as c:
        assert (await c.post(f"{B}/versions/{v['id']}/approve", json={})).status_code == 409
        assert (await c.get(f"{B}/products/{sku}/media")).json() == []
        diffs = (await c.get(f"{B}/differences")).json()
    crit = [d for d in diffs if d["kind"] == "checksum_failed" and d["sku"] == sku]
    assert crit and crit[0]["severity"] == "critical"
    # the manager may reject it, with a reason
    async with client(w["manager"]) as c:
        assert (await c.post(f"{B}/versions/{v['id']}/reject", json={"note": ""})).status_code == 422
        assert (await c.post(f"{B}/versions/{v['id']}/reject", json={"note": "damaged file"})).json()["erp_status"] == "rejected"


@DB
async def test_revisions_supersede_history_reactivation_and_local_tamper(world, vault):
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-BBW-48-{s}"
    await _push(w, vault)
    p1 = PNG + b"rev1"
    p2 = PNG + b"rev2"
    v1 = await _vault_publish(vault, keys, sku, body=p1)
    await _push(w, vault)
    row1 = (await _vers(w, sku=sku))[0]
    async with client(w["manager"]) as c:
        ra = await c.post(f"{B}/versions/{row1['id']}/approve", json={})
        assert ra.status_code == 200, (ra.text, row1)
    v2 = await _vault_publish(vault, keys, sku, body=p2)       # Vault retires rev 1 ("superseded") and publishes rev 2
    await _push(w, vault)
    by_rev = {v["revision"]: v for v in await _vers(w, sku=sku)}
    assert by_rev[1]["erp_status"] == "active" and by_rev[2]["erp_status"] == "pending_approval"   # old stays in use until decided
    assert by_rev[1]["vault_status"] == "retired"
    async with client(w["manager"]) as c:
        await c.post(f"{B}/versions/{by_rev[2]['id']}/approve", json={})
        hist = (await c.get(f"{B}/versions/{by_rev[2]['id']}/history")).json()
        assert [h["revision"] for h in hist] == [2, 1] and {h["erp_status"] for h in hist} == {"active", "superseded"}
        assert [m["revision"] for m in (await c.get(f"{B}/products/{sku}/media")).json()] == [2]
    # Vault re-activates revision 1 -> ERP decides again (nothing automatic)
    async with vault.http(keys["approver"]) as a:
        assert (await a.post(f"/v1/assets/versions/{v1['id']}/status", json={"status": "approved"})).status_code == 200
    await _push(w, vault)
    by_rev = {v["revision"]: v for v in await _vers(w, sku=sku)}
    assert by_rev[1]["erp_status"] == "pending_approval" and by_rev[2]["erp_status"] == "active"
    async with client(w["manager"]) as c:
        assert (await c.post(f"{B}/versions/{by_rev[1]['id']}/approve", json={})).status_code == 200
    by_rev = {v["revision"]: v for v in await _vers(w, sku=sku)}
    assert by_rev[1]["erp_status"] == "active" and by_rev[2]["erp_status"] == "superseded"
    # nothing was deleted
    assert (await _sql("SELECT count(*) FROM vault_asset_versions WHERE sku = :s", s=sku))[0][0] == 2
    # the stored copy is altered on disk: content is refused and reconciliation raises a critical difference
    from app.services import brand_vault_service as S
    S.blob_path(by_rev[1]["sha256"]).write_bytes(b"tampered")
    async with client(w["viewer"]) as c:
        assert (await c.get(f"{B}/versions/{by_rev[1]['id']}/content")).status_code == 409
    async with client(w["editor"]) as c:
        assert (await c.post(f"{B}/reconcile")).status_code == 200
    async with client(w["manager"]) as c:
        d = [x for x in (await c.get(f"{B}/differences")).json() if x["kind"] == "local_file_changed" and x["sku"] == sku]
    assert d and d[0]["severity"] == "critical"


@DB
async def test_requests_flow_vault_down_and_roles(world, vault):
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-CRD-10G-{s}"
    await _push(w, vault)
    async with client(w["editor"]) as c:
        assert (await c.post(f"{B}/requests", json={"type": "bogus", "sku": sku})).status_code == 422
        r = await c.post(f"{B}/requests", json={"type": "label_design_needed", "sku": sku, "due_date": "2027-02-15", "notes": "new label"})
        assert r.status_code == 201
        req = r.json()
        assert req["status"] == "open" and req["vault_request_id"] and not req["push_pending"] and req["due_date"] == "2027-02-15"
        assert (await c.get(f"{B}/request-types")).json().count("reprint") == 1
        # Vault unreachable: the request is kept and retried
        vault.down = True
        r2 = await c.post(f"{B}/requests", json={"type": "reprint", "sku": sku})
        vault.down = False
        assert r2.status_code == 201 and r2.json()["push_pending"] and r2.json()["vault_request_id"] is None
        assert (await c.post(f"{B}/requests/{r2.json()['id']}/accept")).status_code == 409   # not delivered
        out = (await c.post(f"{B}/sync")).json()
        assert out["requests_pushed"] >= 1
    # the Vault side works the request and delivers a version
    ver = await _vault_publish(vault, keys, sku, kind="label_design", slot="label-front", body=PNG + b"label")
    async with vault.http(keys["designer"]) as d:
        assert (await d.patch(f"/v1/requests/{req['vault_request_id']}", json={"status": "in_progress"})).status_code == 200
        assert (await d.patch(f"/v1/requests/{req['vault_request_id']}", json={"status": "delivered", "delivered_version_id": ver["id"]})).status_code == 200
    await _push(w, vault)
    async with client(w["editor"]) as c:
        got = next(r for r in (await c.get(f"{B}/requests", params={"sku": sku})).json() if r["id"] == req["id"])
        assert got["status"] == "delivered" and got["delivered_version"]["kind"] == "label_design"   # linked asset version
        assert (await c.post(f"{B}/requests/{req['id']}/reject", json={"reason": ""})).status_code == 422
        acc = await c.post(f"{B}/requests/{req['id']}/accept")
        assert acc.status_code == 200 and acc.json()["status"] == "accepted"
        assert (await c.post(f"{B}/requests/{req['id']}/accept")).status_code == 409
    async with vault.http(keys["erp"]) as v:
        assert (await v.get(f"/v1/requests/{req['vault_request_id']}")).json()["status"] == "accepted"
    # a stale echo from the Vault never undoes an ERP decision
    await _push(w, vault)
    async with client(w["editor"]) as c:
        assert next(r for r in (await c.get(f"{B}/requests", params={"sku": sku})).json() if r["id"] == req["id"])["status"] == "accepted"


@DB
async def test_reconciliation_routes_to_manager_never_auto_fixes_and_cards(world, vault):
    w, s = world, world["s"]
    await _connect(w, vault)
    sku = f"POVU-DSC-5L-{s}"
    await _push(w, vault)
    await _sql("UPDATE products SET name = 'POVU Disc 5L renamed' WHERE sku = :s", s=sku)   # ERP changed after the push
    async with client(w["editor"]) as c:
        r = await c.post(f"{B}/reconcile")
        assert r.status_code == 200 and r.json()["vault_checked"] and r.json()["new"] >= 1
        again = (await c.post(f"{B}/reconcile")).json()
        assert again["new"] == 0                                            # no duplicates
    async with client(w["manager"]) as c:
        diffs = [d for d in (await c.get(f"{B}/differences")).json() if d["sku"] == sku and d["kind"] == "name_mismatch"]
        assert len(diffs) == 1 and diffs[0]["details"] == {"erp": "POVU Disc 5L renamed", "vault": "POVU Disc 5L"}
        assert (await c.post(f"{B}/differences/{diffs[0]['id']}/decide", json={"decision": "nope"})).status_code == 422
        d = (await c.post(f"{B}/differences/{diffs[0]['id']}/decide", json={"decision": "accept_erp", "note": "ERP is master"})).json()
        assert d["status"] == "resolved" and d["decided_by"].startswith("POVU Manager")
        assert (await c.post(f"{B}/differences/{diffs[0]['id']}/decide", json={"decision": "dismiss"})).status_code == 409
    for who in ("viewer", "editor"):
        async with client(w[who]) as c:
            assert (await c.post(f"{B}/differences/{diffs[0]['id']}/decide", json={"decision": "dismiss"})).status_code == 403
    # nothing was changed automatically
    assert (await _sql("SELECT name FROM products WHERE sku = :s", s=sku))[0][0] == "POVU Disc 5L renamed"
    async with client(w["editor"]) as c:
        assert (await c.post(f"{B}/reconcile")).json()["new"] == 0           # the decided difference is not raised again
    assert (await _sql("SELECT count(*) FROM nc_notifications WHERE reference_type = 'brand_vault' AND CAST(user_id AS text) = :u AND title LIKE 'Brand Vault reconciliation%'",
                       u=str(w["manager"])))[0][0] >= 1
    # CONNECT / Shop card against ERP + active Vault media
    async with client(w["editor"]) as c:
        card = {"sku": sku, "name": "POVU Disc 5L renamed", "price": "100.00", "image_sha256": None}
        assert (await c.post(f"{B}/reconcile/cards", json={"source": "connect", "cards": [card]})).json()["new"] == 0
        bad = {**card, "name": "POVU Disc 5 L", "price": "120.00", "image_sha256": "ab" * 32}
        out = (await c.post(f"{B}/reconcile/cards", json={"source": "shop", "cards": [bad, {"sku": "POVU-NOPE-1L", "name": "x", "price": "1"}]})).json()
        assert out["new"] == 4          # name, price, image not approved, unknown SKU
        assert (await c.post(f"{B}/reconcile/cards", json={"source": "shop", "cards": [bad]})).json()["new"] == 0
        assert (await c.post(f"{B}/reconcile/cards", json={"source": "pos", "cards": []})).status_code == 422
    async with client(w["manager"]) as c:
        kinds = {(d["kind"], d["source"]) for d in (await c.get(f"{B}/differences")).json() if d["sku"] == sku}
    assert {("card_price_mismatch", "shop"), ("card_name_mismatch", "shop"), ("card_image_not_approved", "shop")} <= kinds


@DB
async def test_automatic_requests_are_idempotent_and_discontinue_retires_assets(world, vault):
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    # a new SKU without a packshot gets exactly one "image needed"
    sku_new = f"POVU-NEW-2L-{s}"
    await _sql("INSERT INTO products (id, sku, name, category, uom, units_per_carton, reorder_point, is_active, selling_price, created_at, updated_at) "
               "VALUES (gen_random_uuid(), :s, 'POVU New 2L', 'HOUSEHOLD', 'PCS', 1, 0, true, 50, now(), now())", s=sku_new)
    for _ in range(3):
        out = await _push(w, vault)
    assert out["triggers"]["packaging"] == 0 and out["triggers"]["claims"] == 0   # scans run cleanly with no PackLab/FormuLab rows
    async with client(w["viewer"]) as c:
        reqs = [r for r in (await c.get(f"{B}/requests", params={"sku": sku_new})).json() if r["type"] == "image_needed"]
    assert len(reqs) == 1 and reqs[0]["source"] == "trigger" and reqs[0]["vault_request_id"] and reqs[0]["due_date"]
    async with vault.http(keys["erp"]) as v:
        assert (await v.get(f"/v1/requests/{reqs[0]['vault_request_id']}")).json()["type"] == "image_needed"
    # PackLab release approved / claims changed: the thin hooks create one request per release / change
    async with AsyncSessionLocal() as db:
        a = await S.on_packaging_release_approved(db, sku_new, "PKG-BTL-2L", "rev-3")
        b = await S.on_packaging_release_approved(db, sku_new, "PKG-BTL-2L", "rev-3")
        c_ = await S.on_claims_changed(db, sku_new, hashlib.sha256(b"claims-v2").hexdigest())
        d = await S.on_claims_changed(db, sku_new, hashlib.sha256(b"claims-v2").hexdigest())
        await db.commit()
    assert a and b is None and c_ and d is None
    # a SKU with an ACTIVE packshot is discontinued: asset retired in ERP (history kept) + retire_assets request
    sku = f"POVU-ALC-1L-{s}"
    async with client(w["manager"]) as c:
        act = [m for m in (await c.get(f"{B}/products/{sku}/media")).json()]
    assert act, "earlier test left an active packshot"
    await _sql("UPDATE products SET is_active = false WHERE sku = :s", s=sku)
    out = await _push(w, vault)
    assert out["triggers"]["discontinued"] >= 1
    async with client(w["manager"]) as c:
        assert (await c.get(f"{B}/products/{sku}/media")).json() == []
    assert (await _sql("SELECT erp_status FROM vault_asset_versions WHERE sku = :s", s=sku))[0][0] == "retired"
    async with client(w["viewer"]) as c:
        assert [r for r in (await c.get(f"{B}/requests", params={"sku": sku})).json() if r["type"] == "retire_assets"]
    out2 = await _push(w, vault)
    assert out2["triggers"]["discontinued"] == 0                       # idempotent
    async with vault.http(keys["erp"]) as v:
        assert (await v.get(f"/v1/skus/{sku}")).json()["status"] == "discontinued"


# ── INT-163: the cards the ERP publishes (CONNECT dealer catalogue, web-shop listings) are compared on a schedule / on demand ─────────
@DB
async def test_published_cards_reconcile_per_channel_rrp_only_idempotent_and_per_company(world, vault, monkeypatch):
    w, s = world, world["s"]
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    sku = f"POVU-PUB-1L-{s}"
    await _sql("INSERT INTO products (id, sku, name, category, uom, units_per_carton, reorder_point, is_active, selling_price, created_at, updated_at) "
               "VALUES (gen_random_uuid(), :s, 'POVU Publish 1L', 'HOUSEHOLD', 'PCS', 1, 0, true, 100, now(), now())", s=sku)
    await _sql("INSERT INTO dealer_price_guides (id, product_id, rrp, price_floor, created_at, updated_at) "
               "SELECT gen_random_uuid(), id, 150, 120, now(), now() FROM products WHERE sku = :s", s=sku)
    for plat in ("SHOPIFY", "WOOCOMMERCE", "JUMIA"):
        await _sql("INSERT INTO ecommerce_product_mappings (id, source_platform, external_product_id, external_sku, product_id, sync_status, created_at, updated_at) "
                   f"SELECT gen_random_uuid(), '{plat}', CAST(:s AS varchar), CAST(:s AS varchar), id, 'SYNCED', now(), now() FROM products WHERE sku = :s", s=sku)
    monkeypatch.setattr(settings, "JUMIA_PUSH_PRICE", True)

    async def run(**kw):
        with company_context(w["A"]):
            async with AsyncSessionLocal() as db:
                out = await S.reconcile_published(db, **kw)
                await db.commit()
                return out

    # what the ERP publishes equals ERP: no finding on any channel. The CONNECT card carries the RRP (150), not the selling price (100)
    first = await run()
    assert all(first[c].get("error") is None for c in S.PUBLISHED_SOURCES)
    assert (await _sql("SELECT count(*) FROM vault_mismatches WHERE sku = :s", s=sku))[0][0] == 0
    # changed name / RRP / image in CONNECT's card, a changed Jumia price, a Shopify listing of a product that is no longer active
    changed = {"sku": sku, "name": "POVU Publish 1 L", "price": "999.00", "image_sha256": "ab" * 32}
    jum = {"sku": sku, "name": None, "price": "1.00"}

    async def connect_b(db):
        return [changed], frozenset({"name", "price", "image"}), "rrp"

    async def jumia_b(db):
        return [jum], frozenset({"price"}), "selling"
    out = await run(builders={"connect": connect_b, "jumia": jumia_b})
    assert out["connect"]["new"] == 3 and out["jumia"]["new"] == 1          # name, RRP, image-not-approved / price
    assert out["shopify"]["new"] == 0 and out["woocommerce"]["new"] == 0
    again = await run(builders={"connect": connect_b, "jumia": jumia_b})
    assert again["connect"]["new"] == 0 and again["jumia"]["new"] == 0       # idempotent
    kinds = {(r[0], r[1]) for r in await _sql("SELECT kind, source FROM vault_mismatches WHERE sku = :s", s=sku)}
    assert {("card_name_mismatch", "connect"), ("card_price_mismatch", "connect"), ("card_image_not_approved", "connect"),
            ("card_price_mismatch", "jumia")} <= kinds
    price = (await _sql("SELECT details FROM vault_mismatches WHERE sku = :s AND source = 'connect' AND kind = 'card_price_mismatch'", s=sku))[0][0]
    assert price == {"erp": "150.00", "card": "999.00"}                      # compared with the RRP, never the selling / dealer price
    # a product without an RRP is not price-compared at all
    await _sql("DELETE FROM dealer_price_guides WHERE product_id IN (SELECT id FROM products WHERE sku = :s)", s=sku)
    await run(builders={"connect": connect_b})
    n_price = (await _sql("SELECT count(*) FROM vault_mismatches WHERE sku = :s AND source = 'connect' AND kind = 'card_price_mismatch'", s=sku))[0][0]
    assert n_price == 1
    # inactive product still listed on the channels
    await _sql("UPDATE products SET is_active = false WHERE sku = :s", s=sku)
    gone = await run(sources=("shopify", "woocommerce", "jumia"))
    assert gone["shopify"]["new"] == 1 and gone["woocommerce"]["new"] == 1 and gone["jumia"]["new"] == 1
    assert {r[0] for r in await _sql("SELECT kind FROM vault_mismatches WHERE sku = :s AND source = 'shopify'", s=sku)} == {"card_inactive_product"}
    # another company sees none of it and writes nothing into this one
    cb = uuid.uuid4()
    await _sql("INSERT INTO companies (id, name, short_code, country, base_currency, is_active, is_default, created_at, updated_at) "
               "VALUES (:i, 'POVU Demo Uganda Ltd', :c, 'Uganda', 'UGX', true, false, now(), now())", i=cb, c=f"UG{s[:4]}".upper())
    with company_context(cb):
        async with AsyncSessionLocal() as db:
            other = await S.reconcile_published(db)
            await db.commit()
    assert other["connect"]["cards"] == 0 and other["shopify"]["cards"] == 0
    assert (await _sql("SELECT count(*) FROM vault_mismatches WHERE company_id = :c", c=cb))[0][0] == 0
    # on demand: marketing.edit only
    async with client(w["viewer"]) as c:
        assert (await c.post(f"{B}/reconcile/published")).status_code == 403
    async with client(w["editor"]) as c:
        assert (await c.post(f"{B}/reconcile/published")).status_code == 200


async def _wait_for_a_blocked_lock(race, timeout=15.0):
    for _ in range(int(timeout / 0.1)):
        if race.done():
            raise AssertionError(f"the second intake did not wait for the first: {race.result()!r}")
        if (await _sql("SELECT count(*) FROM pg_locks WHERE NOT granted"))[0][0]:
            return
        await asyncio.sleep(0.1)
    raise AssertionError("the second intake never waited for the first")


@DB
async def test_r010_webhook_and_poller_taking_one_event_at_once_and_a_malformed_event_never_block_intake(world, vault, monkeypatch):
    """M60 INT-R010 (after the other DSC tests: it publishes one more DSC version). The webhook and the poller take the same event
    at the same time: one row, the loser answers duplicate instead of failing (and rolling back) its whole batch. A malformed
    feed event becomes a manager difference and the feed moves on."""
    from sqlalchemy import select

    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.m60_brand_vault import VaultMismatch
    from app.services import brand_vault_service as S
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-DSC-5L-{s}"
    await _push(w, vault)
    ver = await _vault_publish(vault, keys, sku, slot="r010", body=PNG + b"r010")
    ev = {"seq": 0, "event": "asset_version.published", "data": ver}
    with company_context(w["A"]):
        async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
            assert await S.ingest_event(a, ev) == "created"
            race = asyncio.create_task(S.ingest_event(b, dict(ev)))
            await _wait_for_a_blocked_lock(race)
            await a.commit()
            assert await race == "duplicate"
            await b.commit()
        assert (await _sql("SELECT count(*) FROM vault_asset_versions WHERE vault_version_id = :v", v=ver["id"]))[0][0] == 1
        async with AsyncSessionLocal() as db:
            cur = (await S.state(db)).feed_cursor
            bad = {"seq": cur, "event": "asset_version.published", "data": {"asset_id": 1}}

            async def feed(method, path, **kw):
                return httpx.Response(200, json={"events": [bad]})
            monkeypatch.setattr(S, "_call", feed)
            out = await S.poll_feed(db)
            assert out == {"events": 1, "cursor": cur}
            parked = (await db.execute(select(VaultMismatch).where(VaultMismatch.kind == "bad_event"))).scalars().all()
            assert parked and parked[-1].details["error"].startswith("KeyError")
            await db.rollback()


@DB
@pytest.mark.parametrize("case", ["approve_first", "retire_first"])
async def test_r010_a_vault_retire_and_an_erp_approval_of_one_version_are_serialised(world, vault, case):
    """M60 INT-R010 (re-score gap, after the other DSC tests: each case publishes one more DSC version). Intake and the ERP decision lock
    the version row. A Vault retire that arrives while the manager approves waits for the approval and then retires the version it
    finds active (the manager is told). An approval that arrives while a retire is being applied waits and then refuses (409): the
    ERP never ends with an active version the Vault retired."""
    from fastapi import HTTPException

    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-DSC-5L-{s}"
    await _push(w, vault)
    ver = await _vault_publish(vault, keys, sku, slot=f"r010-{case}", body=PNG + case.encode())
    retire = {"seq": 0, "event": "asset_version.retired", "data": {"id": ver["id"], "retired_reason": "withdrawn by POVU brand team"}}
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            assert await S.ingest_event(db, {"seq": 0, "event": "asset_version.published", "data": ver}) == "created"
            await db.commit()
        rid = (await _sql("SELECT id FROM vault_asset_versions WHERE vault_version_id = :v", v=ver["id"]))[0][0]
        async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
            if case == "approve_first":
                assert (await S.approve_version(a, rid, "POVU Manager")).erp_status == "active"
                race = asyncio.create_task(S.ingest_event(b, retire))
                await _wait_for_a_blocked_lock(race)
                await a.commit()
                assert await race == "retired"
                await b.commit()
            else:
                assert await S.ingest_event(b, retire) == "retired"
                race = asyncio.create_task(S.approve_version(a, rid, "POVU Manager"))
                await _wait_for_a_blocked_lock(race)
                await b.commit()
                with pytest.raises(HTTPException) as e:
                    await race
                assert e.value.status_code == 409
                await a.rollback()
    row = (await _sql("SELECT erp_status, vault_status FROM vault_asset_versions WHERE id = :i", i=rid))[0]
    assert tuple(row) == ("retired", "retired"), (case, row)


@DB
async def test_r012_r013_shop_cards_are_read_back_duplicates_and_missing_listings_are_raised(world, vault, monkeypatch):
    """M60 INT-R012/R013: WooCommerce (and Shopify) are compared with what the shop really lists, not with what the ERP sent:
    a mapped product the shop does not list is card_missing, a SKU listed twice is card_duplicate_sku, a SKU the ERP does not know is
    card_unknown_sku. Jumia, which the ERP cannot read back, says so (read_back not_available)."""
    from app.core import provider_http
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    from tests.provider_sim import woocommerce_app
    w, s = world, world["s"]
    await _connect(w, vault)
    a, b = f"POVU-RBK-A-{s}", f"POVU-RBK-B-{s}"
    for sku in (a, b):
        await _sql("INSERT INTO products (id, sku, name, category, uom, units_per_carton, reorder_point, is_active, selling_price, created_at, "
                   "updated_at) VALUES (gen_random_uuid(), :s, 'POVU Read-back', 'HOUSEHOLD', 'PCS', 1, 0, true, 100, now(), now())", s=sku)
        for plat in ("WOOCOMMERCE", "JUMIA"):
            await _sql("INSERT INTO ecommerce_product_mappings (id, source_platform, external_product_id, external_sku, product_id, sync_status, "
                       f"created_at, updated_at) SELECT gen_random_uuid(), '{plat}', CAST(:s AS varchar), CAST(:s AS varchar), id, 'SYNCED', now(), "
                       "now() FROM products WHERE sku = :s", s=sku)
    woo = woocommerce_app.create_woocommerce_app()

    class _Both(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            if request.url.host == "woo-sim.test":
                return await httpx.ASGITransport(app=woo).handle_async_request(request)
            return await _via(vault, request)
    provider_http.set_test_transport(_Both())
    for k, v in {"WOOCOMMERCE_SITE_URL": woocommerce_app.BASE, "WOOCOMMERCE_CONSUMER_KEY": woocommerce_app.SIM_KEY,
                 "WOOCOMMERCE_CONSUMER_SECRET": woocommerce_app.SIM_SECRET}.items():
        monkeypatch.setattr(settings, k, v)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=woo), base_url=woocommerce_app.BASE) as c:
        for pid, sku in ((1, a), (2, a), (3, f"POVU-NOT-IN-ERP-{s}")):            # A listed twice, B not listed, one foreign SKU
            await c.post("/_sim/products", json={"id": pid, "sku": sku})
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            out = await S.reconcile_published(db, sources=("woocommerce", "jumia"))
            await db.commit()
    assert out["woocommerce"]["read_back"] == "live" and out["woocommerce"]["cards"] == 3, out
    assert out["jumia"]["read_back"] == "not_available"
    kinds = {(r[0], r[1]) for r in await _sql("SELECT kind, sku FROM vault_mismatches WHERE source = 'woocommerce' AND "
                                              "(sku LIKE :p OR sku = :f)", p=f"POVU-RBK-%{s}", f=f"POVU-NOT-IN-ERP-{s}")}
    assert kinds == {("card_duplicate_sku", a), ("card_missing", b), ("card_unknown_sku", f"POVU-NOT-IN-ERP-{s}")}, kinds


# ── M60.S05 third integrator audit: INT-N011..N013 ──────────────────────────────────────────────────────────────────

async def _ingested(w, *versions):
    """Feed the publish events of `versions` in order (each a later Vault sequence), as the feed delivers them."""
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            for i, v in enumerate(versions, 1):
                ev = {"seq": 30_000_000 + i, "event": "asset_version.published", "data": v}
                assert await S.ingest_event(db, ev) == "created"
            await db.commit()
    return [(await _sql("SELECT id FROM vault_asset_versions WHERE vault_version_id = :v", v=v["id"]))[0][0] for v in versions]


@DB
async def test_n011_two_revisions_of_one_slot_approved_at_once_leave_one_active_and_never_the_older(world, vault):
    """INT-N011: each approval locked only its own version row, so two revisions of one slot approved at the same time both became
    active (neither saw the other's uncommitted activation), and an older revision approved after the newer one replaced it for good
    (the Vault's later 'superseded' retire of the older one is not applied to an active version). Approvals of one slot now take
    turns, an older revision is refused once a newer one is approved in the Vault, and one active version per slot is a DB rule."""
    from fastapi import HTTPException
    from sqlalchemy.exc import IntegrityError

    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-DSC-5L-{s}"
    await _push(w, vault)
    v1 = await _vault_publish(vault, keys, sku, slot="n011", body=PNG + b"n011-rev1")
    v2 = await _vault_publish(vault, keys, sku, slot="n011", body=PNG + b"n011-rev2")
    assert v1["asset_id"] == v2["asset_id"] and v2["revision"] > v1["revision"]
    r1, r2 = await _ingested(w, v1, v2)                     # the Vault's retire of revision 1 has not arrived yet
    with company_context(w["A"]):
        async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
            assert (await S.approve_version(a, r2, "POVU Manager")).erp_status == "active"
            race = asyncio.create_task(S.approve_version(b, r1, "POVU Manager 2"))
            await _wait_for_a_blocked_lock(race)
            await a.commit()
            with pytest.raises(HTTPException) as e:
                await race
            assert e.value.status_code == 409 and "newer revision" in e.value.detail
            await b.rollback()
    rows = await _sql("SELECT id, erp_status FROM vault_asset_versions WHERE slot = 'n011' AND sku = :s", s=sku)
    assert {r[0] for r in rows if r[1] == "active"} == {r2}, rows
    with pytest.raises(IntegrityError):                     # the database keeps one active version per slot as well
        await _sql("UPDATE vault_asset_versions SET erp_status = 'active' WHERE id = :i", i=r1)


@DB
async def test_n012_a_retire_before_its_publish_and_a_stale_request_echo_change_nothing(world, vault):
    """INT-N012: a retire of a version the ERP had not seen yet was dropped (unknown_version), so the late publish of that version then
    created a version waiting for approval although the Vault had already retired it. A request update carried no order: an older
    echo re-opened a request the Vault had rejected. An echo of the ERP's own accept/reject (sent before a crash lost the local
    commit) is now adopted."""
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.m60_brand_vault import VaultRequest
    from app.services import brand_vault_service as S
    w, s = world, world["s"]
    keys = await _connect(w, vault)
    sku = f"POVU-DSC-5L-{s}"
    await _push(w, vault)
    v = await _vault_publish(vault, keys, sku, slot="n012", body=PNG + b"n012")
    base = 10_000_000
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            retired = {**v, "status": "retired", "retired_reason": "withdrawn by POVU brand team"}
            assert await S.ingest_event(db, {"seq": base + 2, "event": "asset_version.retired", "data": retired}) == "retired"
            assert await S.ingest_event(db, {"seq": base + 1, "event": "asset_version.published", "data": v}) == "duplicate"
            await db.commit()
        row = (await _sql("SELECT erp_status, vault_status FROM vault_asset_versions WHERE vault_version_id = :v", v=v["id"]))
        assert [tuple(r) for r in row] == [("retired", "retired")]
        async with AsyncSessionLocal() as db:
            r = await S.create_request(db, type="image_needed", sku=sku, due_date=None, requester="POVU Marketing")
            await db.commit()
            rid = r.id
            echo = {"erp_ref": str(rid), "id": r.vault_request_id or 1}
            assert await S.ingest_event(db, {"seq": base + 50, "event": "request.updated", "data": {**echo, "status": "rejected"}}) \
                == "request_updated"
            assert await S.ingest_event(db, {"seq": base + 40, "event": "request.updated", "data": {**echo, "status": "in_progress"}}) \
                == "duplicate"
            assert (await db.get(VaultRequest, rid)).status == "rejected"
            assert await S.ingest_event(db, {"seq": base + 60, "event": "request.updated",
                                             "data": {**echo, "status": "delivered", "delivered_version_id": v["id"]}}) == "request_updated"
            assert (await db.get(VaultRequest, rid)).status == "delivered"
            # the ERP accepted it in the Vault, then crashed before its own commit: the echo carries the decision
            assert await S.ingest_event(db, {"seq": base + 70, "event": "request.updated", "data": {**echo, "status": "accepted"}}) \
                == "request_updated"
            assert (await db.get(VaultRequest, rid)).status == "accepted"
            await db.commit()


@DB
async def test_n013_feed_polls_take_turns_malformed_events_stop_the_feed_openly_and_a_resolved_difference_can_recur(world, vault, monkeypatch):
    """INT-N013: two polls moved the stored cursor without a lock; an event without a sequence crashed the whole cycle (outside the
    try); a difference once resolved was never raised again; two first runs of a company raced on its state row."""
    from sqlalchemy import select

    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.models.m60_brand_vault import VaultMismatch
    from app.services import brand_vault_service as S
    w, s = world, world["s"]
    await _connect(w, vault)
    base = ((await _sql("SELECT feed_cursor FROM vault_sync_state WHERE company_id = :c", c=w["A"])) or [(0,)])[0][0]
    feed = {"body": None, "upto": base + 3}

    async def fake(method, path, params=None, **kw):
        b = feed["body"]
        if b is None:                                       # events after the cursor asked for, up to "upto"
            b = {"events": [{"seq": k, "event": "povu.noop", "data": {}} for k in range(params["cursor"] + 1, feed["upto"] + 1)]}
        return httpx.Response(200, content=b) if isinstance(b, bytes) else httpx.Response(200, json=b)
    monkeypatch.setattr(S, "_call", fake)
    with company_context(w["A"]):
        async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
            assert (await S.poll_feed(a))["cursor"] == base + 3
            feed["upto"] = base + 1                         # a second poll that starts from the old cursor must not move it back
            race = asyncio.create_task(S.poll_feed(b))
            await _wait_for_a_blocked_lock(race)
            await a.commit()
            await race
            await b.commit()
        async with AsyncSessionLocal() as db:
            cur = (await S.state(db)).feed_cursor
            assert cur == base + 3
            for bad in ({"events": [{"event": "asset_version.published", "data": {}}]}, {"events": ["x"]}, {"rows": []}, b"not json"):
                feed["body"] = bad
                out = await S.poll_feed(db)
                assert "error" in out and (await S.state(db)).feed_cursor == cur, (bad, out)
            assert (await db.execute(select(VaultMismatch).where(VaultMismatch.kind == "bad_event",
                                                                 VaultMismatch.status == "open"))).scalars().first()
            await db.commit()
            # a difference sent back to be fixed at its source that is still there is raised again; one accepted as it is stays quiet
            d = {"n013": s}
            m = await S._mismatch(db, "card_price_mismatch", f"POVU-N013-{s}", "critical", d)
            await S.decide_mismatch(db, m.id, "fix_in_source", "fixed at the source", "POVU Manager")
            again = await S._mismatch(db, "card_price_mismatch", f"POVU-N013-{s}", "critical", d)
            assert again is not None and again.id != m.id
            await S.decide_mismatch(db, again.id, "dismiss", "known and accepted", "POVU Manager")
            assert await S._mismatch(db, "card_price_mismatch", f"POVU-N013-{s}", "critical", d) is None
            await db.commit()
    cn = uuid.uuid4()
    await _sql("INSERT INTO companies (id, name, short_code, country, base_currency, is_active, is_default, created_at, updated_at) "
               "VALUES (:i, 'POVU Demo Rwanda Ltd', :c, 'Rwanda', 'RWF', true, false, now(), now())", i=cn, c=f"RW{s[:4]}".upper())
    with company_context(cn):
        async with AsyncSessionLocal() as a, AsyncSessionLocal() as b:
            first = await S.state(a)
            race = asyncio.create_task(S.state(b))
            await _wait_for_a_blocked_lock(race)
            await a.commit()
            assert (await race).id == first.id
            await b.commit()


@DB
async def test_n014_the_shop_listing_an_unmapped_product_and_a_stock_level_other_than_the_erps_are_raised(world, vault, monkeypatch):
    """INT-N014: the WooCommerce read-back compared only which SKUs are listed. An active ERP product the shop lists although it is not
    mapped to this channel passed unseen, and the stock the shop shows was never compared with what the ERP offers for sale."""
    from app.core import provider_http
    from app.core.config import settings
    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal
    from app.services import brand_vault_service as S
    from tests.provider_sim import woocommerce_app
    w, s = world, world["s"]
    await _connect(w, vault)
    mapped, extra = f"POVU-N14-M-{s}", f"POVU-N14-X-{s}"
    for sku in (mapped, extra):
        await _sql("INSERT INTO products (id, sku, name, category, uom, units_per_carton, reorder_point, is_active, selling_price, created_at, "
                   "updated_at) VALUES (gen_random_uuid(), :s, 'POVU Read-back', 'HOUSEHOLD', 'PCS', 1, 0, true, 100, now(), now())", s=sku)
    await _sql("INSERT INTO ecommerce_product_mappings (id, source_platform, external_product_id, external_sku, product_id, sync_status, "
               "created_at, updated_at) SELECT gen_random_uuid(), 'WOOCOMMERCE', CAST(:s AS varchar), CAST(:s AS varchar), id, 'SYNCED', now(), "
               "now() FROM products WHERE sku = :s", s=mapped)
    wh = uuid.uuid4()
    await _sql("INSERT INTO warehouses (id, code, name, warehouse_type, is_active, company_id, created_at, updated_at) VALUES "
               "(:i, :c, 'POVU web warehouse', 'FINISHED_GOODS', true, :co, now(), now())", i=wh, c=f"WEB-N14-{s}", co=w["A"])
    woo = woocommerce_app.create_woocommerce_app()

    class _Both(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            if request.url.host == "woo-sim.test":
                return await httpx.ASGITransport(app=woo).handle_async_request(request)
            return await _via(vault, request)
    provider_http.set_test_transport(_Both())
    for k, v in {"WOOCOMMERCE_SITE_URL": woocommerce_app.BASE, "WOOCOMMERCE_CONSUMER_KEY": woocommerce_app.SIM_KEY,
                 "WOOCOMMERCE_CONSUMER_SECRET": woocommerce_app.SIM_SECRET, "WOOCOMMERCE_WAREHOUSE_ID": str(wh)}.items():
        monkeypatch.setattr(settings, k, v)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=woo), base_url=woocommerce_app.BASE) as c:
        await c.post("/_sim/products", json={"id": 41, "sku": mapped, "manage_stock": True, "stock_quantity": 7})   # ERP offers 0
        await c.post("/_sim/products", json={"id": 42, "sku": extra, "manage_stock": True, "stock_quantity": 0})
    with company_context(w["A"]):
        async with AsyncSessionLocal() as db:
            out = await S.reconcile_published(db, sources=("woocommerce",))
            await db.commit()
    assert out["woocommerce"]["read_back"] == "live", out
    kinds = {(r[0], r[1]) for r in await _sql("SELECT kind, sku FROM vault_mismatches WHERE source = 'woocommerce' AND sku LIKE :p",
                                              p=f"POVU-N14-%{s}")}
    assert kinds == {("card_unexpected_listing", extra), ("card_stock_mismatch", mapped)}, kinds
