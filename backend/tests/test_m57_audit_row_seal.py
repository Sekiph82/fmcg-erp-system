"""M57.S01.T010: audit rows are sealed on insert and the integrity check finds edits (DB part needs ECO_DB=1).

Before, row_hash was read by /audit/integrity-check but never written, so the check always reported CLEAN over zero rows.
Now every AuditLog insert stores an HMAC of its content; changing a sealed row in the database (here: raw SQL, as a DB-level
attacker would) or stripping its hash is reported. Synthetic POVU data only.
"""
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

DB = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("ECO_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def test_hash_covers_content_and_is_keyed():
    from datetime import datetime, timezone
    from app.models.audit_log import AuditLog, audit_row_hash

    row = AuditLog(id=uuid4(), event_type="PRICE_CHANGED", actor_email="a@povu.example", module="sales",
                   created_at=datetime(2026, 11, 30, tzinfo=timezone.utc), after_value={"price": 120, "sku": "POVU-DW-500"})
    h = audit_row_hash(row)
    assert len(h) == 64
    row.after_value = {"sku": "POVU-DW-500", "price": 120}          # key order does not matter (JSONB reorders keys)
    assert audit_row_hash(row) == h
    row.after_value = {"price": 12, "sku": "POVU-DW-500"}
    assert audit_row_hash(row) != h


@DB
@pytest.mark.asyncio
async def test_inserted_rows_are_sealed_and_edits_are_reported():
    from sqlalchemy import text
    from app.core.deps import get_current_user
    from app.crud.audit import log_event
    from app.db.session import AsyncSessionLocal
    from app.main import app

    tag = uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM audit_logs"))                 # disposable DB: start from a known set
        rows = [await log_event(db, event_type="PRICE_CHANGED", actor_email=f"m57-{tag}@povu.example", module="sales",
                                target_type="product", target_id=f"POVU-DW-500-{i}", before_value={"price": 100 + i},
                                after_value={"price": 120 + i, "currency": "KES"}) for i in range(3)]
        await db.commit()
        ids = [r.id for r in rows]
        assert all(r.row_hash and len(r.row_hash) == 64 for r in rows)

    admin = SimpleNamespace(id=uuid4(), username="m57audit", email="m57audit@povu.example", full_name="POVU audit", is_superuser=True,
                            is_active=True, access_scopes=[], roles=[])
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = (await c.get("/api/v1/audit/integrity-check")).json()
            assert (r["checked"], r["verified"], r["tampered_count"], r["status"]) == (3, 3, 0, "CLEAN"), r

            async with AsyncSessionLocal() as db:                       # a DB-level edit of a sealed row
                await db.execute(text("UPDATE audit_logs SET after_value = '{\"price\": 1, \"currency\": \"KES\"}'::jsonb WHERE id = :i"),
                                 {"i": ids[0]})
                await db.execute(text("UPDATE audit_logs SET row_hash = NULL WHERE id = :i"), {"i": ids[1]})
                await db.commit()
            r = (await c.get("/api/v1/audit/integrity-check")).json()
            assert r["tampered_count"] == 1 and r["tampered_rows"][0]["id"] == str(ids[0]), r
            assert r["no_hash_count"] == 1 and r["verified"] == 1 and r["status"] == "INTEGRITY_VIOLATION", r
    finally:
        app.dependency_overrides.pop(get_current_user, None)
