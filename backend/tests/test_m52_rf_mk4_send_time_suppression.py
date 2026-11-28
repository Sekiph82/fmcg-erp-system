"""M52 RF MK-4: bounced and complained recipients are suppressed AT SEND TIME (DB part needs M52_DB=1).

test_m36_outbound_consent_db covers only "unsubscribed after queuing". Here mail is queued while every address is still subscribed,
THEN one address hard-bounces (mailbox delivery report) and one complains (provider feedback event), and only after that the outbox
delivers: the two are suppressed with their reason and never reach the relay, for sequence, campaign and one-to-one mail alike;
a payment document (INVOICE) is still stopped by BOUNCED / COMPLAINED but not by a marketing unsubscribe; a later "subscribe" form
cannot lift a bounce or a complaint, and a second delivery tick sends nothing twice. The relay is an in-process stub.
Synthetic POVU data only.
"""
from __future__ import annotations

import os
from uuid import uuid4

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


def _dsn(rcpt: str, original_id: str) -> bytes:
    return ("From: MAILER-DAEMON@mx.example\nTo: sales@povu.example\nSubject: Undelivered Mail Returned to Sender\n"
            f"Message-ID: <dsn-{uuid4().hex[:8]}@mx.example>\nMIME-Version: 1.0\n"
            'Content-Type: multipart/report; report-type=delivery-status; boundary="B1"\n\n'
            "--B1\nContent-Type: text/plain\n\nDelivery failed permanently.\n"
            "--B1\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; mx.example\n\n"
            f"Final-Recipient: rfc822; {rcpt}\nAction: failed\nStatus: 5.1.1\n\n"
            f"--B1\nContent-Type: message/rfc822\n\nMessage-ID: {original_id}\nFrom: sales@povu.example\nTo: {rcpt}\nSubject: Hello\n\nbody\n--B1--\n"
            ).encode()


@pytest.mark.asyncio
async def test_bounced_and_complained_are_suppressed_when_the_outbox_delivers(monkeypatch):
    from sqlalchemy import select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.crm import CRMOutboundMessage
    from app.services import crm_outbound_service as outbound
    from app.services import deliverability_service as dv
    from app.services import email_mailbox_service as mbx
    import app.services.email_sender as sender

    s = uuid4().hex[:8]
    relayed = []

    def fake_send(to_email, subject, body, headers=None, html=None):
        relayed.append((to_email, subject))
        return f"<pm-{len(relayed)}-{s}@povu.example>"

    monkeypatch.setattr(sender, "send_email", fake_send)
    for k, v in (("CRM_OUTBOUND_EMAIL_ENABLED", True), ("SMTP_HOST", "127.0.0.1"), ("CRM_CONTACT_EMAIL_CAP_PER_WEEK", 0)):
        monkeypatch.setattr(settings, k, v)

    who = {k: f"{k}-{s}@example.com" for k in ("fine", "bounce", "complain", "quit")}
    async with AsyncSessionLocal() as db:
        for k, addr in who.items():
            await outbound.record_consent(db, addr, "SUBSCRIBED", "form:test", "ok")
        await db.commit()

        # first mail to the two who will fail was SENT earlier; its message ids are what the reports name
        prior = {}
        for k in ("bounce", "complain"):
            m = await outbound.queue(db, to_email=who[k], subject="Earlier POVU AllClean offer", body="x", purpose="CAMPAIGN",
                                     dedupe_key=f"mk4:{s}:{k}:earlier")
            m.status, m.provider_message_id = "SENT", f"<earlier-{k}-{s}@povu.example>"
            prior[k] = m.provider_message_id
        # everything below is queued while all four addresses are still subscribed
        q = {}
        for k in who:
            for purpose in ("SEQUENCE", "CAMPAIGN", "MANUAL"):
                q[(k, purpose)] = await outbound.queue(db, to_email=who[k], subject=f"POVU AllClean 1 L {purpose.lower()}", body="x",
                                                       purpose=purpose, dedupe_key=f"mk4:{s}:{k}:{purpose}")
        for k in ("bounce", "complain", "quit"):
            q[(k, "INVOICE")] = await outbound.queue(db, to_email=who[k], subject="Invoice INV-POVU-001", body="pay", purpose="INVOICE",
                                                      dedupe_key=f"mk4:{s}:{k}:INVOICE")
        await db.commit()
        assert all(m.status == "QUEUED" for m in q.values())

        # now the world changes: a hard bounce (delivery report), a complaint (provider event), an unsubscribe
        await mbx._apply_bounces(db, mbx.parse(_dsn(who["bounce"], prior["bounce"])))
        applied = await dv.apply(db, "generic", [{"event_id": f"c-{s}", "kind": "COMPLAINED", "email": who["complain"],
                                                  "message_id": prior["complain"]}])
        assert applied["applied"] == 1
        await outbound.record_consent(db, who["quit"], "UNSUBSCRIBED", "unsubscribe-link")
        await db.commit()
        assert (await outbound.consent_for(db, who["bounce"])).status == "BOUNCED"
        assert (await outbound.consent_for(db, who["complain"])).status == "COMPLAINED"
        # a later "subscribe" form cannot lift a bounce or a complaint
        assert (await outbound.record_consent(db, who["bounce"], "SUBSCRIBED", "form:web")).status == "BOUNCED"
        assert (await outbound.record_consent(db, who["complain"], "SUBSCRIBED", "form:web")).status == "COMPLAINED"
        await db.commit()

        result = await outbound.deliver_due(db)
        assert result["sent"] >= 4 and result["suppressed"] >= 11
    async with AsyncSessionLocal() as db:
        rows = {k: await db.get(CRMOutboundMessage, m.id) for k, m in q.items()}

    def state(k, purpose):
        return rows[(k, purpose)].status, rows[(k, purpose)].status_reason

    for purpose in ("SEQUENCE", "CAMPAIGN", "MANUAL", "INVOICE"):
        assert state("bounce", purpose) == ("SUPPRESSED", "address is bounced")
        assert state("complain", purpose) == ("SUPPRESSED", "address is complained")
    for purpose in ("SEQUENCE", "CAMPAIGN", "MANUAL"):
        assert state("quit", purpose) == ("SUPPRESSED", "address is unsubscribed")
        assert state("fine", purpose)[0] == "SENT"
    assert state("quit", "INVOICE")[0] == "SENT"                          # a payment document is not marketing

    sent_to = sorted(to for to, _ in relayed if f"-{s}@" in to)
    assert sent_to == sorted([who["fine"]] * 3 + [who["quit"]])           # nothing at all reached a bounced or complained address
    assert not any(who["bounce"] == to or who["complain"] == to for to, _ in relayed)

    async with AsyncSessionLocal() as db:
        await outbound.deliver_due(db)                                    # a second tick repeats nothing
        assert sorted(to for to, _ in relayed if f"-{s}@" in to) == sent_to
        stored = (await db.execute(select(CRMOutboundMessage.status).where(CRMOutboundMessage.dedupe_key.like(f"mk4:{s}:bounce:%")))).scalars().all()
        assert set(stored) == {"SENT", "SUPPRESSED"}                      # the earlier SENT mail stays history, the rest suppressed
