"""Active-company context for row-level tenancy (M52.S01.T017). See docs/MULTI_COMPANY.md.

Two ContextVars say which company the current task acts for and whether RLS is bypassed (audited system work only).
`install_engine_hooks` makes every transaction of the app engine start with
`set_config('app.company_id', ..., true)` / `set_config('app.bypass_rls', ..., true)`; both are transaction-local, so a pooled
connection never carries a context into the next borrower. With no context the default company is used (cached), so scripts,
tests and single-company installs behave as before. A multi-company job MUST use `for_each_company`; without it a job only
ever touches the default company.

Public / webhook / callback routes start in `public_scope`: RLS is bypassed for the token or slug lookup, and the first tenant
row the handler loads through the ORM pins the request to THAT row's company (`pin_company`): the company is never taken
from client input.
"""
from __future__ import annotations

import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

current_company_id: ContextVar[Optional[uuid.UUID]] = ContextVar("current_company_id", default=None)
bypass_rls: ContextVar[bool] = ContextVar("bypass_rls", default=False)
pin_pending: ContextVar[bool] = ContextVar("pin_pending", default=False)

_DEFAULT_TTL = 30.0
_default_cache: dict = {"id": None, "at": 0.0}
_DEFAULT_SQL = "SELECT id FROM companies ORDER BY is_default DESC, is_active DESC, created_at, id LIMIT 1"


def invalidate_default_company() -> None:
    _default_cache["at"] = 0.0


def _read_default_company(dbapi_conn) -> Optional[uuid.UUID]:
    """Default company id through the raw DBAPI connection of the transaction that is starting (companies is global)."""
    now = time.monotonic()
    if now - _default_cache["at"] < _DEFAULT_TTL:
        return _default_cache["id"]
    cur = dbapi_conn.cursor()
    try:
        cur.execute("SELECT to_regclass('companies') IS NOT NULL")
        found = None
        if cur.fetchone()[0]:
            cur.execute(_DEFAULT_SQL)
            row = cur.fetchone()
            found = row[0] if row else None
    finally:
        cur.close()
    _default_cache["id"] = uuid.UUID(str(found)) if found else None
    _default_cache["at"] = now
    return _default_cache["id"]


def _reset(t_pin, t_bypass, t_company) -> None:
    try:
        pin_pending.reset(t_pin)
        bypass_rls.reset(t_bypass)
        current_company_id.reset(t_company)
    except ValueError:   # closed from another context (task cancelled while inside `each_company`): nothing left to restore
        pass


@contextmanager
def company_context(company_id: Optional[uuid.UUID], *, bypass: bool = False):
    """Run the enclosed code (new transactions) as `company_id`. Nest freely; the previous context is restored."""
    t1, t2, t3 = current_company_id.set(company_id), bypass_rls.set(bypass), pin_pending.set(False)
    try:
        yield
    finally:
        _reset(t3, t2, t1)


@contextmanager
def system_bypass():
    """Audited system work that must see every company (company discovery, cross-company housekeeping)."""
    t1 = bypass_rls.set(True)
    try:
        yield
    finally:
        bypass_rls.reset(t1)


@contextmanager
def public_scope():
    """Anonymous / token / webhook request: bypass for the first lookup, then pin to the found row's company."""
    t1, t2, t3 = current_company_id.set(None), bypass_rls.set(True), pin_pending.set(True)
    try:
        yield
    finally:
        _reset(t3, t2, t1)


def _on_begin(conn) -> None:
    """Engine `begin` event: stamp the transaction with the active company before any statement runs."""
    dbapi = conn.connection.dbapi_connection
    cid = current_company_id.get()
    if cid is None:
        cid = _read_default_company(dbapi)
    bypass = "on" if bypass_rls.get() else "off"
    cur = dbapi.cursor()
    try:   # a UUID's text form and fixed words only: no injection surface, and no parameter style to depend on
        cur.execute(f"SELECT set_config('app.company_id', '{cid or ''}', true), set_config('app.bypass_rls', '{bypass}', true)")
    finally:
        cur.close()


def install_engine_hooks(engine) -> None:
    """Attach the begin hook to the sync engine behind an AsyncEngine (PostgreSQL only)."""
    from sqlalchemy import event
    sync_engine = getattr(engine, "sync_engine", engine)
    if sync_engine.dialect.name != "postgresql":
        return
    event.listen(sync_engine, "begin", _on_begin)


def pin_company(connection, company_id: uuid.UUID) -> None:
    """Switch the running request (and its open transaction) to `company_id` and end bypass mode."""
    connection.exec_driver_sql(f"SELECT set_config('app.company_id', '{company_id}', true), set_config('app.bypass_rls', 'off', true)")
    current_company_id.set(company_id)
    bypass_rls.set(False)
    pin_pending.set(False)


async def active_company_ids() -> list[uuid.UUID]:
    """Ids of all active companies (default first), read in bypass mode: companies is a global table."""
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    with system_bypass():
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(select(Company.id).where(Company.is_active.is_(True))
                                     .order_by(Company.is_default.desc(), Company.created_at, Company.id))).scalars().all()
    return list(rows)


async def for_each_company(fn: Callable[..., Awaitable], *args, **kwargs) -> dict:
    """Run `fn` once per active company with that company's context. One company failing never stops the others.
    Returns {company_id: result or the exception}."""
    out: dict = {}
    for cid in await active_company_ids():
        with company_context(cid):
            try:
                out[cid] = await fn(*args, **kwargs)
            except Exception as exc:   # noqa: BLE001 - isolate companies from each other
                logger.exception("job failed for company %s", cid)
                out[cid] = exc
    return out


def enter_public_scope() -> None:
    """Start the current request in public scope (the middleware restores the previous context when the request ends)."""
    current_company_id.set(None)
    bypass_rls.set(True)
    pin_pending.set(True)


async def public_scope_dependency() -> None:
    """Router dependency of every public / webhook / callback / external-realm route."""
    enter_public_scope()


class TenantContextMiddleware:
    """Pure ASGI: every request starts without a company or bypass and restores the context afterwards, so a context set while
    serving one request (also under an in-process test client) never leaks into the next."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        t1, t2, t3 = current_company_id.set(None), bypass_rls.set(False), pin_pending.set(False)
        try:
            await self.app(scope, receive, send)
        finally:
            pin_pending.reset(t3)
            bypass_rls.reset(t2)
            current_company_id.reset(t1)


def _pin_on_load(target, context) -> None:
    """ORM `load` event: in public scope the first tenant row a handler loads decides the company of the request."""
    if not pin_pending.get():
        return
    from sqlalchemy import inspect, text
    from app.db.tenancy import is_tenant, q
    table = getattr(target, "__table__", None)
    if table is None or not is_tenant(table.name):
        return
    try:
        mapper = inspect(target).mapper
        pk = mapper.primary_key_from_instance(target)
        if any(v is None for v in pk):
            return
        where = " AND ".join(f"{q(c.name)} = :p{i}" for i, c in enumerate(mapper.primary_key))
        conn = context.session.connection()
        cid = conn.execute(text(f"SELECT company_id FROM {q(table.name)} WHERE {where}"),
                           {f"p{i}": v for i, v in enumerate(pk)}).scalar()
        if cid is not None:
            pin_company(conn, uuid.UUID(str(cid)))
    except Exception:   # noqa: BLE001 - never break a load; the request keeps its bypass/default context
        logger.debug("company pin skipped for %s", getattr(table, "name", "?"), exc_info=True)


def _keep_company_on_update(mapper, connection, target) -> None:
    """company_id is NOT NULL: code that copies an optional "company" field onto a row (None = not given) keeps the row's company."""
    from sqlalchemy import inspect
    state = inspect(target)
    if "company_id" in state.dict and state.dict["company_id"] is None:   # state.dict: never triggers a load
        old = state.attrs.company_id.history.deleted
        if old and old[0] is not None:
            target.company_id = old[0]


def install_pin_listener() -> None:
    from sqlalchemy import event
    from sqlalchemy.orm import Mapper
    from app.db.base import Base
    event.listen(Base, "load", _pin_on_load, propagate=True)
    event.listen(Base, "before_update", _keep_company_on_update, propagate=True)

    def _orm_defaults() -> None:   # all models are imported by the time mappers are first configured
        from app.core.config import settings
        if settings.DATABASE_URL.startswith("postgresql"):
            from app.db.tenancy import install_orm_defaults
            install_orm_defaults(Base.metadata)
    event.listen(Mapper, "before_configured", _orm_defaults)
    _orm_defaults()   # models imported (and even configured) before this module was: cover them too (idempotent)


def warn_if_superuser(sync_connection) -> None:
    """Startup check: a PostgreSQL superuser bypasses row level security even with FORCE (docs/MULTI_COMPANY.md)."""
    row = sync_connection.exec_driver_sql("SELECT rolsuper, current_user FROM pg_roles WHERE rolname = current_user").first()
    if row and row[0]:
        logger.critical("Database role %r is a SUPERUSER: PostgreSQL row level security is NOT enforced, so companies are not "
                        "isolated from each other. Connect the application as a non-superuser role (docs/MULTI_COMPANY.md).", row[1])


async def each_company():
    """`async for _ in each_company():` runs the loop body once per active company with that company's context (the body's
    transactions, in this task, are stamped with it). For loops that cannot be turned into a function for `for_each_company`."""
    try:
        ids = await active_company_ids()
    except Exception:   # noqa: BLE001 - a database blip must not end a lifespan loop: skip this tick, the next one retries
        logger.exception("could not list the active companies; skipping this tick")
        return
    for cid in ids:
        with company_context(cid):
            yield cid
