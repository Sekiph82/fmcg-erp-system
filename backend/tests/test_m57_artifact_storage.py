"""M57.S03.T007 artifact_upload_request -> grant -> upload -> signed download through the real app (needs ECO_DB=1).

PackLab/FormuLab are MOCKED by a service-account token from a mock IdP; files are synthetic POVU engineering files.
"""
import hashlib
import json
import os
import struct
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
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
async def _mock_idp(monkeypatch, tmp_path):
    from app.core.config import settings
    from app.services import ecosystem_identity as eid
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))

    async def fetch(_issuer):
        return {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}

    async def issuer(_db):
        return ISS
    monkeypatch.setattr(eid, "fetch_jwks", fetch)
    monkeypatch.setattr(eid, "_issuer", issuer)
    monkeypatch.setattr(settings, "ECOSYSTEM_ARTIFACT_PATH", str(tmp_path / "artifacts"), raising=False)
    eid._JWKS.clear()
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _stl(n=3):
    return b"POVU 5 L jerrycan".ljust(80, b" ") + struct.pack("<I", n) + b"\x00" * (50 * n)


def _req(data, name, media):
    return {"content_sha256": hashlib.sha256(data).hexdigest(), "byte_size": len(data), "media_type": media, "file_name": name,
            "kind": "model_3d"}


@DB
@pytest.mark.asyncio
async def test_upload_grant_store_and_signed_download():
    from sqlalchemy import select

    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.user import User

    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        u = User(email=f"de-{s}@povu.example", username=f"de{s}", full_name="POVU designer", hashed_password="x")
        db.add_all([u, ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                                      scopes=["artifacts.write"])])
        await db.commit()
        perms = [SimpleNamespace(code="quality.view", module="quality", action="view", is_active=True)]
        viewer = SimpleNamespace(id=u.id, username=u.username, email=u.email, full_name=u.full_name, is_superuser=False,
                                 is_active=True, access_scopes=[], roles=[SimpleNamespace(name="r", is_active=True,
                                                                                        permissions=perms, access_scopes=[])])
    svc = {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='artifacts.write')}"}
    stl = _stl()
    base = "/api/v1/ecosystem/artifacts"

    def local(url):
        p = urlsplit(url)
        assert p.scheme == "https"
        return f"{p.path}?{p.query}"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post(f"{base}/upload-requests", json=_req(stl, "jc.stl", "model/stl"))).status_code == 401
        r = await c.post(f"{base}/upload-requests", json=_req(stl, "jc.exe", "model/stl"), headers=svc)
        assert r.status_code == 415                                                       # extension outside the allowlist
        r = await c.post(f"{base}/upload-requests", json=_req(stl, "jc.glb", "model/stl"), headers=svc)
        assert r.status_code == 415                                                       # extension vs media type
        r = await c.post(f"{base}/upload-requests", json=_req(stl, "jc.stl", "model/stl"), headers=svc)
        assert r.status_code == 201 and r.json()["already_stored"] is False, r.text
        grant = r.json()
        up = local(grant["upload_url"])
        bad_sig = up.replace("sig=", "sig=0")
        assert (await c.put(bad_sig, content=stl, headers=svc)).status_code == 403          # signature checked
        assert (await c.put(up, content=stl[:-50], headers=svc)).status_code == 422          # size/digest checked
        assert (await c.put(up, content=stl, headers=svc)).status_code == 200
        assert (await c.put(up, content=stl, headers=svc)).status_code == 409                # single use
        again = await c.post(f"{base}/upload-requests", json=_req(stl, "jc-copy.stl", "model/stl"), headers=svc)
        assert again.json()["already_stored"] is True and again.json()["artifact_id"] == grant["artifact_id"]   # content-addressed

        # bytes that match their digest but not their type are refused (SVG with a script)
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        g = (await c.post(f"{base}/upload-requests", json={**_req(svg, "label.svg", "image/svg+xml"), "kind": "label_artwork"},
                          headers=svc)).json()
        assert (await c.put(local(g["upload_url"]), content=svg, headers=svc)).status_code == 415

        app.dependency_overrides[get_current_user] = lambda: viewer
        try:
            link = await c.get(f"/api/v1/packaging-specs/artifacts/{grant['artifact_id']}/download-url")
            assert link.status_code == 200, link.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        dl = await c.get(local(link.json()["url"]))                                          # no session: the signature is the key
        assert dl.status_code == 200 and dl.content == stl
        assert dl.headers["x-content-type-options"] == "nosniff" and "attachment" in dl.headers["content-disposition"]
        assert "default-src 'none'" in dl.headers["content-security-policy"]   # API CSP: nothing executes
        expired = local(link.json()["url"]).replace("exp=", "exp=1")
        assert (await c.get(expired)).status_code == 403
