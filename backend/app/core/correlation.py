"""M52.S01.T004 correlation id: one id per request, carried in a ContextVar so logs, error bodies, dead letters and
outbound provider calls (X-Request-ID) all quote the same value. An id sent by the caller is accepted only when it is a
short harmless token; anything else is replaced (log forging / header injection)."""
from __future__ import annotations

import logging
import re
import uuid
from contextvars import ContextVar
from typing import Optional

HEADER = "X-Request-ID"
_VALID = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")
_current: ContextVar[Optional[str]] = ContextVar("correlation_id", default=None)


def clean(value: Optional[str]) -> str:
    return value if value and _VALID.match(value) else str(uuid.uuid4())


def set_id(value: Optional[str]) -> str:
    cid = clean(value)
    _current.set(cid)
    return cid


def get_id() -> Optional[str]:
    return _current.get()


class CorrelationFilter(logging.Filter):
    """Adds ``correlation_id`` to every log record (the JSON/plain formatters may print it)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "correlation_id", None):
            record.correlation_id = _current.get() or "-"
        return True


def install_log_filter() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, CorrelationFilter) for f in root.filters):
        root.addFilter(CorrelationFilter())
        for h in root.handlers:
            h.addFilter(CorrelationFilter())
