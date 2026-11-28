"""M52 RF MK-1: one campaign followed through send -> open / click -> bounce / complaint, asserting the campaign metrics
(DB part needs M52_DB=1; the mail relay is an in-process stub, the provider feedback goes through the real deliverability code).

Audience: four customers of one segment (three subscribed, one unsubscribed).
  expand -> 3 queued + 1 suppressed; deliver -> 3 SENT (tracked: text + HTML with signed links and a pixel);
  opens / clicks: a person opens and clicks (counted), a second person only opens, a privacy proxy "opens" (kept, flagged machine,
  not counted), a repeat from the same connection within a minute is not counted twice, a forged token records nothing;
  provider feedback: a permanent bounce and a complaint for two recipients suppress them, a forged report (unknown message) changes
  nothing; the confirmed order of one recipient counts once as a conversion;
  a follow-up campaign to the same segment then reaches only the one address that is still good.
Metrics asserted: outbox status counts, per-sender sent/tracked/opened/clicked/machine-only/rates, per-message human and machine
opens and clicks, feedback events by kind, conversions. Synthetic POVU data only.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")

LINK = "https://shop.povu.example/allclean-1l"


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_campaign_send_open_click_bounce_metrics(monkeypatch):
    from sqlalchemy import func, select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company
    from app.models.crm import CRMEmailCampaign, CRMEmailEvent, CRMOutboundMessage, MailFeedbackEvent
    from app.models.marketing import CRMProfile, CustomerSegment, SegmentType
    from app.models.sales import Customer, CustomerChannel, SalesOrder, SOStatus
    from app.services import crm_campaign_service as campaigns
    from app.services import crm_engagement_service as engagement
    from app.services import crm_outbound_service as outbound
    from app.services import deliverability_service as dv
    import app.services.email_sender as sender

    s = uuid4().hex[:8]
    relayed = []

    def fake_send(to_email, subject, body, headers=None, html=None):
        relayed.append({"to": to_email, "html": html, "headers": headers or {}})
        return f"<pm-{len(relayed)}-{s}@povu.example>"

    monkeypatch.setattr(sender, "send_email", fake_send)
    for k, v in (("CRM_OUTBOUND_EMAIL_ENABLED", True), ("SMTP_HOST", "127.0.0.1"), ("CRM_EMAIL_TRACKING_ENABLED", True),
                 ("CRM_CONTACT_EMAIL_CAP_PER_WEEK", 0)):
        monkeypatch.setattr(settings, k, v)

    keys = ("good", "opener", "bouncer", "quitter")
    mail = {k: f"{k}-{s}@example.com" for k in keys}
    async with AsyncSessionLocal() as db:
        co = Company(name=f"POVU Ltd {s}", short_code=f"P{s}")
        seg = CustomerSegment(segment_name=f"Kiosks {s}", segment_type=list(SegmentType)[0])
        db.add_all([co, seg])
        await db.flush()
        cust = {}
        for k in keys:
            c = Customer(code=f"C-{k}-{s}", name=f"{k.title()} Kiosk", contact_person=k.title(), email=mail[k],
                         channel=CustomerChannel.RETAIL, currency="KES", company_id=co.id)
            db.add(c)
            await db.flush()
            db.add(CRMProfile(customer_id=c.id, segment_id=seg.id))
            cust[k] = c
            await outbound.record_consent(db, mail[k], "UNSUBSCRIBED" if k == "quitter" else "SUBSCRIBED",
                                          "unsubscribe-link" if k == "quitter" else "form:test", "ok")
        camp = CRMEmailCampaign(name=f"POVU AllClean launch {s}", subject="New POVU AllClean 1 L for {company_name}",
                                body=f"Hi {{contact_name}}, see {LINK}", segment_id=seg.id, company_id=co.id, status="SCHEDULED",
                                scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1), track_engagement=True)
        db.add(camp)
        await db.commit()
        camp_id, camp_name, co_id, cust_ids = camp.id, camp.name, co.id, {k: v.id for k, v in cust.items()}

    # ---- send --------------------------------------------------------------------------------------------------------
    async with AsyncSessionLocal() as db:
        assert await campaigns.expand_due(db) >= 4
        camp = await db.get(CRMEmailCampaign, camp_id)
        assert camp.status == "QUEUED" and camp.audience_size == 4
        before = await campaigns.stats(db, camp)
        assert before["by_status"] == {"QUEUED": 3, "SUPPRESSED": 1}
        await outbound.deliver_due(db)
        camp = await db.get(CRMEmailCampaign, camp_id)
        st = await campaigns.stats(db, camp)
        assert st["by_status"] == {"SENT": 3, "SUPPRESSED": 1} and st["converted_customers"] == 0
        msgs = {m.to_email: m for m in (await db.execute(select(CRMOutboundMessage).where(
            CRMOutboundMessage.dedupe_key.like(f"camp:{camp_id}:%")))).scalars()}
        assert msgs[mail["quitter"]].status == "SUPPRESSED" and msgs[mail["quitter"]].status_reason == "address is unsubscribed"
        assert all(msgs[mail[k]].status == "SENT" and msgs[mail[k]].track_engagement and msgs[mail[k]].tracked_links == [LINK]
                   for k in ("good", "opener", "bouncer"))
        sent_to = {r["to"] for r in relayed}
        assert mail["quitter"] not in sent_to and {mail[k] for k in ("good", "opener", "bouncer")} <= sent_to
        html = next(r["html"] for r in relayed if r["to"] == mail["good"])
        assert "/public/t/o/" in html and "/public/t/c/" in html and f'href="{LINK}"' not in html          # tracked link, pixel
        ids = {k: msgs[mail[k]].id for k in ("good", "opener", "bouncer")}
        provider_ids = {k: msgs[mail[k]].provider_message_id for k in ("good", "opener", "bouncer")}
        for m in msgs.values():                                              # time passes: opens after 10 s count as a person's
            if m.status == "SENT":
                m.sent_at = datetime.now(timezone.utc) - timedelta(hours=1)
        await db.commit()

    # ---- open / click ------------------------------------------------------------------------------------------------
    person_ua, proxy_ua = "Mozilla/5.0 (Linux; Android 14) Chrome/126", "Mozilla/5.0 GoogleImageProxy"
    async with AsyncSessionLocal() as db:
        t_open = lambda k: engagement.token(ids[k], 0)
        assert await engagement.record(db, t_open("good"), "OPEN", person_ua, "ip-good") is None
        assert await engagement.record(db, t_open("good"), "OPEN", person_ua, "ip-good") is None        # repeat within a minute
        assert await engagement.record(db, engagement.token(ids["good"], 1), "CLICK", person_ua, "ip-good") == LINK
        await engagement.record(db, t_open("opener"), "OPEN", person_ua, "ip-opener")
        await engagement.record(db, t_open("bouncer"), "OPEN", proxy_ua, "ip-proxy")                    # a privacy proxy
        assert await engagement.record(db, t_open("good")[:-3] + "xyz", "OPEN", person_ua, "ip-x") is None   # forged token
        assert await engagement.record(db, engagement.token(ids["good"], 9), "CLICK", person_ua, "ip-y") is None  # link we never sent
        await db.commit()
        ev = (await db.execute(select(CRMEmailEvent.message_id, CRMEmailEvent.kind, CRMEmailEvent.is_machine))).all()
        mine = [e for e in ev if e[0] in set(ids.values())]
        assert sorted((str(k), m) for _, k, m in mine) == [("CLICK", False), ("OPEN", False), ("OPEN", False), ("OPEN", True)]

        report = await engagement.analytics(db, since=datetime.now(timezone.utc) - timedelta(days=1), created_by=f"campaign:{camp_name}"[:100])
        rep = report["senders"][0]
        assert (rep["sent"], rep["tracked"], rep["opened"], rep["clicked"], rep["machine_only"]) == (3, 3, 2, 1, 1)
        assert rep["open_rate"] == round(2 / 3, 3) and rep["click_rate"] == round(1 / 3, 3)
        per = {m["to"]: m for m in report["messages"]}
        assert (per[mail["good"]]["human_opens"], per[mail["good"]]["clicks"]) == (1, 1)
        assert (per[mail["opener"]]["human_opens"], per[mail["opener"]]["clicks"]) == (1, 0)
        assert (per[mail["bouncer"]]["human_opens"], per[mail["bouncer"]]["machine_opens"]) == (0, 1)

    # ---- bounce and complaint ----------------------------------------------------------------------------------------
    async with AsyncSessionLocal() as db:
        res = await dv.apply(db, "generic", [
            {"event_id": f"b-{s}", "kind": "BOUNCED", "email": mail["bouncer"], "message_id": provider_ids["bouncer"]},
            {"event_id": f"c-{s}", "kind": "COMPLAINED", "email": mail["opener"], "message_id": provider_ids["opener"]},
            {"event_id": f"f-{s}", "kind": "BOUNCED", "email": mail["good"], "message_id": f"<never-sent-{s}@povu.example>"},    # forged
            {"event_id": f"w-{s}", "kind": "BOUNCED", "email": mail["good"], "message_id": provider_ids["bouncer"]}])              # wrong recipient
        await db.commit()
        assert res == {"applied": 2, "ignored": 2, "duplicate": 0}
        assert (await dv.apply(db, "generic", [{"event_id": f"b-{s}", "kind": "BOUNCED", "email": mail["bouncer"],
                                                "message_id": provider_ids["bouncer"]}]))["duplicate"] == 1        # provider retry
        await db.commit()
        by_kind = dict((await db.execute(select(MailFeedbackEvent.kind, func.count()).where(
            MailFeedbackEvent.outbound_id.in_(list(ids.values())), MailFeedbackEvent.applied.is_(True)).group_by(MailFeedbackEvent.kind))).all())
        assert by_kind == {"BOUNCED": 1, "COMPLAINED": 1}
        assert (await outbound.consent_for(db, mail["bouncer"])).status == "BOUNCED"
        assert (await outbound.consent_for(db, mail["opener"])).status == "COMPLAINED"
        assert (await outbound.consent_for(db, mail["good"])).status == "SUBSCRIBED"
        bounced = await db.get(CRMOutboundMessage, ids["bouncer"])
        assert bounced.status == "SENT" and bounced.status_reason == "bounced reported by generic"          # the send is history

        # a confirmed order of the good recipient after the send counts once as a conversion
        db.add(SalesOrder(order_no=f"SO-MK1-{s}", customer_id=cust_ids["good"], company_id=co_id, status=SOStatus.CONFIRMED,
                          order_date=date.today(), requested_delivery_date=date.today()))
        await db.commit()
        camp = await db.get(CRMEmailCampaign, camp_id)
        final = await campaigns.stats(db, camp)
        assert final["by_status"] == {"SENT": 3, "SUPPRESSED": 1} and final["converted_customers"] == 1

    # ---- the follow-up campaign reaches only the address that is still good -------------------------------------------
    async with AsyncSessionLocal() as db:
        follow = CRMEmailCampaign(name=f"POVU AllClean follow-up {s}", subject="Still interested?", body="Hi {contact_name}",
                                  segment_id=camp.segment_id, company_id=co_id, status="SCHEDULED",
                                  scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        db.add(follow)
        await db.commit()
        await campaigns.expand_due(db)
        rows = {m.to_email: m for m in (await db.execute(select(CRMOutboundMessage).where(
            CRMOutboundMessage.dedupe_key.like(f"camp:{follow.id}:%")))).scalars()}
        assert rows[mail["good"]].status == "QUEUED"
        assert (rows[mail["bouncer"]].status, rows[mail["bouncer"]].status_reason) == ("SUPPRESSED", "address is bounced")
        assert (rows[mail["opener"]].status, rows[mail["opener"]].status_reason) == ("SUPPRESSED", "address is complained")
        assert (rows[mail["quitter"]].status, rows[mail["quitter"]].status_reason) == ("SUPPRESSED", "address is unsubscribed")
