"""M60 INT-001/036/037/038/155: one central recursive secret-masking helper (no database)."""
import json

from app.core.secret_masking import MASK, mask_json_text, mask_secrets, mask_text
from app.services.integration_console_service import scrub


def test_nested_dicts_and_lists_are_masked():
    payload = {
        "order": "POVU-ALC-1L", "idempotency_key": "ik-1",
        "auth": {"client_secret": "s3cr3t", "nested": [{"api_key": "k1", "sku": "POVU-ALC-1L"}, {"Password": "p"}]},
        "headers": {"Authorization": "Bearer abc.def.ghi", "X-Trace": "t"},
        "BusinessShortCode": 174379, "Passkey": "pk",
    }
    out = mask_secrets(payload)
    blob = json.dumps(out)
    for leak in ("s3cr3t", "k1", '"p"', "abc.def.ghi", "pk"):
        assert leak not in blob, leak
    assert out["order"] == "POVU-ALC-1L" and out["idempotency_key"] == "ik-1"
    assert out["auth"]["nested"][0]["sku"] == "POVU-ALC-1L"
    assert out["BusinessShortCode"] == 174379
    assert payload["auth"]["client_secret"] == "s3cr3t"          # input is not mutated


def test_value_patterns_in_free_text_and_string_values():
    assert "abc123" not in mask_text("Authorization: Bearer abc123")
    assert "s3cr3t" not in mask_text("GET https://user:s3cr3t@shop.example/api failed")
    assert "hunter2" not in mask_text("login failed password=hunter2 for x")
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"
    assert jwt not in json.dumps(mask_secrets({"note": f"sent {jwt} ok"}))
    assert scrub("token: 'hunter2'") == "token: '***'"


def test_json_text_masks_json_and_plain_text():
    assert "zzz" not in mask_json_text('{"a": {"token": "zzz"}}')
    assert "zzz" not in mask_json_text("api_key=zzz and more")
    assert mask_json_text(None) is None and mask_json_text("") == ""
    assert MASK in mask_json_text('{"secret": "x"}')


def test_credentials_reference_block_is_kept_but_raw_credentials_masked():
    out = mask_secrets({"credentials": {"store": "provider_credentials", "password": "p"}, "x": {"credentials": "user:pw"}})
    assert out["credentials"] == {"store": "provider_credentials", "password": MASK}
    assert out["x"]["credentials"] == MASK
