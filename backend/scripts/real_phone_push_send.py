"""Real-phone push test helper: sends one Web Push to the subscribed devices of one synthetic persona on a disposable walk
DB through the app's own sender (RFC 8291 encryption, VAPID), straight to the browser's push service (FCM for Chrome,
Apple for Safari). The HTTP client is passed in explicitly: the test stack keeps PROVIDER_EGRESS=local for every other
provider, and only this owner-approved push to the owner's own test phones leaves the laptop. Text stays generic.
    DATABASE_URL=<walk db> PUBLIC_API_URL=<the API origin the phone reaches> python scripts/real_phone_push_send.py <username> <tag>
(PUBLIC_API_URL as the backend has it: the service worker posts its shown/clicked receipt there)
Prints the delivery counts and the push service host as JSON.
"""
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # backend/  (app package)

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db.session import AsyncSessionLocal  # noqa: E402
from app.models.mobile import WebPushSubscription  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.web_push_service import send_to_users  # noqa: E402


async def main(username: str, tag: str) -> int:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == username))).scalars().first()
        if user is None:
            print(json.dumps({"error": f"no user {username}"}))
            return 1
        hosts = sorted({urlsplit(s.endpoint).hostname for s in (await db.execute(
            select(WebPushSubscription).where(WebPushSubscription.user_id == user.id))).scalars()})
        async with httpx.AsyncClient(timeout=20) as client:
            counts = await send_to_users(db, [str(user.id)], {"title": "POVU ERP", "body": "Real-phone push test",
                                                              "url": "/dashboard", "tag": tag}, client=client)
    print(json.dumps({"counts": counts, "push_hosts": hosts}))
    return 0 if counts.get("sent") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1], sys.argv[2])))
