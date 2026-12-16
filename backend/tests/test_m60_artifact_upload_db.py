"""M60 INT-040/156 atomic single-use upload claim and INT-126 resumable chunked upload (needs ECO_DB=1).

PackLab is MOCKED by a service-account token from a mock IdP; files are synthetic POVU engineering files.
"""
import asyncio
import hashlib
import json
import os
import struct
import time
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
BASE = "/api/v1/ecosystem/artifacts"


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


def _stl(n=3, tag=b"POVU 5 L jerrycan"):
    return tag.ljust(80, b" ") + struct.pack("<I", n) + b"\x00" * (50 * n)


def _req(data, name="jc.stl", media="model/stl"):
    return {"content_sha256": hashlib.sha256(data).hexdigest(), "byte_size": len(data), "media_type": media, "file_name": name,
            "kind": "model_3d"}


def _local(url):
    p = urlsplit(url)
    assert p.scheme == "https"
    return f"{p.path}?{p.query}"


async def _service_headers():
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.ecosystem_identity import ServiceAccount
    s = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        company = (await db.execute(select(Company).limit(1))).scalar_one()
        db.add(ServiceAccount(name="PackLab server", client_id=f"packlab-{s}", app="packlab", company_id=company.id,
                              scopes=["artifacts.write"]))
        await db.commit()
    return {"Authorization": f"Bearer {_token(str(uuid4()), azp=f'packlab-{s}', scope='artifacts.write')}"}


async def _grant(c, svc, data, **kw):
    r = await c.post(f"{BASE}/upload-requests", json=_req(data, **kw), headers=svc)
    assert r.status_code == 201, r.text
    return r.json()


@DB
@pytest.mark.asyncio
async def test_concurrent_uploads_to_one_grant_exactly_one_succeeds():
    from app.main import app
    svc = await _service_headers()
    data = _stl(40, tag=b"POVU concurrent claim")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        grant = await _grant(c, svc, data)
        up = _local(grant["upload_url"])

        async def slow():                       # holds the claim while the others arrive
            yield data[:100]
            await asyncio.sleep(1.5)
            yield data[100:]

        first = asyncio.ensure_future(c.put(up, content=slow()))
        await asyncio.sleep(0.5)
        others = await asyncio.gather(*[c.put(up, content=data) for _ in range(4)])
        assert [r.status_code for r in others] == [409] * 4, [r.text for r in others]
        r1 = await first
        assert r1.status_code == 200, r1.text
        assert (await c.put(up, content=data)).status_code == 409               # after commit: READY -> single use
        again = await c.post(f"{BASE}/upload-requests", json=_req(data), headers=svc)
        assert again.json()["already_stored"] is True


@DB
@pytest.mark.asyncio
async def test_simultaneous_identical_uploads_store_once():
    from app.main import app
    svc = await _service_headers()
    data = _stl(7, tag=b"POVU simultaneous")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        up = _local((await _grant(c, svc, data))["upload_url"])
        rs = await asyncio.gather(*[c.put(up, content=data) for _ in range(6)])
        codes = sorted(r.status_code for r in rs)
        assert codes == [200] + [409] * 5, codes
