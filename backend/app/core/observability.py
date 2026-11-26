from __future__ import annotations

import json
import logging
import time
from collections import Counter
from threading import Lock
from typing import Any


REQUEST_ID_HEADER = "X-Request-ID"
PROCESS_TIME_HEADER = "X-Process-Time-Ms"

_metrics_lock = Lock()
_metrics_started_at = time.time()
_request_counts: Counter[str] = Counter()
_status_counts: Counter[str] = Counter()
_webhook_delivery_counts: Counter[str] = Counter()
_webhook_delivery_latency_buckets: Counter[int] = Counter()
_webhook_delivery_latency_count = 0
_webhook_delivery_latency_sum_ms = 0
_WEBHOOK_DELIVERY_LATENCY_BUCKETS_MS = (50, 100, 250, 500, 1000, 2500, 5000)
_slow_request_count = 0
_error_request_count = 0
_error_tracking_ready = False


from app.core.safe_log import redact_text  # noqa: E402


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),   # M52.S01.T004 secrets never reach the logs
        }
        for key in (
            "request_id", "method", "path", "status_code", "duration_ms",
            "event_id", "delivery_id", "subscription_id", "attempt_no",
            "correlation_id", "causation_id", "outcome", "response_status", "error_type",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info), 8000)
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(environment: str) -> None:
    if environment.lower() != "production":
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        return

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)


def init_error_tracking(dsn: str, environment: str) -> None:
    global _error_tracking_ready
    if not dsn:
        _error_tracking_ready = False
        return
    try:
        import sentry_sdk  # type: ignore

        sentry_sdk.init(dsn=dsn, environment=environment)
        _error_tracking_ready = True
    except Exception:
        logging.getLogger(__name__).exception("Error tracking initialization failed")
        _error_tracking_ready = False


def capture_exception(exc: Exception, context: dict[str, Any] | None = None) -> None:
    if not _error_tracking_ready:
        return
    try:
        import sentry_sdk  # type: ignore

        with sentry_sdk.push_scope() as scope:
            for key, value in (context or {}).items():
                scope.set_extra(key, value)
            sentry_sdk.capture_exception(exc)
    except Exception:
        logging.getLogger(__name__).exception("Error tracking capture failed")


def record_request(method: str, path: str, status_code: int, duration_ms: int) -> None:
    global _slow_request_count, _error_request_count
    key = f"{method.upper()} {path}"
    with _metrics_lock:
        if key not in _request_counts and len(_request_counts) >= 5000:   # bounded cardinality
            key = "OTHER"
        _request_counts[key] += 1
        _status_counts[str(status_code)] += 1
        if duration_ms > 500:
            _slow_request_count += 1
        if status_code >= 500:
            _error_request_count += 1


def record_webhook_delivery(outcome: str, duration_ms: int | None = None) -> None:
    """Record bounded-cardinality, per-process webhook delivery telemetry."""
    global _webhook_delivery_latency_count, _webhook_delivery_latency_sum_ms
    allowed = {"sent", "failed", "retrying", "dead_letter"}
    if outcome not in allowed:
        raise ValueError("Unsupported webhook delivery outcome")
    with _metrics_lock:
        _webhook_delivery_counts[outcome] += 1
        if duration_ms is not None:
            duration = max(0, int(duration_ms))
            _webhook_delivery_latency_count += 1
            _webhook_delivery_latency_sum_ms += duration
            for bucket in _WEBHOOK_DELIVERY_LATENCY_BUCKETS_MS:
                if duration <= bucket:
                    _webhook_delivery_latency_buckets[bucket] += 1


def metrics_snapshot() -> dict[str, Any]:
    with _metrics_lock:
        latency_buckets = {
            f"le_{bucket}_ms": _webhook_delivery_latency_buckets[bucket]
            for bucket in _WEBHOOK_DELIVERY_LATENCY_BUCKETS_MS
        }
        latency_buckets["le_inf_ms"] = _webhook_delivery_latency_count
        return {
            "uptime_seconds": int(time.time() - _metrics_started_at),
            "requests_total": sum(_request_counts.values()),
            "requests_by_route": dict(_request_counts),
            "responses_by_status": dict(_status_counts),
            "slow_requests_total": _slow_request_count,
            "error_requests_total": _error_request_count,
            "webhook_delivery_attempts_total": dict(_webhook_delivery_counts),
            "webhook_delivery_duration_ms": {
                "count": _webhook_delivery_latency_count,
                "sum": _webhook_delivery_latency_sum_ms,
                "buckets": latency_buckets,
            },
        }
