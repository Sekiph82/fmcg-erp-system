"""Cross-company reference audit (M52.S01.T017 remediation M1): rows whose foreign key points at a row of ANOTHER company.

The BEFORE INSERT/UPDATE trigger tr_company_refs (migration 0089) stops new ones on the main business tables; this query finds any that
exist anyway (other tables, legacy data, a trigger that was disabled during a bulk load). It needs a session of the OWNER /
maintenance role (MIGRATION_DATABASE_URL): the application role only ever sees its own company. Run: `python scripts/tenancy_audit.py`.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenancy as T

_FKS = """
SELECT cc.relname AS child, a.attname AS col, pc.relname AS parent
FROM pg_constraint k
JOIN pg_class cc ON cc.oid = k.conrelid
JOIN pg_class pc ON pc.oid = k.confrelid
JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
JOIN pg_attribute pa ON pa.attrelid = k.confrelid AND pa.attnum = k.confkey[1]
WHERE k.contype = 'f' AND array_length(k.conkey, 1) = 1 AND pa.attname = 'id'
  AND cc.relnamespace = current_schema()::regnamespace AND pc.relnamespace = current_schema()::regnamespace
"""


async def cross_company_references(db: AsyncSession, limit_per_fk: int = 5) -> list[dict]:
    found = []
    for child, col, parent in (await db.execute(text(_FKS))).all():
        if not (T.is_tenant(child) and T.is_tenant(parent)):
            continue
        n = (await db.execute(text(f'SELECT count(*) FROM "{child}" c JOIN "{parent}" p ON p.id = c."{col}" WHERE c.company_id <> p.company_id'))).scalar()
        if n:
            sample = (await db.execute(text(f'SELECT c.id FROM "{child}" c JOIN "{parent}" p ON p.id = c."{col}" '
                                            f'WHERE c.company_id <> p.company_id LIMIT {int(limit_per_fk)}'))).scalars().all()
            found.append({"table": child, "column": col, "references": parent, "rows": n, "sample_ids": [str(s) for s in sample]})
    return found
