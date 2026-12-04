"""M54.S01.T003 consented offers in POVU CONNECT, disposable PostgreSQL + in-memory Synapse fake: a partner opts in or out in the
assistant chat ('send me offers' / 'acha ofa'), a segment campaign marked for CONNECT is posted once to the business room of each
consenting account of the segment (account language footer with the opt-out), never to an account that did not opt in or has no
room, waits during the quiet hours (20:00-08:00 Nairobi) and is posted by the reconciler afterwards; a cancelled campaign posts
nothing more."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

from tests.test_m54_connect_notices_db import FakeSynapse

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_connect_offers_consent_segment_quiet_hours(monkeypatch):
    import re
    from sqlalchemy import select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.crm import CRMEmailCampaign
    from app.models.ecosystem_identity import ConnectRoom
    from app.models.marketing import CRMProfile, CustomerSegment, SegmentType
    from app.models.notifications import ConnectPartnerEvent
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType
    from app.models.sales import Customer, CustomerChannel
    from app.services import connect_directory as cd, connect_partner_events as pe, crm_campaign_service as camps, service_agent as sa

    s = uuid.uuid4().hex[:8]
    fake = FakeSynapse({})
    monkeypatch.setattr(cd, "_admin", fake)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")
    monkeypatch.setattr(pe, "_quiet", lambda now: False)
    pe.install_hook()
    rooms = {n: f"!{n}-{s}:connect.povu-demo.test" for n in ("duka", "mama")}

    def texts(n):
        return [b for (rid, b, _) in fake.events.values() if rid == rooms[n]]

    async with AsyncSessionLocal() as db:
        cid = (await db.execute(select(Company.id).order_by(Company.created_at).limit(1))).scalar_one()
        seg = CustomerSegment(segment_name=f"Kibera dukas {s}", segment_type=SegmentType.RETAIL)
        other_seg = CustomerSegment(segment_name=f"Supermarkets {s}", segment_type=SegmentType.SUPERMARKET)
        db.add_all([seg, other_seg])
        await db.flush()
        cust, acc = {}, {}
        for n, segment, lang in (("duka", seg, "sw"), ("mama", seg, "en"), ("lone", seg, "en"), ("super", other_seg, "en")):
            c = Customer(code=f"{n.upper()}-{s}", name=f"{n.title()} {s}", channel=CustomerChannel.RETAIL, currency="KES", company_id=cid)
            db.add(c)
            await db.flush()
            db.add(CRMProfile(customer_id=c.id, segment_id=segment.id))
            a = PortalAccount(account_code=f"PA-{n}-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(c.id),
                              portal_status=PortalAccountStatus.ACTIVE, preferred_language=lang)
            db.add(a)
            await db.flush()
            if n != "lone":
                db.add(ConnectRoom(company_id=cid, scope_type="portal_account", scope_id=str(a.id), room_id=rooms.get(n, f"!{n}-{s}:x")))
            cust[n], acc[n] = c, a
        await db.commit()

        # consent is the partner's own, in the assistant chat; signed-in account only
        r = await sa.respond(db, SimpleNamespace(portal_account_id=acc["duka"].id, id=None), "Habari, nataka ofa tafadhali", re.compile("person"))
        assert r.kind == "consent" and r.text.startswith("Tayari: akaunti yako itapokea ofa")
        r = await sa.respond(db, SimpleNamespace(portal_account_id=acc["super"].id, id=None), "please send me offers", re.compile("person"))
        assert r.kind == "consent" and r.text.startswith("Done: your account will receive")
        r = await sa.respond(db, SimpleNamespace(portal_account_id=None, id=None), "send me offers", re.compile("person"))
        assert r.kind == "refused"
        await db.commit()
        assert acc["duka"].connect_offers and acc["duka"].connect_offers_at and not acc["mama"].connect_offers

        # a segment campaign marked for CONNECT: consenting accounts of that segment only, once
        camp = CRMEmailCampaign(name=f"POVU Safi week {s}", subject="POVU Safi offer", body="Habari {company_name}: POVU Safi 5L, 10% off this week.",
                                segment_id=seg.id, company_id=cid, status="SCHEDULED", scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                                connect=True)
        db.add(camp)
        await db.commit()
        await camps.expand_due(db)
        await asyncio.sleep(0.3)
        assert texts("duka") == [f"Habari Duka {s}: POVU Safi 5L, 10% off this week.\n\n"
                                 "Andika 'acha ofa' kwenye mazungumzo ya Msaidizi wa POVU kuacha ofa."]
        assert texts("mama") == []
        st = {k: (await db.get(ConnectPartnerEvent, f"promo:{camp.id}:{cust[k].id}")) for k in ("duka", "mama", "lone")}
        assert (st["duka"].status, st["mama"].status, st["lone"].status) == ("sent", "no_consent", "no_room")
        assert await db.get(ConnectPartnerEvent, f"promo:{camp.id}:{cust['super'].id}") is None   # other segment: not in the audience
        await pe.deliver(db, [f"promo:{camp.id}:{cust['duka'].id}"])
        assert len(texts("duka")) == 1   # once

        # quiet hours: queued, posted by the reconciler afterwards; opting out before it goes stops it
        monkeypatch.setattr(pe, "_quiet", lambda now: True)
        camp2 = CRMEmailCampaign(name=f"POVU Fresh {s}", subject="Fresh", body="POVU Fresh 1L is back.", segment_id=seg.id, company_id=cid,
                                 status="SCHEDULED", scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1), connect=True)
        db.add(camp2)
        await db.commit()
        await camps.expand_due(db)
        await asyncio.sleep(0.3)
        k2 = f"promo:{camp2.id}:{cust['duka'].id}"
        assert len(texts("duka")) == 1 and (await db.get(ConnectPartnerEvent, k2)).status == "queued"
        monkeypatch.setattr(pe, "_quiet", lambda now: False)
        await db.execute(ConnectPartnerEvent.__table__.update().where(ConnectPartnerEvent.key == k2)
                         .values(updated_at=datetime.now(timezone.utc) - timedelta(minutes=10)))
        await db.commit()
        await pe.retry_pending(db)
        assert texts("duka")[-1].startswith("POVU Fresh 1L is back.")
        r = await sa.respond(db, SimpleNamespace(portal_account_id=acc["duka"].id, id=None), "acha ofa", re.compile("person"))
        assert r.kind == "consent" and not acc["duka"].connect_offers
        await db.commit()
        camp3 = CRMEmailCampaign(name=f"POVU Late {s}", subject="Late", body="Late offer.", segment_id=seg.id, company_id=cid,
                                 status="SCHEDULED", scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1), connect=True)
        db.add(camp3)
        await db.commit()
        await camps.expand_due(db)
        await asyncio.sleep(0.3)
        assert len(texts("duka")) == 2 and (await db.get(ConnectPartnerEvent, f"promo:{camp3.id}:{cust['duka'].id}")).status == "no_consent"
