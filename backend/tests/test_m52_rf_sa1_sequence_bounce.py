"""M52 RF SA-1: a sales sequence stops when the address hard-bounces (DB part needs M52_DB=1).

The fourth stop condition next to reply, unsubscribe and won (test_m36_s01_t002_sequences_db): step 1 is sent, the receiving server
returns an RFC 3464 delivery report for it, the mailbox importer turns that into a BOUNCED consent, and the next tick stops the
enrolment with the reason "address is bounced" without queueing step 2. A forged report (message id we never sent) changes
nothing; a clean contact in the same sequence still gets step 2. Synthetic POVU data only.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


def _dsn(rcpt: str, original_id: str, box: str) -> bytes:
    return (
        "From: MAILER-DAEMON@mx.example\n"
        f"To: {box}\n"
        "Subject: Delivery Status Notification (Failure)\n"
        f"Message-ID: <dsn-{uuid4().hex[:8]}@mx.example>\n"
        "MIME-Version: 1.0\n"
        'Content-Type: multipart/report; report-type=delivery-status; boundary="B1"\n'
        "\n"
        "--B1\n"
        "Content-Type: text/plain\n"
        "\n"
        "Delivery to the following recipient failed permanently.\n"
        "--B1\n"
        "Content-Type: message/delivery-status\n"
        "\n"
        "Reporting-MTA: dns; mx.example\n"
        "\n"
        f"Final-Recipient: rfc822; {rcpt}\n"
        "Action: failed\n"
        "Status: 5.1.1\n"
        "Diagnostic-Code: smtp; 550 5.1.1 user unknown\n"
        "\n"
        "--B1\n"
        "Content-Type: message/rfc822\n"
        "\n"
        f"Message-ID: {original_id}\n"
        f"From: {box}\n"
        f"To: {rcpt}\n"
        "Subject: Hello\n"
        "\n"
        "original body\n"
        "--B1--\n"
    ).encode()


@pytest.mark.asyncio
async def test_sequence_stops_on_hard_bounce_and_forged_bounce_changes_nothing():
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.crm import (CRMContactConsent, CRMOutboundMessage, CRMRecord, CRMRecordType, CRMSequence,
                                CRMSequenceEnrollment, CRMSequenceStep)
    from app.services import crm_outbound_service as outbound
    from app.services import crm_sequence_service as seqs
    from app.services import email_mailbox_service as mbx

    s = uuid4().hex[:8]
    now = datetime.now(timezone.utc)
    box = f"sales-{s}@povu.example"
    async with AsyncSessionLocal() as db:
        seq = CRMSequence(name=f"POVU AllClean onboarding {s}")
        db.add(seq)
        await db.flush()
        db.add_all([CRMSequenceStep(sequence_id=seq.id, step_no=1, delay_days=0, subject="Hello {contact_name}", body="POVU AllClean 1 L offer."),
                    CRMSequenceStep(sequence_id=seq.id, step_no=2, delay_days=3, subject="Following up", body="Price list attached.")])
        leads = {}
        for key in ("bouncer", "clean"):
            email = f"{key}-{s}@example.com"
            leads[key] = CRMRecord(record_type=CRMRecordType.LEAD, company_name=f"{key.title()} Duka {s}", contact_person_name=key.title(),
                                   contact_email=email)
            await outbound.record_consent(db, email, "SUBSCRIBED", "form:test", "ok")
        db.add_all(list(leads.values()))
        await db.flush()
        enr = {k: await seqs.enroll(db, seq, r, "tester") for k, r in leads.items()}
        await db.commit()
        enr_ids = {k: v.id for k, v in enr.items()}

    # tick 1: step 1 queued for both; pretend the mail server accepted it and gave each message an id
    async with AsyncSessionLocal() as db:
        first = await seqs.advance(db, now=now + timedelta(minutes=1))
        assert first["queued"] >= 2 and first["errors"] == 0
        sent_ids = {}
        for k, eid in enr_ids.items():
            m = (await db.execute(select(CRMOutboundMessage).where(CRMOutboundMessage.dedupe_key == f"seq:{eid}:1"))).scalar_one()
            m.status, m.provider_message_id, m.sent_at = "SENT", f"<seq-{k}-{s}@povu.example>", now
            sent_ids[k] = m.provider_message_id
        await db.commit()

    # a delivery report naming a message id we never sent must not silence anybody
    async with AsyncSessionLocal() as db:
        forged = mbx.parse(_dsn(f"clean-{s}@example.com", f"<never-sent-{s}@povu.example>", box))
        assert forged.bounces == [(f"clean-{s}@example.com", "5.1.1")]
        await mbx._apply_bounces(db, forged)
        await db.commit()
        row = await outbound.consent_for(db, f"clean-{s}@example.com")
        assert row.status == "SUBSCRIBED"

    # the real report for the bouncer's step 1
    async with AsyncSessionLocal() as db:
        report = mbx.parse(_dsn(f"bouncer-{s}@example.com", sent_ids["bouncer"], box))
        assert report.bounced_message_id == sent_ids["bouncer"]
        await mbx._apply_bounces(db, report)
        await db.commit()
        assert (await outbound.consent_for(db, f"bouncer-{s}@example.com")).status == "BOUNCED"
        step1 = (await db.execute(select(CRMOutboundMessage).where(CRMOutboundMessage.dedupe_key == f"seq:{enr_ids['bouncer']}:1"))).scalar_one()
        assert step1.status_reason == "bounced (5.1.1)"

    # tick 2 (step 2 is due): the bouncer is stopped, nothing queued for them; the clean contact moves on
    async with AsyncSessionLocal() as db:
        result = await seqs.advance(db, now=now + timedelta(days=3, minutes=5))
        assert result["queued"] >= 1 and result["stopped"] >= 1 and result["errors"] == 0
        b = await db.get(CRMSequenceEnrollment, enr_ids["bouncer"])
        c = await db.get(CRMSequenceEnrollment, enr_ids["clean"])
        await db.refresh(b)
        await db.refresh(c)
        assert (b.status, b.stop_reason) == ("STOPPED", "address is bounced") and b.finished_at is not None
        assert c.status == "COMPLETED"
        step2 = (await db.execute(select(CRMOutboundMessage).where(CRMOutboundMessage.dedupe_key == f"seq:{enr_ids['bouncer']}:2"))).scalar_one()
        assert step2.status == "SUPPRESSED" and step2.status_reason == "address is bounced"      # never left the outbox
        clean2 = (await db.execute(select(CRMOutboundMessage).where(CRMOutboundMessage.dedupe_key == f"seq:{enr_ids['clean']}:2"))).scalar_one()
        assert clean2.status == "QUEUED"
        # another tick does not resurrect the stopped enrolment
        await seqs.advance(db, now=now + timedelta(days=10))
        await db.refresh(b)
        assert (b.status, b.stop_reason) == ("STOPPED", "address is bounced")
        assert (await db.execute(select(CRMContactConsent.status).where(CRMContactConsent.email == f"bouncer-{s}@example.com"))).scalar_one() == "BOUNCED"
