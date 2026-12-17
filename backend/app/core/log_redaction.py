"""Keep URL secrets out of access logs (M44.S01.T014).

Africa's Talking voice callbacks are unsigned, so their secret travels as ?token=… in the URL by provider design;
uvicorn's access log would print it. This filter masks token-like query values in every access-log line."""
from __future__ import annotations

import logging
import re

_SECRET_QS = re.compile(r"([?&](?:token|access_token|secret|key)=)[^&\s\"]+", re.IGNORECASE)


def redact(text: str) -> str:
    return _SECRET_QS.sub(r"\1[REDACTED]", text)


class RedactQuerySecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        return True


def _scrub_arg(a):
    from app.core.secret_masking import mask_pii, mask_pii_text, mask_secrets, mask_text
    if isinstance(a, str):
        return mask_pii_text(mask_text(a))
    if isinstance(a, (dict, list, tuple)):
        return mask_pii(mask_secrets(a))
    if isinstance(a, BaseException):
        return mask_pii_text(mask_text(f"{a.__class__.__name__}: {a}" if not str(a) else str(a)))
    return a


def _scrub(record: logging.LogRecord) -> None:
    """M60 INT-R023: the application's own log lines carry no credentials or personal data (phones, e-mails, M-Pesa callbacks).
    Arguments are masked one by one, so the argument shape a formatter expects is kept."""
    if isinstance(record.msg, str):
        from app.core.secret_masking import mask_pii_text, mask_text
        record.msg = mask_pii_text(record.msg) if record.args else mask_pii_text(mask_text(record.msg))
    if isinstance(record.args, tuple):
        record.args = tuple(_scrub_arg(a) for a in record.args)
    elif isinstance(record.args, dict):
        record.args = {k: _scrub_arg(v) for k, v in record.args.items()}
    # own audit A09: a logged exception's text (provider URLs with ?token=, payloads with phone numbers) is rendered here, masked,
    # and stored as exc_text, which logging formatters print instead of formatting the exception again
    if record.exc_info and record.exc_info[0] is not None and not record.exc_text:
        from app.core.secret_masking import mask_pii_text, mask_text
        record.exc_text = mask_pii_text(mask_text(_FMT.formatException(record.exc_info)))
    if record.stack_info:
        from app.core.secret_masking import mask_pii_text, mask_text
        record.stack_info = mask_pii_text(mask_text(record.stack_info))


_FMT = logging.Formatter()
# the application's loggers, plus the HTTP client, whose request lines carry provider URLs (query keys) at INFO
_SCRUBBED = ("app", "httpx", "httpcore")


_FACTORY_MARK = "_povu_pii_factory"


def install() -> None:
    for name in ("uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactQuerySecrets) for f in lg.filters):
            lg.addFilter(RedactQuerySecrets())
    old = logging.getLogRecordFactory()
    if getattr(old, _FACTORY_MARK, False):
        return

    def factory(*args, **kwargs):
        rec = old(*args, **kwargs)
        if rec.name.split(".", 1)[0] in _SCRUBBED:
            try:
                _scrub(rec)
            except Exception:       # masking must never lose the log line
                pass
        return rec
    setattr(factory, _FACTORY_MARK, True)
    logging.setLogRecordFactory(factory)
