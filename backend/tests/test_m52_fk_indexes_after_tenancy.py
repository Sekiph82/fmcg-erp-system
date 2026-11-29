"""M52 perf: after the multi-company re-keying, a foreign-key column that used to lead a unique key (so_lines.so_id in
(so_id, line_no)) was left without any index that starts with it, so child lookups scanned the whole table. Migration
20261203_0094 adds a plain index for each such column. This test keeps the class closed: at head there must be none left.
DB part needs M52_DB=1 (a disposable database at the current migration head)."""
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")

LEFT = """
    SELECT c.conrelid::regclass::text || '.' || a.attname
    FROM pg_constraint c
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1 AND c.connamespace = 'public'::regnamespace
      AND NOT EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
      AND EXISTS (
            SELECT 1 FROM pg_index i
            JOIN pg_attribute lead ON lead.attrelid = i.indrelid AND lead.attnum = i.indkey[0]
            WHERE i.indrelid = c.conrelid AND i.indisunique AND i.indnatts >= 2
              AND lead.attname = 'company_id' AND i.indkey[1] = c.conkey[1])
    ORDER BY 1
"""


@pytest.mark.asyncio
async def test_no_rekeyed_foreign_key_is_left_without_a_leading_index():
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal, engine
    try:
        async with AsyncSessionLocal() as db:
            left = (await db.execute(text(LEFT))).scalars().all()
            assert left == [], f"{len(left)} foreign keys lost their index to the company re-keying, e.g. {left[:5]}"
            lines = (await db.execute(text("SELECT indexdef FROM pg_indexes WHERE tablename = 'so_lines'"))).scalars().all()
            assert any("(so_id)" in d for d in lines)                       # the case the load test hit
            plan = "\n".join((await db.execute(text(
                "EXPLAIN SELECT sum(ordered_quantity) FROM so_lines WHERE so_id = '00000000-0000-4000-8000-000000000000'"))).scalars().all())
            assert "Seq Scan" not in plan, plan
    finally:
        await engine.dispose()


def test_index_names_fit_the_postgres_limit_and_stay_distinct():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261203_0094_m52_fk_indexes_after_tenancy.py"
    spec = importlib.util.spec_from_file_location("m0094", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    long_a = mod.index_name("m49_audience_sync_members_with_a_very_long_table_name_indeed", "audience_sync_id")
    long_b = mod.index_name("m49_audience_sync_members_with_a_very_long_table_name_indeex", "audience_sync_id")
    assert mod.index_name("so_lines", "so_id") == "ix_m52fk_so_lines_so_id"
    assert len(long_a) <= 63 and len(long_b) <= 63 and long_a != long_b and long_a.startswith("ix_m52fk_")
