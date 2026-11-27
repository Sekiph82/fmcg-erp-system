"""Create (or refresh) the application database role and its grants. Idempotent; run as the OWNER before `alembic upgrade head`.

    MIGRATION_DATABASE_URL=postgresql+asyncpg://owner:pw@db/erp  APP_DB_PASSWORD=...  python scripts/ensure_app_role.py

The API must NOT connect as the table owner or any superuser: PostgreSQL row level security (company isolation) does not apply to them.
The role created here is NOSUPERUSER NOBYPASSRLS, owns nothing, and gets data access only (plus default privileges for tables the
owner creates later, e.g. by the next migration). docs/MULTI_COMPANY.md.
"""
import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def main() -> int:
    url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    user = os.environ.get("APP_DB_USER", "erp_app")
    password = os.environ.get("APP_DB_PASSWORD", "")
    if not url or not password:
        print("MIGRATION_DATABASE_URL (the owner) and APP_DB_PASSWORD are required", file=sys.stderr)
        return 2
    eng = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with eng.connect() as c:
        owner = (await c.execute(text("SELECT current_user"))).scalar()
        if owner == user:
            print(f"APP_DB_USER ({user}) is the owner role: the API would bypass row level security", file=sys.stderr)
            return 2
        exists = (await c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": user})).scalar()
        verb = "ALTER" if exists else "CREATE"
        stmt = (await c.execute(text("SELECT format(:t, CAST(:u AS text), CAST(:p AS text))"),
                                {"t": verb + " ROLE %I LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD %L", "u": user, "p": password})).scalar()
        await c.exec_driver_sql(stmt)
        await c.exec_driver_sql((await c.execute(text("SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), CAST(:u AS text))"), {"u": user})).scalar())
        for sql in ("GRANT USAGE ON SCHEMA public TO {u}",
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {u}",
                    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {u}",
                    "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {u}",
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {u}",
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {u}",
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO {u}"):
            ident = (await c.execute(text("SELECT quote_ident(CAST(:u AS text))"), {"u": user})).scalar()
            await c.exec_driver_sql(sql.format(u=ident))
        # M52.S01.T018: the role only READS the resolver allow-list, the tenancy log and the schema version; nobody may create objects in public
        await c.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        for t in ("m52_resolver_keys", "m52_tenancy_log", "alembic_version"):
            if (await c.execute(text("SELECT to_regclass(:t)"), {"t": t})).scalar():   # absent before the first migration (0091 revokes then)
                await c.exec_driver_sql(f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {t} FROM {ident}")
    await eng.dispose()
    print(f"role {user} ready (owner: {owner})")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
