"""M53.S01.T003 coexistence: with POVU CONNECT configured the ERP team Messages module is a read-only archive (no DB needed)."""
import uuid
from types import SimpleNamespace

import httpx
import pytest


@pytest.mark.asyncio
async def test_messages_become_a_read_only_archive_while_connect_is_on(monkeypatch):
    from app.core.config import settings
    from app.core.deps import get_current_user
    from app.main import app
    user = SimpleNamespace(id=uuid.uuid4(), username="povu-staff", email="staff@povu-demo.example.com", is_superuser=False,
                           is_active=True, access_scopes=[], roles=[])
    app.dependency_overrides[get_current_user] = lambda: user
    cid = uuid.uuid4()
    writes = [("post", "/api/v1/messaging/channels/", {"name": "POVU depot"}),
              ("post", "/api/v1/messaging/channels/dm", {"target_user_id": str(uuid.uuid4())}),
              ("post", f"/api/v1/messaging/channels/{cid}/join", None),
              ("post", f"/api/v1/messaging/channels/{cid}/messages", {"body": "POVU dish liquid restock"}),
              ("patch", f"/api/v1/messaging/messages/{uuid.uuid4()}", {"body": "edited"})]
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            monkeypatch.setattr(settings, "CONNECT_PUBLIC_URL", "http://localhost:8448/")
            assert (await c.get("/api/v1/messaging/status")).json() == {"read_only": True, "connect_url": "http://localhost:8448/"}
            for method, url, body in writes:
                r = await getattr(c, method)(url, json=body)
                assert r.status_code == 409 and "POVU CONNECT" in r.json()["detail"], (url, r.text)
            monkeypatch.setattr(settings, "CONNECT_PUBLIC_URL", "")     # reversible: blank = the ERP chat takes messages again
            assert (await c.get("/api/v1/messaging/status")).json() == {"read_only": False, "connect_url": None}
    finally:
        app.dependency_overrides.pop(get_current_user, None)
