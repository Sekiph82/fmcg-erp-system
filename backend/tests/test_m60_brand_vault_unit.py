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
