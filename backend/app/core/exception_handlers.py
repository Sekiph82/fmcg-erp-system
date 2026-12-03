"""
Global exception handlers — ensure no stack traces or internal details
are ever leaked to API consumers.

Register in main.py via:
    from app.core.exception_handlers import register_handlers
    register_handlers(app)
"""
from __future__ import annotations

import logging
import re
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core import correlation
from app.core.observability import capture_exception

log = logging.getLogger(__name__)


def register_handlers(app: FastAPI) -> None:
    """Attach all global exception handlers to the FastAPI app."""

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        """Return structured error — never expose internal paths or stack traces."""
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": _status_label(exc.status_code),
                "code": _error_code(exc.detail, exc.status_code),  # M51.S01.T008 stable machine code for localization
                "detail": exc.detail,
                "path": request.url.path,
                "correlation_id": correlation.get_id(),
            },
            headers=getattr(exc, "headers", None),   # WWW-Authenticate (step-up), Retry-After, ... reach the client
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        """Return readable validation errors without internal model details."""
        errors = []
        for err in exc.errors():
            field = " → ".join(str(p) for p in err.get("loc", []))
            errors.append({"field": field, "message": err.get("msg", "invalid value")})
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": "validation_error",
                "code": "validation_error",
                "detail": "Request validation failed.",
                "fields": errors,
                "path": request.url.path,
                "correlation_id": correlation.get_id(),
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        """Catch-all: log full traceback internally, return generic 500."""
        capture_exception(
            exc,
            {
                "request_id": getattr(request.state, "request_id", None),
                "method": request.method,
                "path": request.url.path,
                "correlation_id": correlation.get_id(),
            },
        )
        log.exception(
            "Unhandled exception on %s %s",
            request.method,
            request.url.path,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": "internal_server_error",
                "code": "internal_server_error",
                "detail": "An unexpected error occurred. Please try again later.",
                "path": request.url.path,
                "correlation_id": correlation.get_id(),
            },
        )

    @app.exception_handler(DBAPIError)
    async def row_security_handler(request: Request, exc: DBAPIError):
        """M52.S01.T017: a write into another company's data is refused by row level security: 403, not a 500."""
        if "row-level security" in str(getattr(exc, "orig", exc)):
            log.warning("Row level security refused a write on %s %s", request.method, request.url.path)
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"error": "forbidden", "code": "wrong_company",
                         "detail": "This record belongs to another company. Switch company to work on it.",
                         "path": request.url.path, "correlation_id": correlation.get_id()},
            )
        if "invalid input syntax for type uuid" in str(getattr(exc, "orig", exc)) or "invalid UUID" in str(getattr(exc, "orig", exc)):
            # M52 gate: many routes take ids as `str`; a malformed id is a client error, never a 500
            return JSONResponse(
                status_code=422,
                content={"error": "unprocessable_entity", "code": "invalid_identifier", "detail": "The identifier in the request is not valid.",
                         "path": request.url.path, "correlation_id": correlation.get_id()},
            )
        return await unhandled_exception_handler(request, exc)

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(request: Request, exc: IntegrityError):
        """Expose known master-reference conflicts without leaking database details."""
        constraint = _constraint_name(exc)
        if constraint == "ck_active_master_reference":
            log.info("Rejected a new reference to an inactive master on %s", request.url.path)
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "error": "conflict",
                    "detail": {
                        "code": "inactive_master_reference",
                        "message": "Inactive master records cannot be selected for new records.",
                    },
                    "path": request.url.path,
                    "correlation_id": correlation.get_id(),
                },
            )
        if constraint == "fk_warehouses_branch_company":
            log.info("Rejected a warehouse/branch company mismatch on %s", request.url.path)
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "error": "conflict",
                    "detail": {
                        "code": "warehouse_branch_company_mismatch",
                        "message": "The selected branch does not belong to the selected company.",
                    },
                    "path": request.url.path,
                    "correlation_id": correlation.get_id(),
                },
            )
        if (_constraint_name(exc, "sqlstate") or _constraint_name(exc, "pgcode")) == "23503":
            # foreign_key_violation: an id in the request points at a record that does not exist (M44.S01.T014)
            log.info("Rejected a reference to a missing record on %s (%s)", request.url.path, constraint)
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                content={
                    "error": "validation_error",
                    "detail": "A referenced record does not exist, or the record is still used by other records.",
                    "path": request.url.path,
                    "correlation_id": correlation.get_id(),
                },
            )
        if "row-level security" in str(getattr(exc, "orig", exc)):
            return await row_security_handler(request, exc)
        return await unhandled_exception_handler(request, exc)


def _constraint_name(exc: BaseException, attr: str = "constraint_name") -> str | None:
    """Find the database constraint (or another driver attribute, e.g. sqlstate) through SQLAlchemy and driver wrappers."""
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        name = getattr(current, attr, None)
        if name:
            return str(name)
        for attribute in ("orig", "__cause__", "__context__"):
            nested = getattr(current, attribute, None)
            if isinstance(nested, BaseException):
                pending.append(nested)
    return None


def _error_code(detail, status_code: int) -> str:
    """A dict detail keeps its own code; a string detail becomes a stable slug ("Not authenticated" -> not_authenticated)."""
    if isinstance(detail, dict):
        own = detail.get("code") or detail.get("error")
        if isinstance(own, str) and own:
            return own[:80]
    if isinstance(detail, str) and len(detail) <= 80:        # a long message is dynamic prose: generic status code instead
        static = re.sub(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|([\x27\x22`]).*?\1|\d+', ' ', detail.lower())   # no ids/quoted values/numbers
        slug = re.sub(r"[^a-z]+", "_", static).strip("_")
        if slug:
            return slug
    return _status_label(status_code)


def _status_label(code: int) -> str:
    labels = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        405: "method_not_allowed",
        409: "conflict",
        422: "unprocessable_entity",
        429: "rate_limit_exceeded",
        500: "internal_server_error",
        503: "service_unavailable",
    }
    return labels.get(code, f"http_error_{code}")
