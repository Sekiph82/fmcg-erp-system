"""M60 G7 (FormuLab chain, ERP side) DB test kit: disposable PostgreSQL (ECO_DB=1), app as a NON-superuser role (RLS on).
Helper only (not a test file). Synthetic POVU data. Applies migrations newer than the gate template (`alembic upgrade head`)."""
import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

RUN = os.environ.get("ECO_DB") == "1"
DB = pytest.mark.skipif(not RUN, reason="requires the task-owned disposable PostgreSQL (ECO_DB=1)")
ROLE, ROLE_PW = "m60g7_app", "m60g7app"
if RUN:
    SUPER_URL = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = SUPER_URL.replace("postgres@", f"{ROLE}:{ROLE_PW}@", 1)   # before any app import
MODULES = ("quality", "qms", "inventory", "shelf_life", "procurement", "production", "products", "materials", "recipe", "bom",
           "marketing", "sales", "documents", "regulatory", "warehouse", "wms", "logistics", "ecosystem", "integrations", "ai",
           "campaigns", "social_media", "brand_spend", "npd", "planning", "mrp")
BACKEND = Path(__file__).resolve().parents[1]


async def _setup():
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL": SUPER_URL})
    assert r.returncode == 0, (r.stderr or r.stdout)[-1500:]
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        await c.execute(text(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                             f"CREATE ROLE {ROLE} LOGIN PASSWORD '{ROLE_PW}' NOSUPERUSER NOBYPASSRLS; END IF; END $$"))
        for g in ("GRANT USAGE ON SCHEMA public TO {r}", "GRANT ALL ON ALL TABLES IN SCHEMA public TO {r}",
                  "GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {r}", "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {r}"):
            await c.execute(text(g.format(r=ROLE)))
        from app.db import tenancy as T
        await c.run_sync(lambda b: T.revoke_app_role_writes(b, ROLE))
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db import tenancy as T
    from app.db.base import Base
    from app.models.company import Company, UserCompanyAccess
    from app.models.user import User
    T.install_orm_defaults(Base.metadata)
    s = uuid.uuid4().hex[:6]
    async with AsyncSession(eng, expire_on_commit=False) as db:
        A = (await db.execute(select(Company).order_by(Company.is_default.desc()).limit(1))).scalar_one()
        from app.models.role import Permission, Role
        perms = []
        for mod in MODULES:
            for act in ("view", "create", "edit", "approve", "delete", "export", "release", "complete", "execute", "hold", "dispose", "report", "manage", "close", "cancel"):
                p = (await db.execute(select(Permission).where(Permission.code == f"{mod}.{act}"))).scalar_one_or_none()
                perms.append(p or Permission(code=f"{mod}.{act}", name=f"{mod}.{act}", module=mod, action=act))
        role = Role(name=f"m60-g7-{s}", description="synthetic", permissions=perms)
        db.add(role)
        users = {}
        for key in ("qa", "qc", "buyer"):
            u = User(email=f"m60-{key}-{s}@example.com", username=f"m60{key}{s}", full_name=f"POVU {key.upper()}",
                     hashed_password=hash_password(uuid.uuid4().hex), is_active=True, roles=[role])
            db.add(u)
            users[key] = u
        await db.flush()
        for u in users.values():
            db.add(UserCompanyAccess(user_id=u.id, company_id=A.id, is_default=True))
        await db.commit()
        w = {"s": s, "A": A.id, **{k: u.id for k, u in users.items()}}
    await eng.dispose()
    return w


@pytest.fixture(scope="module")
def world():
    if not RUN:
        pytest.skip("ECO_DB not set")
    return asyncio.run(_setup())


@pytest.fixture(autouse=True)
async def _env():
    yield
    if RUN:
        from app.db.session import engine
        await engine.dispose()


def client(user_id):
    from app.core.config import settings
    from app.core.security import create_access_token
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://m60g7.test",
                             headers={"Origin": "http://localhost:3000"},
                             cookies={settings.AUTH_COOKIE_NAME: create_access_token(user_id, session_version=0)})


async def sql(q, **kw):
    eng = create_async_engine(SUPER_URL)
    async with eng.begin() as c:
        res = await c.execute(text(q), kw)
        r = res.all() if res.returns_rows else []
    await eng.dispose()
    return r


def company_db(company_id):
    """Async context manager: an app-role session scoped to `company_id` (what the worker sees per company)."""
    import contextlib

    from app.core.tenant_context import company_context
    from app.db.session import AsyncSessionLocal

    @contextlib.asynccontextmanager
    async def _cm():
        with company_context(company_id):
            async with AsyncSessionLocal() as db:
                yield db
    return _cm()
