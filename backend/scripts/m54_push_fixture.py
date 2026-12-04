"""M54.S01.T001 labelled local push-gateway fixture (synthetic data only, disposable DB from DATABASE_URL).

  prepare <out.json>   synthetic user + device subscription; the ERP queues and encrypts a push for a business event; the LOCAL
                       fixture gateway (no Google/Apple/Mozilla push service) accepts it and writes what the device would decrypt
  status <delivery id> prints the delivery status recorded in the ERP

The real-browser half (service worker shows it and sends the receipt) is frontend/scripts/capture-m54-push-receipt.mjs.
"""
from __future__ import annotations

import asyncio
import json
import sys
import uuid

import httpx


async def prepare(out: str) -> None:
    from tests.test_m37_s03_t001_web_push_db import _browser, _decrypt
    from app.db.session import AsyncSessionLocal
    from app.models.mobile import WebPushDelivery, WebPushSubscription
    from app.models.user import User
    from app.services import web_push_service as wp
    from sqlalchemy import select

    key, p256dh, auth = _browser()
    got = {}

    def gateway(req: httpx.Request):   # LOCAL fixture standing in for the browser vendor's push service
        got["payload"] = json.loads(_decrypt(req.content, key, auth))
        return httpx.Response(201)

    s = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db, httpx.AsyncClient(transport=httpx.MockTransport(gateway)) as client:
        u = User(email=f"push-e2e-{s}@povu.example", username=f"pushe2e{s}", full_name="Neema Depot", hashed_password="x")
        db.add(u)
        await db.commit()
        db.add(WebPushSubscription(user_id=u.id, endpoint=f"https://push.povu-demo.test/fixture-{s}", p256dh=p256dh, auth=auth))
        await db.commit()
        tag = str(uuid.uuid4())
        await wp.send_to_users(db, [str(u.id)], {"title": "Invoice SYNTH-INV-0042 overdue", "body": "Duka Bora owes KES 18,400",
                                                  "url": "/dashboard/notification-center", "tag": tag}, client=client)
        d = (await db.execute(select(WebPushDelivery).where(WebPushDelivery.tag == tag))).scalar_one()
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"delivery_id": str(d.id), "status": d.status, "payload": got["payload"]}, f)
    print(f"prepared delivery {d.id}: {d.status}")


async def status(delivery_id: str) -> None:
    from app.db.session import AsyncSessionLocal
    from app.models.mobile import WebPushDelivery
    async with AsyncSessionLocal() as db:
        print((await db.get(WebPushDelivery, uuid.UUID(delivery_id))).status)


if __name__ == "__main__":
    asyncio.run(prepare(sys.argv[2]) if sys.argv[1] == "prepare" else status(sys.argv[2]))
