import asyncio, time, uuid, statistics
from datetime import datetime, timedelta, timezone
from sqlalchemy import insert, update, func, select, text

async def main():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.whatsapp import WAMessageDirection, WhatsAppConfig, WhatsAppMessage
    from app.models.crm import CRMInboxSyncState
    from app.services import crm_inbox_service as inbox
    old = datetime.now(timezone.utc) - timedelta(days=1)
    async with AsyncSessionLocal() as db:
        wa = WhatsAppConfig(display_name="POVU WA bench"); db.add(wa); await db.flush()
        rows = [dict(id=uuid.uuid4(), config_id=wa.id, direction=WAMessageDirection.INBOUND if i % 2 else WAMessageDirection.OUTBOUND,
                     phone=f"+2547{i % 2000:08d}", contact_name=f"Duka {i % 2000}", body="POVU AllClean 1L x2",
                     created_at=old, updated_at=old) for i in range(20000)]
        for i in range(0, len(rows), 2000):
            await db.execute(insert(WhatsAppMessage), rows[i:i+2000])
        await db.commit()
        cfg = wa.id
    async def timed(label, n=5, before=None):
        out = []
        for _ in range(n):
            async with AsyncSessionLocal() as db:
                if before: await before(db); await db.commit()
                t = time.perf_counter(); k = await inbox.sync(db); await db.commit(); out.append((time.perf_counter() - t) * 1000)
        print(f"{label}: median {statistics.median(out):.0f} ms (runs {', '.join(f'{x:.0f}' for x in out)}; conversations read {k})")
    async def force_full(db):
        await db.execute(update(CRMInboxSyncState).values(full_at=func.now() - inbox.FULL_EVERY - timedelta(seconds=1)))
    async def one_new(db):
        db.add(WhatsAppMessage(config_id=cfg, direction=WAMessageDirection.INBOUND, phone="+254700000007", contact_name="Duka 7", body="1 more"))
    await timed("full rebuild (first load / every 10 min)", before=force_full)
    await timed("nothing changed")
    await timed("one new message since last load", before=one_new)
    await engine.dispose()
asyncio.run(main())
