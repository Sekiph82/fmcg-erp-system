"""The inbox index is written in batches (M52 walk, 2026-12-13), on a disposable PostgreSQL (M52_DB=1).

Every inbox load re-syncs the conversation index under one lock. The sync wrote one upsert per conversation: with 662
conversations a load took 4.7 s and seven people opening the inbox together waited up to 34 s. Rows now go in one statement
per batch, and an unchanged row is not rewritten. Synthetic POVU data only.
"""
import os
import uuid

import pytest
from sqlalchemy import event, func, select

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable PostgreSQL")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


async def test_sync_writes_hundreds_of_conversations_in_a_few_statements():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.crm import CRMConversation
    from app.models.whatsapp import WAMessageDirection, WhatsAppConfig, WhatsAppMessage
    from app.services import crm_inbox_service as inbox

    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        wa = WhatsAppConfig(display_name=f"POVU WA {s}")
        db.add(wa)
        await db.flush()
        db.add_all([WhatsAppMessage(config_id=wa.id, direction=WAMessageDirection.INBOUND, phone=f"+2547{s}{i:03d}",
                                    contact_name=f"Duka {i:03d}", body="2 cartons POVU AllClean 1L please") for i in range(300)])
        await db.commit()

    upserts = []

    def count(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO CRM_CONVERSATIONS"):
            upserts.append(1)

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        async with AsyncSessionLocal() as db:
            await inbox.sync(db)
            await db.commit()
        first = len(upserts)
        async with AsyncSessionLocal() as db:
            n = (await db.execute(select(func.count()).select_from(CRMConversation).where(
                CRMConversation.channel == "WHATSAPP", CRMConversation.source_ref.like(f"{wa.id}:%")))).scalar_one()
            before = (await db.execute(select(func.max(CRMConversation.updated_at)).where(
                CRMConversation.source_ref.like(f"{wa.id}:%")))).scalar_one()
            await inbox.sync(db)   # nothing changed: no row rewritten
            await db.commit()
            after = (await db.execute(select(func.max(CRMConversation.updated_at)).where(
                CRMConversation.source_ref.like(f"{wa.id}:%")))).scalar_one()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)

    assert n == 300
    assert first <= 4, f"{first} upsert statements for 300+ conversations"
    assert after == before
