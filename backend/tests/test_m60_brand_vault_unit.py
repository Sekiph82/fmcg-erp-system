"""M60 Brand Vault connector: pure checks (no database, no network)."""
import hashlib
import hmac
import time

from app.services import brand_vault_service as S

SECRET = "m60-webhook-secret-0123456789"


def _sig(body: bytes, ts: int, secret: str = SECRET) -> str:
    return f"t={ts},v1=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def test_signature_accepts_only_fresh_correctly_signed_bodies():
    body, now = b'{"seq":1}', int(time.time())
    assert S.verify_signature(SECRET, _sig(body, now), body)
    assert not S.verify_signature(SECRET, _sig(body, now), body + b" ")          # tampered body
    assert not S.verify_signature(SECRET, _sig(body, now, "x" * 20), body)       # wrong secret
    assert not S.verify_signature(SECRET, _sig(body, now - 3600), body)          # replayed after the window
    assert not S.verify_signature(SECRET, _sig(body, now + 3600), body)          # clock far in the future
    assert not S.verify_signature("", _sig(body, now, ""), body)                 # no secret configured = nothing is accepted
    for bad in ("", "garbage", "t=abc,v1=00", "v1=00"):
        assert not S.verify_signature(SECRET, bad, body)


def test_request_types_cover_the_agreed_list():
    assert set(S.REQUEST_TYPES) == {"image_needed", "label_design_needed", "video_ad_needed", "packshot_photo", "packaging_artwork_update",
                                    "label_text_update", "label_translation", "regulatory_mark_update", "pos_material",
                                    "social_ad_creative", "catalogue_layout", "retire_assets", "reprint"}


def test_blob_path_refuses_anything_but_a_sha256():
    import pytest
    from fastapi import HTTPException
    for bad in ("../x", "A" * 64, "ab", "g" * 64):
        with pytest.raises(HTTPException):
            S.blob_path(bad)


# ── M60 INT-R010/R011: streamed, capped download into a private temporary file ────────────────────────────
PNG_BODY = b"\x89PNG\r\n\x1a\n" + b"POVU-packshot" * 50


class _Stream(__import__("httpx").AsyncByteStream):
    def __init__(self, chunks, sent):
        self.chunks, self.sent = chunks, sent

    async def __aiter__(self):
        for c in self.chunks:
            self.sent.append(len(c))
            yield c


def _vault_net(monkeypatch, chunks, length=None):
    import httpx

    from app.core import provider_http
    from app.core.config import settings
    sent = []

    class T(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            h = {"content-length": str(length)} if length is not None else {}
            return httpx.Response(200, headers=h, stream=_Stream(chunks, sent))
    monkeypatch.setattr(settings, "BRAND_VAULT_URL", "http://vault.test")
    monkeypatch.setattr(settings, "BRAND_VAULT_API_KEY", "m60-test-key")
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local", raising=False)
    provider_http.set_test_transport(T())
    return sent


def _version(body):
    from types import SimpleNamespace
    return SimpleNamespace(size=len(body), sha256=hashlib.sha256(body).hexdigest(), erp_status="pending_approval", storage_key=None,
                           verified_at=None, erp_decision_note=None, vault_version_id=7, sku="POVU-ALC-1L", kind="packshot", revision=1,
                           id="v-1")


async def test_r011_download_stops_at_the_published_size_and_never_buffers_the_rest(monkeypatch, tmp_path):
    from app.core import provider_http
    monkeypatch.setattr(S, "blob_root", lambda: tmp_path)
    fails = []

    async def _failed(db, v, note, details):
        fails.append(note)
        v.erp_status = "checksum_failed"
    monkeypatch.setattr(S, "_content_failed", _failed)
    try:
        sent = _vault_net(monkeypatch, [b"x" * 65536] * 400)               # a 26 MB answer for a 650-byte file
        v = _version(PNG_BODY)
        assert await S._fetch_content(None, v, "/v1/assets/versions/7/download") is True
        assert v.erp_status == "checksum_failed" and "sent more" in fails[-1] and len(sent) <= 2
        sent = _vault_net(monkeypatch, [b"x"], length=10 ** 9)               # a declared size above the cap: nothing read
        v = _version(PNG_BODY)
        assert await S._fetch_content(None, v, "/x") is True and v.erp_status == "checksum_failed" and sent == []
        monkeypatch.setattr(S.settings, "BRAND_VAULT_MAX_BYTES", 100)        # a published size above the ERP limit: no download
        sent = _vault_net(monkeypatch, [PNG_BODY])
        v = _version(PNG_BODY)
        assert await S._fetch_content(None, v, "/x") is True and "limit" in fails[-1] and sent == []
        assert [p.name for p in tmp_path.iterdir()] == []                     # no temporary file left behind
    finally:
        provider_http.set_test_transport(None)


async def test_r010_a_stale_shared_part_file_never_blocks_a_verified_download(monkeypatch, tmp_path):
    from app.core import provider_http
    monkeypatch.setattr(S, "blob_root", lambda: tmp_path)
    try:
        _vault_net(monkeypatch, [PNG_BODY[:100], PNG_BODY[100:]])
        v = _version(PNG_BODY)
        (tmp_path / (v.sha256 + ".part")).mkdir()                             # what a crashed or concurrent writer used to leave
        assert await S._fetch_content(None, v, "/x") is True
        assert v.storage_key == v.sha256 and (tmp_path / v.sha256).read_bytes() == PNG_BODY
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted([v.sha256, v.sha256 + ".part"])
    finally:
        provider_http.set_test_transport(None)
