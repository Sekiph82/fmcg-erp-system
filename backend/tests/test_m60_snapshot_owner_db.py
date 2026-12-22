"""Re-score 28: a sync snapshot belongs to the service account that took it (needs ECO_DB=1).

Tenancy already keeps a snapshot inside its company; inside one company, another service account (PackLab beside FormuLab) gets
404 for a snapshot it did not take, on its pages and on POST .../complete, so it cannot be handed that snapshot's as_of_sequence.
A snapshot without an account (taken before 20270202_0400) stays open to the company's accounts. Mock IdP, synthetic POVU data."""
from uuid import UUID

import httpx
import pytest

from tests.m60_g2_support import DB, mock_idp, seed  # noqa: F401
from tests.test_m60_g2_feed_db import SNAP
from tests.test_m60_n010_strict_ack_db import _strict


def _client():
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60)


@DB
@pytest.mark.asyncio
async def test_only_the_account_that_took_a_snapshot_reads_and_completes_it():
    from sqlalchemy import update

    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_sync import SyncSnapshot
    owner, other = await seed(scopes=("feed.read",)), await seed(scopes=("feed.read",))
    assert owner["cid"] == other["cid"]                                   # two accounts of one company
    async with _client() as c:
        r = await c.post(SNAP, headers=owner["hdr"])
        assert r.status_code == 201, r.text
        sid = r.json()["snapshot_id"]
        assert (await c.get(f"{SNAP}/{sid}/product", headers=owner["hdr"])).status_code == 200

        r = await c.get(f"{SNAP}/{sid}/product", headers=other["hdr"])
        assert r.status_code == 404 and r.json()["code"] == "not_found", r.text
        r = await c.post(f"{SNAP}/{sid}/complete", headers=other["hdr"])
        assert r.status_code == 404 and r.json()["code"] == "not_found", r.text
        assert await _strict(f"packlab-{other['s']}") is False            # nothing was handed to it

        r = await c.post(f"{SNAP}/{sid}/complete", headers=owner["hdr"])
        assert r.status_code == 200, r.text
        assert await _strict(f"packlab-{owner['s']}") is True

        # a snapshot taken before the account column (NULL) is open to the company's accounts, as before
        r = await c.post(SNAP, headers=owner["hdr"])
        old = r.json()["snapshot_id"]
        async with AsyncSessionLocal() as db:
            await db.execute(update(SyncSnapshot).where(SyncSnapshot.id == UUID(old)).values(service_account_id=None))
            await db.commit()
        assert (await c.get(f"{SNAP}/{old}/product", headers=other["hdr"])).status_code == 200
