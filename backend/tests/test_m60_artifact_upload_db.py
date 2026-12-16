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


def _rng(data, a, b):
    return {"Content-Range": f"bytes {a}-{b - 1}/{len(data)}"}


@DB
@pytest.mark.asyncio
async def test_chunked_upload_interrupted_then_resumed_and_verified():
    from app.core.config import settings
    from app.main import app
    svc = await _service_headers()
    data = _stl(2000, tag=b"POVU chunked 100 MB+ stand-in")           # ~100 KB
    step = 30_000
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        up = _local((await _grant(c, svc, data))["upload_url"])
        assert (await c.get(up)).json()["received_bytes"] == 0
        r = await c.put(up, content=data[:step], headers=_rng(data, 0, step))
        assert r.status_code == 202 and r.json()["received_bytes"] == step and r.headers["upload-offset"] == str(step)

        # connection drops half way through the second chunk: the server keeps only the committed offset
        async def broken():
            yield data[step:step + 10_000]
            raise RuntimeError("connection lost")
        try:
            r = await c.put(up, content=broken(), headers=_rng(data, step, 2 * step))
            assert r.status_code >= 400
        except Exception:
            pass
        st = (await c.get(up)).json()
        assert st["received_bytes"] == step and st["status"] == "PENDING"

        # a short chunk and a chunk at the wrong offset are refused and report the offset
        r = await c.put(up, content=data[step:step + 5], headers=_rng(data, step, 2 * step))
        assert r.status_code == 422
        r = await c.put(up, content=data[2 * step:3 * step], headers=_rng(data, 2 * step, 3 * step))
        assert r.status_code == 409 and r.headers["upload-offset"] == str(step)
        assert (await c.put(up, content=b"x", headers={"Content-Range": "bytes 0-0/5"})).status_code == 422   # wrong total

        # the signed link expires mid-way: a fresh grant for the same artifact resumes at the same offset
        grant2 = await _grant(c, svc, data)
        up2 = _local(grant2["upload_url"])
        assert (await c.get(up2)).json()["received_bytes"] == step
        pos = step
        while pos < len(data):
            end = min(pos + step, len(data))
            r = await c.put(up2, content=data[pos:end], headers=_rng(data, pos, end))
            assert r.status_code == (200 if end == len(data) else 202), r.text
            pos = end
        assert r.json()["status"] == "READY" and r.json()["content_sha256"] == hashlib.sha256(data).hexdigest()
        assert (await c.get(up2)).json()["status"] == "READY"
        assert (await c.put(up2, content=data[:10], headers=_rng(data, 0, 10))).status_code == 409   # single use after READY
        assert (await c.post(f"{BASE}/upload-requests", json=_req(data), headers=svc)).json()["already_stored"] is True
        stored = os.path.join(settings.ECOSYSTEM_ARTIFACT_PATH, hashlib.sha256(data).hexdigest()[:2], hashlib.sha256(data).hexdigest())
        assert open(stored, "rb").read() == data
        assert not any(os.scandir(os.path.join(settings.ECOSYSTEM_ARTIFACT_PATH, ".parts")))          # parts cleaned up


@DB
@pytest.mark.asyncio
async def test_chunked_upload_wrong_digest_restarts_and_complete_endpoint():
    from app.main import app
    svc = await _service_headers()
    data = _stl(300, tag=b"POVU chunked digest")
    bad = bytearray(data)
    bad[200] ^= 0xFF                                                   # same size, other bytes
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        up = _local((await _grant(c, svc, data))["upload_url"])
        n = len(data)
        assert (await c.put(up, content=bytes(bad[:n // 2]), headers=_rng(data, 0, n // 2))).status_code == 202
        r = await c.put(up, content=bytes(bad[n // 2:]), headers=_rng(data, n // 2, n))
        assert r.status_code == 422                                    # digest mismatch on the final chunk
        assert (await c.get(up)).json()["received_bytes"] == 0         # restart from zero
        assert (await c.post(up.replace("/upload/", "/upload/").replace("?", "/complete?", 1))).status_code == 409   # nothing to complete
        assert (await c.put(up, content=data[:n // 2], headers=_rng(data, 0, n // 2))).status_code == 202
        assert (await c.put(up, content=data[n // 2:], headers=_rng(data, n // 2, n))).status_code == 200


@DB
@pytest.mark.asyncio
async def test_chunked_limits_and_abandoned_parts_expire(monkeypatch):
    from app.core.config import settings
    from app.main import app
    from app.services import ecosystem_artifacts as art
    svc = await _service_headers()
    data = _stl(300, tag=b"POVU chunked expiry")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        # configurable maximum size (default 1 GB)
        monkeypatch.setattr(settings, "ECOSYSTEM_ARTIFACT_MAX_BYTES", 1000, raising=False)
        r = await c.post(f"{BASE}/upload-requests", json=_req(data), headers=svc)
        assert r.status_code == 413
        monkeypatch.setattr(settings, "ECOSYSTEM_ARTIFACT_MAX_BYTES", 1024 ** 3, raising=False)
        assert settings.__class__.model_fields["ECOSYSTEM_ARTIFACT_MAX_BYTES"].default == 1024 ** 3
        monkeypatch.setattr(settings, "ECOSYSTEM_UPLOAD_MAX_CHUNK_BYTES", 1000, raising=False)
        up = _local((await _grant(c, svc, data))["upload_url"])
        assert (await c.put(up, content=data[:5000], headers=_rng(data, 0, 5000))).status_code == 413
        monkeypatch.setattr(settings, "ECOSYSTEM_UPLOAD_MAX_CHUNK_BYTES", 64 * 1024 * 1024, raising=False)
        assert (await c.put(up, content=data[:5000], headers=_rng(data, 0, 5000))).status_code == 202

        # abandoned: older than the part TTL -> discarded on status and by cleanup
        parts = os.path.join(settings.ECOSYSTEM_ARTIFACT_PATH, ".parts")
        old = time.time() - 3 * 86400
        for f in os.listdir(parts):
            os.utime(os.path.join(parts, f), (old, old))
        assert (await c.get(up)).json()["received_bytes"] == 0
        assert (await c.put(up, content=data[:5000], headers=_rng(data, 0, 5000))).status_code == 202
        for f in os.listdir(parts):
            os.utime(os.path.join(parts, f), (old, old))
        stray = os.path.join(settings.ECOSYSTEM_ARTIFACT_PATH, ".upload.stray")
        open(stray, "wb").write(b"x")
        os.utime(stray, (old, old))
        assert art.cleanup_abandoned() >= 3 and not os.path.exists(stray)


@DB
@pytest.mark.asyncio
async def test_r024_cleanup_never_removes_the_parts_of_an_upload_in_progress():
    """INT-R024: a new upload request sweeps abandoned parts (older than the part TTL). A chunk that is still streaming (a slow link
    that crossed the TTL) had its committed-offset file and, on Linux, its part file deleted under it: the upload ended in a 500 or
    restarted. The sweep now skips any artifact whose upload holds its claim, and still sweeps truly abandoned parts."""
    from app.core.config import settings
    from app.main import app
    svc = await _service_headers()
    data = _stl(400, tag=b"POVU slow chunk")
    other = _stl(5, tag=b"POVU other request")
    n = len(data)
    parts = os.path.join(settings.ECOSYSTEM_ARTIFACT_PATH, ".parts")
    seen = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
        grant = await _grant(c, svc, data)
        up, aid = _local(grant["upload_url"]), grant["artifact_id"]
        assert (await c.put(up, content=data[:n // 2], headers=_rng(data, 0, n // 2))).status_code == 202
        abandoned = _stl(9, tag=b"POVU abandoned")
        stale = await _grant(c, svc, abandoned)                                              # a truly abandoned upload
        sup = _local(stale["upload_url"])
        assert (await c.put(sup, content=abandoned[:100], headers=_rng(abandoned, 0, 100))).status_code == 202

        async def slow_last_chunk():
            yield data[n // 2:n // 2 + 100]
            old = time.time() - 3 * 86400                                                   # the chunk has been streaming "for days"
            for f in os.listdir(parts):
                os.utime(os.path.join(parts, f), (old, old))
            r = await c.post(f"{BASE}/upload-requests", json=_req(other, name="o.stl"), headers=svc)   # runs the sweep
            seen["sweep"] = r.status_code
            seen["off_kept"] = os.path.exists(os.path.join(parts, f"{aid}.off"))
            seen["stale_gone"] = not os.path.exists(os.path.join(parts, f"{stale['artifact_id']}.off"))
            yield data[n // 2 + 100:]
        r = await c.put(up, content=slow_last_chunk(), headers=_rng(data, n // 2, n))
        assert seen == {"sweep": 201, "off_kept": True, "stale_gone": True}, seen
        assert r.status_code == 200 and r.json()["status"] == "READY", r.text
