"""M52 RF MK-2 (WhatsApp half): WhatsApp sends honour the customer's opt-out (DB part needs M52_DB=1).

SMS is covered in test_m52_rf_mk2_sms_optout.py (sms_opt_outs register, sms_consent gate); notify_customer keeps its
transactional SMS fallback for a customer who opted out of WhatsApp.

Flow on one phone (demo-mode WhatsApp config, synthetic number): no opt-in on record -> business message refused; staff record an
opt-in with proof -> sent; the customer replies STOP -> opted out, acknowledged once (a second STOP is not acknowledged again);
free text, template and trip notices (notify_customer) are all refused; staff cannot override the STOP; the customer's START lifts it.
A Swahili ACHA does the same on another phone.
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


def _phone() -> str:
    return "+2547" + str(int(uuid.uuid4().hex[:8], 16) % 10**8).zfill(8)


@pytest.mark.asyncio
async def test_whatsapp_opt_out_blocks_every_outbound_path(monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import func, select
    from app.api.v1.endpoints import whatsapp as wa
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.whatsapp import WAMessageDirection, WhatsAppConfig, WhatsAppMessage
    from app.schemas.whatsapp import WASendTemplate, WASendText
    from app.services import customer_messaging as cm

    staff = SimpleNamespace(id=None, username="ops", email=None, full_name="Ops")
    phone, other = _phone(), _phone()
    async with AsyncSessionLocal() as db:
        cfg = WhatsAppConfig(display_name=f"POVU demo {uuid.uuid4().hex[:6]}", is_demo_mode=True, is_active=True)
        db.add(cfg)
        await db.commit()
        cfg_id = cfg.id

        async def business_messages() -> int:
            return (await db.execute(select(func.count()).select_from(WhatsAppMessage).where(
                WhatsAppMessage.phone.in_([phone]), WhatsAppMessage.direction == WAMessageDirection.OUTBOUND,
                WhatsAppMessage.linked_module.is_distinct_from("whatsapp_consent")))).scalar_one()

        async def acks(p) -> list[str]:
            return list((await db.execute(select(WhatsAppMessage.body).where(
                WhatsAppMessage.phone == wa.norm_phone(p), WhatsAppMessage.linked_module == "whatsapp_consent"))).scalars())

        text = WASendText(config_id=cfg_id, phone=phone, body="POVU AllClean 1 L is back in stock")

        # 1. nothing on record: a business-initiated message is refused
        assert "no WhatsApp opt-in is recorded" in await wa.send_blocked_reason(db, phone)
        with pytest.raises(HTTPException) as e:
            await wa.send_text(text, db, staff)
        assert e.value.status_code == 422 and await business_messages() == 0

        # 2. staff record the opt-in with proof: allowed
        await wa.record_consent(wa.WAConsentIn(phone=phone, status="OPTED_IN", proof="Ticked WhatsApp box on the POVU order form"), db, staff)
        assert await wa.send_blocked_reason(db, phone) is None
        sent = await wa.send_text(text, db, staff)
        assert str(sent.status.value).upper() == "DELIVERED" and await business_messages() == 1

        # 3. the customer replies STOP: opted out, acknowledged once
        await wa._handle_keywords(db, cfg, phone, " stop ")
        await db.commit()
        assert "opted out" in await wa.send_blocked_reason(db, phone)
        first_ack = await acks(phone)
        assert len(first_ack) == 1 and "no longer receive" in first_ack[0]
        await wa._handle_keywords(db, cfg, phone, "STOP")
        await db.commit()
        assert len(await acks(phone)) == 1                                           # not acknowledged twice

        # every outbound path refuses: free text, template, trip notice (no message is stored or relayed)
        for coro in (wa.send_text(text, db, staff),
                     wa.send_template(WASendTemplate(config_id=cfg_id, phone=phone, template_name="order_update"), db, staff)):
            with pytest.raises(HTTPException) as e:
                await coro
            assert e.value.status_code == 422 and "opted out" in e.value.detail
        assert await business_messages() == 1
        relayed = []

        async def fake_whatsapp(to, body):
            relayed.append(("whatsapp", to))

        async def fake_sms(to, body):
            relayed.append(("sms", to))

        for k, v in (("WHATSAPP_PHONE_NUMBER_ID", "1000000001"), ("WHATSAPP_ACCESS_TOKEN", "sim-token"), ("SMS_PROVIDER", "")):
            monkeypatch.setattr(settings, k, v)
        monkeypatch.setattr(cm, "send_whatsapp", fake_whatsapp)
        monkeypatch.setattr(cm, "send_sms", fake_sms)
        assert await cm.notify_customer(phone, "POVU: your order is on the way") == "opted-out" and relayed == []

        # staff can record an opt-in for somebody else, but never override a customer's STOP
        with pytest.raises(HTTPException) as e:
            await wa.record_consent(wa.WAConsentIn(phone=phone, status="OPTED_IN", proof="phone call"), db, staff)
        assert e.value.status_code == 409 and "opted out" in await wa.send_blocked_reason(db, phone)

        # 4. only the customer's own START lifts it
        await wa._handle_keywords(db, cfg, phone, "START")
        await db.commit()
        assert await wa.send_blocked_reason(db, phone) is None
        await wa.send_text(text, db, staff)
        assert await business_messages() == 2
        assert await cm.notify_customer(phone, "POVU: your order is on the way") == "whatsapp" and relayed == [("whatsapp", phone)]

        # Swahili keyword on another phone
        await wa.record_consent(wa.WAConsentIn(phone=other, status="OPTED_IN", proof="signed form"), db, staff)
        await wa._handle_keywords(db, cfg, other, "ACHA")
        await db.commit()
        assert "opted out" in await wa.send_blocked_reason(db, other)
        assert any(a.startswith("Hutapokea") for a in await acks(other))
