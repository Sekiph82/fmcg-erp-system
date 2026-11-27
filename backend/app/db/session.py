from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.core.config import settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")

_engine_kwargs: dict = {
    "echo": False,
    "future": True,
}

if not _is_sqlite:
    _engine_kwargs.update(
        pool_size=settings.DATABASE_POOL_SIZE,
        max_overflow=settings.DATABASE_MAX_OVERFLOW,
        pool_recycle=settings.DATABASE_POOL_RECYCLE_SECONDS,
        pool_timeout=settings.DATABASE_POOL_TIMEOUT_SECONDS,
        pool_pre_ping=settings.DATABASE_POOL_PRE_PING,
    )

engine = create_async_engine(settings.DATABASE_URL, **_engine_kwargs)

# M52.S01.T017: every transaction starts with the active company (row level security). See app/core/tenant_context.py.
from app.core import tenant_context as _tenant_context   # noqa: E402
_tenant_context.install_engine_hooks(engine)
_tenant_context.install_pin_listener()

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
    autocommit=False,
)


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def get_auth_db() -> AsyncSession:
    """Provide an isolated session for authentication reads.

    Authentication must not commit or roll back the endpoint's business
    transaction. A separate session also lets endpoints open an explicit
    transaction after user and permission data have been loaded.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
