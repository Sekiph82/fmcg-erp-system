"""M52 RF MK-2 (SMS half): marketing / campaign SMS honour the customer's opt-out; transactional notices do not (DB part needs M52_DB=1).

Flow on one synthetic phone: marketing send goes out with the STOP footer -> the customer's inbound STOP opts the phone out (a second
STOP is idempotent) -> the marketing send is refused with NO provider call -> notify_customer (transactional, SMS fallback) still
delivers -> the customer's START lifts the opt-out. Another company never sees the row (RLS)."""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio

from app.services import sms_consent as sc

needs_db = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


def test_keywords_and_phone_normalisation_need_no_database():
    assert sc.norm_phone("+254 712-345 678") == "+254712345678" and sc.norm_phone(None) == ""
    assert {"STOP", "UNSUBSCRIBE", "ACHA", "DUR"} <= sc.STOP_WORDS and "START" in sc.START_WORDS and not (sc.STOP_WORDS & sc.START_WORDS)


@pytest_asyncio.fixture
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


def _phone() -> str:
    return "+2547" + str(int(uuid.uuid4().hex[:8], 16) % 10**8).zfill(8)


@needs_db
@pytest.mark.asyncio
async def test_marketing_sms_honours_opt_out_but_transactional_notice_does_not(monkeypatch, _dispose_engine):
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.services import customer_messaging as cm

    sent: list[tuple[str, str]] = []

    async def fake_send_sms(to, body):
        sent.append((to, body))

    monkeypatch.setattr(cm, "send_sms", fake_send_sms)
    monkeypatch.setattr(settings, "SMS_PROVIDER", "africastalking")
    monkeypatch.setattr(settings, "SMS_ACCOUNT_SID", "sandbox")
    monkeypatch.setattr(settings, "SMS_AUTH_TOKEN", "test-token")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "")
    phone = _phone()

    async with AsyncSessionLocal() as db:
        assert await sc.send_marketing_sms(db, phone, "POVU AllClean 1 L: 10% off this week.") == "sent"
        assert sent[-1][0] == phone and sent[-1][1].endswith("Reply STOP to opt out.")      # footer appended

        assert await sc.handle_inbound(db, phone, " stop ") == "OPTED_OUT"
        assert await sc.handle_inbound(db, phone, "STOP") == "OPTED_OUT"                    # idempotent
        assert await sc.handle_inbound(db, phone, "thanks!") is None                        # free text changes nothing
        await db.commit()

        sent.clear()
        assert await sc.is_opted_out(db, phone)
        assert await sc.send_marketing_sms(db, phone, "POVU AllClean 1 L: 10% off this week.") == "opted-out"
        assert sent == []                                                                   # refused BEFORE any provider call

        assert await cm.notify_customer(phone, "Your POVU order is on the way.") == "sms"   # transactional fallback is unaffected
        assert sent == [(phone, "Your POVU order is on the way.")]

        assert await sc.handle_inbound(db, phone, "START") == "OPTED_IN"
        await db.commit()
        assert not await sc.is_opted_out(db, phone)
        assert await sc.send_marketing_sms(db, phone, "POVU AllClean 1 L: 10% off this week.") == "sent"
        assert await sc.send_marketing_sms(db, "", "x") == "no-phone"


@needs_db
@pytest.mark.asyncio
async def test_opt_out_register_is_company_scoped(_dispose_engine):
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        row = (await db.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'sms_opt_outs'"))).one()
        assert tuple(row) == (True, True)                                                   # RLS enabled and forced
        cols = {r[0] for r in (await db.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'sms_opt_outs'")))}
        assert "company_id" in cols
