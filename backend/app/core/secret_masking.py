"""One central secret-masking helper for integration payloads, config and error text (M59 INT-001/036/037/038).

`mask_secrets` walks nested dicts/lists and replaces the value of every key that looks secret (substring rules) with
MASK; `mask_text` removes credential-looking values from free text (Bearer/Basic tokens, user:pass@ URLs,
`password=...` pairs); `mask_json_text` does the right one for a stored JSON string.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

MASK = "***"

# a key is secret when its lower-cased name contains one of these
SECRET_KEY_PARTS = (
    "password", "passwd", "pwd", "passkey", "secret", "token", "key", "authorization", "credential", "private",
    "signature", "otp", "pin_code", "cookie", "bearer",
)
# names that contain "key" (or similar) but are references, not secrets
SAFE_KEYS = frozenset({
    "idempotency_key", "tenant_key", "connector_key", "partition_key", "sort_key", "cursor_key", "primary_key",
    "reference_key", "dedupe_key", "key_id", "keyword", "keywords", "monkey", "public_key_id",
})

_SECRETISH = re.compile(
    r"""(?i)(password|passwd|pwd|secret|token|api[_-]?key|passkey|authorization)(["']?\s*(?:[:=]|\bis\b)\s*["']?)(?!\*\*\*)[^\s"',;&}]+""")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_URL_CREDS = re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{5,}\b")


def is_secret_key(name: Any) -> bool:
    n = str(name).lower()
    if n in SAFE_KEYS:
        return False
    return any(p in n for p in SECRET_KEY_PARTS)


def mask_text(text: Optional[str], limit: Optional[int] = None) -> Optional[str]:
    """Free text safe to store/show: no credential-looking values. `limit` bounds the length."""
    if not text:
        return text
    text = str(text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} {MASK}", text)
    text = _JWT.sub(MASK, text)
    text = _URL_CREDS.sub(rf"\1{MASK}@", text)
    text = _SECRETISH.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
    return text[:limit] if limit else text


def mask_secrets(value: Any) -> Any:
    """Deep copy of `value` with secret-keyed values replaced and string values text-masked."""
    if isinstance(value, dict):
        return {k: (mask_secrets(v) if isinstance(v, dict) and str(k).lower() == "credentials"   # a credential REFERENCE block
                    else MASK if is_secret_key(k) and v not in (None, "") else mask_secrets(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_secrets(v) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


def mask_json_text(raw: Optional[str]) -> Optional[str]:
    """A stored JSON string with its secrets masked; non-JSON text is text-masked."""
    if not raw:
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return mask_text(raw)
    return json.dumps(mask_secrets(parsed))
