"""M52 G03: an SMTP failure does not lose or fake a message. The outbox keeps it QUEUED with a growing back-off, delivers it once
the server answers again, and gives up as FAILED after MAX_ATTEMPTS (never SENT). DB part needs M52_DB=1 (disposable PostgreSQL).
The SMTP call is replaced by a local stand-in that fails on demand: no mail leaves the machine. Synthetic POVU data only."""
import os
import smtplib
import uuid
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest.mark.asyncio
async def test_smtp_failure_backs_off_retries_delivers_and_gives_up(monkeypatch):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal, engine
    from app.services import crm_outbound_service as outbound
    from app.services import email_sender

    s = uuid.uuid4().hex[:8]
    recovers, never = f"recovers-{s}@povu-demo.example.com", f"never-{s}@povu-demo.example.com"
    calls, server_up = [], {"ok": False}

    def fake_send(to, subject, body, headers=None, **kw):
        calls.append(to)
        if to == never or not server_up["ok"]:
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        return f"<m52-{len(calls)}@povu-demo.example.com>"

    monkeypatch.setattr(email_sender, "send_email", fake_send)
    monkeypatch.setattr(settings, "CRM_OUTBOUND_EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "SMTP_HOST", "127.0.0.1")
    try:
        async with AsyncSessionLocal() as db:
            a = await outbound.queue(db, to_email=recovers, subject="Confirm your POVU updates", body="x", purpose="CONSENT", dedupe_key=f"g03:{s}:a")
            b = await outbound.queue(db, to_email=never, subject="Confirm your POVU updates", body="x", purpose="CONSENT", dedupe_key=f"g03:{s}:b")
            await db.commit()
            t0 = datetime.now(timezone.utc)                                           # both messages are due now

            await outbound.deliver_due(db, now=t0)                                    # attempt 1: the server is down
            await db.refresh(a); await db.refresh(b)
            assert (a.status, a.attempts, a.sent_at) == ("QUEUED", 1, None) and a.status_reason == "SMTPServerDisconnected"
            assert a.next_attempt_at == t0 + timedelta(minutes=5)                     # back-off, not an immediate resend

            n = len(calls)
            await outbound.deliver_due(db, now=t0 + timedelta(minutes=1))             # not due yet: nothing is sent
            assert len(calls) == n

            server_up["ok"] = True
            counts = await outbound.deliver_due(db, now=t0 + timedelta(minutes=6))    # attempt 2: the server is back
            await db.refresh(a); await db.refresh(b)
            assert (a.status, a.attempts) == ("SENT", 2) and a.sent_at and a.provider_message_id and a.status_reason is None
            assert counts["sent"] == 1 and calls.count(recovers) == 2                 # delivered exactly once after one failure
            assert (b.status, b.attempts) == ("QUEUED", 2) and b.next_attempt_at == t0 + timedelta(minutes=6) + timedelta(minutes=10)

            counts = await outbound.deliver_due(db, now=t0 + timedelta(minutes=30))   # attempt 3 for the dead address: give up
            await db.refresh(b)
            assert (b.status, b.attempts, b.sent_at) == ("FAILED", outbound.MAX_ATTEMPTS, None) and counts["failed"] == 1
            n = len(calls)
            await outbound.deliver_due(db, now=t0 + timedelta(hours=5))               # a FAILED message is never retried on its own
            assert len(calls) == n and calls.count(never) == outbound.MAX_ATTEMPTS
    finally:
        await engine.dispose()
