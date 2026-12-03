"""M53.S01.T003: ERP accounts and POVU CONNECT (Matrix) accounts without duplicate identities.

One person, one identity: the company identity provider's subject (`sub`). The ERP links it to an ERP user (IdentityLink), and
Synapse keys the CONNECT account to the same subject (OIDC provider CONNECT_IDP_ID, user_external_ids). So the mapping ERP user ->
Matrix ID is looked up, never copied: `matrix_id(sub)` asks Synapse's admin API.

Offboarding: an ERP user who is deactivated (any path: users API, portal, imports) loses CONNECT too. The reconciler finds inactive
users whose links are not yet done, deactivates the CONNECT account (Synapse logs out every device, removes the account from its
rooms, keeps messages; erase=false), and marks the link. It runs on every pass until Synapse confirms, so a Synapse outage delays
offboarding but never skips it. Disabling the person at the identity provider stays with the IdP administrator.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

from sqlalchemy import select

from app.core.config import settings

log = logging.getLogger(__name__)


def configured() -> bool:
    return bool(settings.CONNECT_ADMIN_URL and settings.CONNECT_ADMIN_TOKEN)


async def _admin(method: str, path: str, body: Optional[dict] = None):
    from app.core.provider_http import provider_client
    base = settings.CONNECT_ADMIN_URL.rstrip("/")
    async with provider_client(timeout=15, allow_endpoint=base, allow_plain_http=True) as c:
        return await c.request(method, base + path, json=body, headers={"Authorization": f"Bearer {settings.CONNECT_ADMIN_TOKEN}"})


async def matrix_id(subject: str) -> Optional[str]:
    """The CONNECT (Matrix) account of an identity-provider subject, or None if that person never signed in to CONNECT."""
    r = await _admin("GET", f"/_synapse/admin/v1/auth_providers/{quote(settings.CONNECT_IDP_ID, safe='')}/users/{quote(subject, safe='')}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()["user_id"]


async def deprovision_pending(db) -> list[str]:
    """Deactivate the CONNECT accounts of deactivated ERP users; returns the Matrix IDs done in this pass."""
    from app.models.ecosystem_identity import IdentityLink
    from app.models.user import User
    links = (await db.execute(select(IdentityLink).join(User, User.id == IdentityLink.user_id).where(
        User.is_active.is_(False), IdentityLink.connect_deprovisioned_at.is_(None))
        .with_for_update(of=IdentityLink, skip_locked=True))).scalars().all()   # several workers: each link claimed by one
    done = []
    for link in links:
        mxid = await matrix_id(link.subject)
        if mxid:
            r = await _admin("POST", f"/_synapse/admin/v1/deactivate/{quote(mxid, safe='')}", {"erase": False})
            r.raise_for_status()
            done.append(mxid)
        link.connect_deprovisioned_at = datetime.now(timezone.utc)   # also when there was no CONNECT account to close
        await db.flush()
    return done


async def run_connect_deprovision(interval: float = 60) -> None:
    """Background loop (app.worker): offboarding reconciler. Does nothing until CONNECT_ADMIN_URL/TOKEN are set."""
    from app.db.session import AsyncSessionLocal
    while True:
        if configured():
            try:
                async with AsyncSessionLocal() as db:
                    done = await deprovision_pending(db)
                    await db.commit()
                if done:
                    log.info("CONNECT accounts deactivated for deactivated ERP users: %d", len(done))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("CONNECT offboarding pass failed; retrying next pass")
        await asyncio.sleep(interval)
