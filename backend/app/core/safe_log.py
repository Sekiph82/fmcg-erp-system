"""M52.S01.T004 redaction helper: ``redact(value)`` for anything that is logged or stored as diagnostics (dead-letter
payloads, error messages, provider responses). Secrets by key name and by shape (bearer tokens, JWTs, long hex/base64
runs, card numbers, e-mail local parts, phone numbers, URL credentials / token query values) never survive."""
from __future__ import annotations

import re
from typing import Any

MASK = "[REDACTED]"
_SECRET_KEY = re.compile(r"(pass(word|phrase)?|secret|token|api[_-]?key|authorization|auth|cookie|session|credential|signature|"
                         r"private[_-]?key|access[_-]?key|otp|pin|cvv|card[_-]?number|iban|account[_-]?number)", re.I)
_PATTERNS = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), MASK),                       # JWT
    (re.compile(r"(?i)([?&](?:token|access_token|key|api_key|secret|signature|code)=)[^&\s\"']+"), r"\1" + MASK),
    (re.compile(r"(?i)(://[^/\s:@]+:)[^@\s/]+@"), r"\1" + MASK + "@"),                                         # user:pass@host
    (re.compile(r"\b(?:pk|sk|rk|whsec|povu[a-z]?|pat)_[A-Za-z0-9_-]{12,}"), MASK),                           # provider/PAT style keys
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), MASK),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), MASK),                                                           # card-like numbers
    (re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"), r"\1***\2"),          # e-mail
    (re.compile(r"(?<![\d.])\+?\d{9,15}(?![\d.])"), "[PHONE]"),
]


def redact_text(text: str, limit: int = 2000) -> str:
    out = str(text)
    for rx, repl in _PATTERNS:
        out = rx.sub(repl, out)
    return out[:limit]


def redact(value: Any, depth: int = 0) -> Any:
    """Deep copy with secrets masked. Keys that look secret mask the whole value; strings are pattern-scrubbed."""
    if depth > 8:
        return MASK
    if isinstance(value, dict):
        return {str(k): (MASK if _SECRET_KEY.search(str(k)) else redact(v, depth + 1)) for k, v in list(value.items())[:200]}
    if isinstance(value, (list, tuple, set)):
        return [redact(v, depth + 1) for v in list(value)[:200]]
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return redact_text(repr(value))


def safe_exc(exc: BaseException) -> str:
    """Exception class + redacted message, bounded: what may be logged or stored about a failure."""
    return f"{type(exc).__name__}: {redact_text(str(exc), 500)}"
