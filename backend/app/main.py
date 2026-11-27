import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core import json_numbers

json_numbers.install()  # Decimal → JSON number in every response model (before routes are built)
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.csrf import CSRFOriginMiddleware
from app.core.document_upload_limit import DocumentUploadBodyLimitMiddleware
from app.core.exception_handlers import register_handlers
from app.core.input_sanitizer import InputSanitizerMiddleware
from app.core.observability import (
    PROCESS_TIME_HEADER,
    REQUEST_ID_HEADER,
    capture_exception,
    configure_logging,
    init_error_tracking,
    metrics_snapshot,
    record_request,
)
from app.core import correlation
from app.core.security_headers import SecurityHeadersMiddleware
from app.db.seed import seed_admin, seed_management_users
from app.db.session import AsyncSessionLocal
from app.services.webhook_dispatcher import run_webhook_dispatcher
from app.services.mqtt_bridge import run_mqtt_bridge
from app.services.crm_automation_service import run_crm_automation
import app.models  # noqa: F401 - ensure all models are registered

configure_logging(settings.ENVIRONMENT)
correlation.install_log_filter()
init_error_tracking(settings.ERROR_TRACKING_DSN, settings.ENVIRONMENT)
logger = logging.getLogger(__name__)


async def run_provider_credentials_refresh(interval: int = 60) -> None:
    """Keys entered in Integrations → Provider keys reach every worker within a minute."""
    from app.services.provider_credentials import apply

    from app.core.tenant_context import each_company   # M52.S01.T017: credentials are per company
    while True:
        async for _company in each_company():
            try:
                async with AsyncSessionLocal() as db:
                    await apply(db)
            except Exception:
                logger.exception("provider credentials refresh failed")
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s v%s", settings.PROJECT_NAME, settings.VERSION)
    logger.info("Automatic table creation disabled; use Alembic migrations for schema changes")
    from app.core.deploy_warnings import warn_on_startup   # M48.S01.T023 F10 proxy / rate-limit warning
    warn_on_startup()
    try:   # M52.S01.T017: a superuser connection silently disables row level security
        from app.db.session import engine as _engine
        from app.core.tenant_context import warn_if_superuser
        async with _engine.connect() as _c:
            await _c.run_sync(warn_if_superuser)
    except RuntimeError:
        raise   # production on a superuser database role: refuse to start
    except Exception:
        logger.warning("tenancy startup check skipped", exc_info=True)

    try:
        async with AsyncSessionLocal() as db:
            await seed_admin(db)
        async with AsyncSessionLocal() as db:
            await seed_management_users(db)
        from app.db.seed_finance import seed_finance_data
        async with AsyncSessionLocal() as db:
            await seed_finance_data(db)
            await db.commit()  # the seed only flushes: without this the chart of accounts never persisted
        if settings.SEED_DEMO_DATA:
            from app.db.seed_production import seed_production_data
            async with AsyncSessionLocal() as db:
                await seed_production_data(db)
            from app.db.seed_inventory import seed_inventory_data
            async with AsyncSessionLocal() as db:
                await seed_inventory_data(db)
        logger.info("Seed completed")
    except Exception:
        logger.exception("Seed failed; admin user may not exist yet")

    dispatcher_task = asyncio.create_task(
        run_webhook_dispatcher(), name="webhook-dispatcher"
    )
    mqtt_task = asyncio.create_task(run_mqtt_bridge(), name="mqtt-bridge")
    automation_task = asyncio.create_task(run_crm_automation(), name="crm-automation")
    credentials_task = asyncio.create_task(run_provider_credentials_refresh(), name="provider-credentials")
    from app.services.cbk_rates import run_cbk_rates
    cbk_task = asyncio.create_task(run_cbk_rates(), name="cbk-rates")
    from app.services.email_mailbox_service import run_mailbox_sync
    mailbox_task = asyncio.create_task(run_mailbox_sync(), name="mailbox-sync")
    from app.services.calendar_sync_service import run_calendar_sync
    calendar_task = asyncio.create_task(run_calendar_sync(), name="calendar-sync")
    from app.services.booking_service import run_reminders
    booking_task = asyncio.create_task(run_reminders(), name="booking-reminders")
    from app.services.quota_service import run_weekly_snapshots
    quota_task = asyncio.create_task(run_weekly_snapshots(), name="quota-snapshots")
    from app.services.transcription_service import run_pending as run_transcriptions
    transcription_task = asyncio.create_task(run_transcriptions(), name="call-transcription")
    from app.services.crm_chat_service import run_purge
    chat_purge_task = asyncio.create_task(run_purge(), name="chat-purge")
    from app.services.approval_inbox_service import run_approval_notifier
    approval_task = asyncio.create_task(run_approval_notifier(), name="approval-notifier")
    from app.services.web_push_service import install_notification_hook
    install_notification_hook()  # new in-app notifications are also pushed to installed apps (M37.S03.T001)
    try:
        yield
    finally:
        for task in (dispatcher_task, mqtt_task, automation_task, credentials_task, cbk_task, mailbox_task, calendar_task, booking_task, quota_task, transcription_task, chat_purge_task, approval_task):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        logger.info("Shutting down %s", settings.PROJECT_NAME)


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description=(
        "## FMCG ERP REST API\n\n"
        "Full-suite enterprise resource planning API for fast-moving consumer goods companies. "
        "Covers inventory, sales, procurement, manufacturing, finance, HR, quality, CRM, "
        "logistics, reporting, and notifications.\n\n"
        "### Authentication\n"
        "All protected endpoints require a Bearer token obtained from `POST /api/v1/auth/login`. "
        "Include the token as `Authorization: Bearer <token>`.\n\n"
        "### Permissions\n"
        "Access is role-based. Each endpoint declares the required permission code "
        "(e.g. `inventory.view`, `sales.create`). See `GET /api/v1/modules/manifest` "
        "for the full permission code registry.\n\n"
        "### Rate Limits\n"
        "Default: 1000 requests/minute per authenticated user. "
        "Bulk endpoints may have lower individual limits.\n\n"
        "### Environments\n"
        "- Development: `http://localhost:8000`\n"
        "- Staging/Production: configured via `BACKEND_CORS_ORIGINS`"
    ),
    contact={
        "name": "ERP Support",
        "email": "support@erp.internal",
    },
    license_info={
        "name": "Proprietary",
    },
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(InputSanitizerMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)  # M52: level 9 (default) cost 3.3 ms vs 1.1 ms per 85 KB body for +0.8% size

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(CSRFOriginMiddleware, allowed_origins=settings.BACKEND_CORS_ORIGINS)
app.add_middleware(DocumentUploadBodyLimitMiddleware)
from app.core.tenant_context import TenantContextMiddleware  # noqa: E402  M52.S01.T017: outermost, so no company leaks between requests
app.add_middleware(TenantContextMiddleware)


_NO_TIMEOUT_PATHS = {"/live", "/ready", "/health", "/metrics"}


@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    t0 = time.monotonic()
    request_id = correlation.set_id(request.headers.get(REQUEST_ID_HEADER))   # M52.S01.T004 validated, ContextVar-carried
    request.state.request_id = request_id

    timeout = (
        None
        if request.url.path in _NO_TIMEOUT_PATHS
        else settings.REQUEST_TIMEOUT_SECONDS
    )

    try:
        if timeout:
            response = await asyncio.wait_for(call_next(request), timeout=timeout)
        else:
            response = await call_next(request)
    except asyncio.TimeoutError:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        record_request(request.method, request.url.path, 504, elapsed_ms)
        logger.warning(
            "Request timed out",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "timeout_seconds": timeout,
                "duration_ms": elapsed_ms,
            },
        )
        return JSONResponse(
            status_code=504,
            content={
                "error": "request_timeout",
                "detail": f"Request exceeded the {timeout}s timeout limit.",
                "path": request.url.path,
                "correlation_id": request_id,
            },
            headers={REQUEST_ID_HEADER: request_id},
        )
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        record_request(request.method, request.url.path, 500, elapsed_ms)
        capture_exception(
            exc,
            {
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "duration_ms": elapsed_ms,
            },
        )
        logger.exception(
            "Unhandled exception in request pipeline",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": 500,
                "duration_ms": elapsed_ms,
            },
        )
        return JSONResponse(
            status_code=500,
            content={
                "error": "internal_server_error",
                "detail": "An unexpected error occurred.",
                "path": request.url.path,
                "correlation_id": request_id,
            },
            headers={REQUEST_ID_HEADER: request_id},
        )
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    response.headers[PROCESS_TIME_HEADER] = str(elapsed_ms)
    response.headers[REQUEST_ID_HEADER] = request_id
    # M47.S01.T003: label by the route TEMPLATE, never the raw path (customer link tokens must not reach /metrics)
    route = request.scope.get("route")
    record_request(request.method, getattr(route, "path_format", None) or getattr(route, "path", None) or "<unmatched>",
                   response.status_code, elapsed_ms)
    if elapsed_ms > 500:
        logger.warning(
            "Slow request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": elapsed_ms,
            },
        )
    return response


app.include_router(api_router, prefix=settings.API_V1_STR)
from app.core.route_cache import install as _install_route_cache  # M52: memoise FastAPI included-router matching (3k routes)
_install_route_cache()
register_handlers(app)
from app.core.log_redaction import install as _install_log_redaction  # noqa: E402
_install_log_redaction()   # voice callback ?token= never reaches the access log (M44.S01.T014)


_db_health_cache: dict = {"status": "unknown", "checked_at": 0.0}
_DB_HEALTH_TTL = 8.0  # seconds


async def _check_db_health() -> str:
    now = time.monotonic()
    if now - _db_health_cache["checked_at"] < _DB_HEALTH_TTL:
        return _db_health_cache["status"]
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        _db_health_cache["status"] = "connected"
    except Exception as exc:
        logger.warning("Health check: database unavailable - %s", exc)
        _db_health_cache["status"] = "unavailable"
    _db_health_cache["checked_at"] = time.monotonic()
    return _db_health_cache["status"]


@app.get("/live")
async def liveness():
    """Kubernetes liveness probe — no external dependencies checked."""
    return {"status": "ok"}


@app.get("/ready")
async def readiness():
    """Kubernetes readiness probe — checks DB (cached)."""
    db_status = await _check_db_health()
    code = 200 if db_status == "connected" else 503
    return JSONResponse({"status": "ok" if code == 200 else "degraded", "database": db_status}, status_code=code)


@app.get("/health")
async def health():
    """Legacy combined health endpoint with cached DB check."""
    db_status = await _check_db_health()
    return {"status": "ok", "database": db_status}


@app.get("/metrics")
async def metrics(request: Request):
    """Process metrics: needs `Authorization: Bearer <METRICS_TOKEN>` when that is set, otherwise loopback callers only
    (M47.S01.T003: it was public)."""
    import hmac
    token = settings.METRICS_TOKEN
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    local = (request.client.host if request.client else "") in ("127.0.0.1", "::1", "localhost")
    if (token and not hmac.compare_digest(given.encode(), token.encode())) or (not token and not local):
        return JSONResponse(status_code=404, content={"error": "not_found", "detail": "Not Found"})
    return metrics_snapshot()


@app.get("/")
async def root():
    return {"message": f"{settings.PROJECT_NAME} API", "docs": "/docs"}
