"""M57.S03.T003 identity administration for FormuLab/PackLab: device registration/revocation, IdP subject links, service accounts.

Devices: a signed-in person registers and revokes their own desktops; a user administrator (users.edit) revokes anyone's.
IdP links and service accounts: user administrators only. Every change is written to the audit log.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user, require_permission
from app.db.session import get_db
from app.models.ecosystem_identity import DEVICE_APPS, IdentityDevice, IdentityLink, ServiceAccount
from app.services.ecosystem_identity import SERVICE_SCOPES, require_step_up

router = APIRouter()
_APP = "^(formulab|packlab)$"


class DeviceIn(BaseModel):
    app: str = Field(pattern=_APP)
    name: str = Field(min_length=1, max_length=120)


class LinkIn(BaseModel):
    user_id: uuid.UUID
    issuer: str = Field(min_length=8, max_length=500)
    subject: str = Field(min_length=1, max_length=255)


class ServiceAccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    client_id: str = Field(min_length=1, max_length=255)
    app: str = Field(pattern=_APP)
    company_id: Optional[uuid.UUID] = None      # default: the administrator's active company
    scopes: List[str] = Field(min_length=1)


class ServiceAccountPatch(BaseModel):
    scopes: Optional[List[str]] = None
    is_active: Optional[bool] = None


def _device_out(d: IdentityDevice) -> dict:
    return {"id": str(d.id), "user_id": str(d.user_id), "app": d.app, "name": d.name, "created_at": d.created_at.isoformat(),
            "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
            "revoked_at": d.revoked_at.isoformat() if d.revoked_at else None}


def _sa_out(s: ServiceAccount) -> dict:
    return {"id": str(s.id), "name": s.name, "client_id": s.client_id, "app": s.app, "company_id": str(s.company_id),
            "scopes": list(s.scopes or []), "is_active": s.is_active}


async def _audit(db, user, event: str, target_type: str, target_id, detail: str) -> None:
    from app.crud import audit as audit_crud
    await audit_crud.log_event(db, event_type=event, actor_id=user.id, actor_email=getattr(user, "email", None),
                               target_type=target_type, target_id=str(target_id), target_name=detail[:255])


@router.post("/devices", status_code=201)
async def register_device(body: DeviceIn, request: Request, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    assert body.app in DEVICE_APPS
    if getattr(getattr(request.state, "bearer", None), "device_bootstrap", False):
        require_step_up(request, user, "identity.device.register")   # first device of a desktop: fresh IdP MFA only
    d = IdentityDevice(user_id=user.id, app=body.app, name=body.name)
    db.add(d)
    await db.flush()
    await _audit(db, user, "IDENTITY_DEVICE_REGISTERED", "identity_device", d.id, f"{body.app}: {body.name}")
    await db.commit()
    await db.refresh(d)
    return _device_out(d)


@router.get("/devices")
async def my_devices(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    rows = (await db.execute(select(IdentityDevice).where(IdentityDevice.user_id == user.id)
                             .order_by(IdentityDevice.created_at.desc()))).scalars().all()
    return [_device_out(d) for d in rows]


@router.get("/service-scopes", dependencies=[Depends(require_permission("users", "view"))])
async def service_scopes():
    """The scopes a service account can hold, with what each allows (staff UI)."""
    return SERVICE_SCOPES


@router.get("/devices/all", dependencies=[Depends(require_permission("users", "view"))])
async def all_devices(db: AsyncSession = Depends(get_db)):
    """Every registered desktop with its owner (user administrators revoke from here)."""
    from app.models.user import User
    rows = (await db.execute(select(IdentityDevice, User.username).join(User, User.id == IdentityDevice.user_id)
                             .order_by(IdentityDevice.created_at.desc()).limit(500))).all()
    return [{**_device_out(d), "username": u} for d, u in rows]


@router.get("/sync-health", dependencies=[Depends(require_permission("users", "view"))])
async def sync_health(db: AsyncSession = Depends(get_db)):
    """M57.S03.T009 FormuLab/PackLab sync health for the active company: feed head and changes not yet numbered, per service
    account its last call, client version, last read sequence and lag, desktop client versions, command outcomes of the last 7
    days, dead letters (commands that failed unexpectedly) and the number of proposals waiting for an ERP decision."""
    from sqlalchemy import text

    from app.models.user import User
    company = (await db.execute(text("SELECT nullif(current_setting('app.company_id', true), '')::uuid"))).scalar()
    p = {"c": company}
    head = (await db.execute(text("SELECT COALESCE(max(sequence), 0) FROM sync_change_events WHERE (CAST(:c AS uuid) IS NULL OR company_id = CAST(:c AS uuid))"), p)).scalar()
    pending = (await db.execute(text("SELECT count(*) FROM sync_change_events WHERE sequence IS NULL AND (CAST(:c AS uuid) IS NULL OR company_id = CAST(:c AS uuid))"), p)).scalar()
    q = select(ServiceAccount).order_by(ServiceAccount.name)
    if company is not None:
        q = q.where(ServiceAccount.company_id == company)
    accounts = [{**_sa_out(s), "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
                 "client_version": s.client_version, "last_feed_sequence": s.last_feed_sequence,
                 "last_feed_at": s.last_feed_at.isoformat() if s.last_feed_at else None,
                 "acked_sequence": s.acked_sequence, "acked_at": s.acked_at.isoformat() if s.acked_at else None,
                 "read_lag": max(int(head) - int(s.last_feed_sequence or 0), 0),
                 "lag": max(int(head) - int(s.acked_sequence or 0), 0)} for s in (await db.execute(q)).scalars().all()]
    devices = [{**_device_out(d), "username": u, "client_version": d.client_version} for d, u in (await db.execute(
        select(IdentityDevice, User.username).join(User, User.id == IdentityDevice.user_id)
        .where(IdentityDevice.revoked_at.is_(None)).order_by(IdentityDevice.last_seen_at.desc().nulls_last()).limit(200))).all()]
    outcomes = dict((await db.execute(text(
        "SELECT status, count(*) FROM sync_commands WHERE received_at > now() - interval '7 days' AND (CAST(:c AS uuid) IS NULL OR company_id = CAST(:c AS uuid)) GROUP BY status"),
        p)).all())
    dead = (await db.execute(text(
        "SELECT id AS command_id, type, received_at, result->'error'->>'message' AS error FROM sync_commands "
        "WHERE status = 'rejected' AND result->'error'->>'code' = 'internal_error' AND (CAST(:c AS uuid) IS NULL OR company_id = CAST(:c AS uuid)) ORDER BY received_at DESC LIMIT 50"),
        p)).mappings().all()
    waiting = (await db.execute(text(
        "SELECT count(*) FROM sync_commands WHERE status = 'pending_approval' AND decision IS NULL AND type NOT LIKE 'stock.%' AND (CAST(:c AS uuid) IS NULL OR company_id = CAST(:c AS uuid))"), p)).scalar()
    return {"head_sequence": int(head), "unnumbered_events": int(pending), "accounts": accounts, "devices": devices,
            "commands_7d": outcomes, "dead_letters": [{**dict(r), "command_id": str(r["command_id"]),
                                                       "received_at": r["received_at"].isoformat()} for r in dead],
            "pending_proposals": int(waiting)}


@router.post("/sync-epoch/bump", dependencies=[Depends(require_permission("users", "edit"))])
async def bump_sync_epoch(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """M60 INT-164: run after a database restore. Every change-feed cursor issued before is then cursor_expired, so FormuLab and
    PackLab take a snapshot and resume from it instead of trusting a position of the lost history."""
    from app.services.ecosystem_feed import bump_epoch
    epoch = await bump_epoch(db, user.username)
    await _audit(db, user, "SYNC_FEED_EPOCH_BUMPED", "sync_feed", epoch, "change-feed epoch bumped (restore)")
    await db.commit()
    return {"epoch": epoch}


@router.get("/links", dependencies=[Depends(require_permission("users", "view"))])
async def list_links(db: AsyncSession = Depends(get_db)):
    from app.models.user import User
    rows = (await db.execute(select(IdentityLink, User.username).join(User, User.id == IdentityLink.user_id)
                             .order_by(User.username).limit(500))).all()
    return [{"id": str(link.id), "user_id": str(link.user_id), "username": u, "issuer": link.issuer, "subject": link.subject}
            for link, u in rows]


@router.post("/devices/{device_id}/revoke")
async def revoke_device(device_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    d = await db.get(IdentityDevice, device_id)
    if d is None or (d.user_id != user.id and not has_permission(user, "users.edit")):
        raise HTTPException(404, detail="Device not found")
    if d.revoked_at is None:
        d.revoked_at, d.revoked_by = datetime.now(timezone.utc), user.id
        await _audit(db, user, "IDENTITY_DEVICE_REVOKED", "identity_device", d.id, f"{d.app}: {d.name}")
        await db.commit()
        await db.refresh(d)
    return _device_out(d)


@router.post("/links", status_code=201, dependencies=[Depends(require_permission("users", "edit"))])
async def link_identity(body: LinkIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    issuer = body.issuer.rstrip("/")
    taken = (await db.execute(select(IdentityLink).where(IdentityLink.issuer == issuer, IdentityLink.subject == body.subject)))
    if taken.scalar_one_or_none() is not None:
        raise HTTPException(409, detail="This identity is already linked to an ERP user.")
    link = IdentityLink(user_id=body.user_id, issuer=issuer, subject=body.subject)
    db.add(link)
    await db.flush()
    await _audit(db, user, "IDENTITY_LINKED", "user", body.user_id, f"{issuer} {body.subject}")
    await db.commit()
    return {"id": str(link.id), "user_id": str(link.user_id), "issuer": issuer, "subject": link.subject}


@router.post("/service-accounts", status_code=201, dependencies=[Depends(require_permission("users", "edit"))])
async def create_service_account(body: ServiceAccountIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    if set(body.scopes) - set(SERVICE_SCOPES):
        raise HTTPException(422, detail="Unknown service-account scope.")
    if (await db.execute(select(ServiceAccount).where(ServiceAccount.client_id == body.client_id))).scalar_one_or_none():
        raise HTTPException(409, detail="A service account for this client already exists.")
    from app.core.tenant_context import current_company_id
    company = body.company_id or current_company_id.get()
    if company is None:
        raise HTTPException(422, detail="Choose the company of the service account.")
    s = ServiceAccount(name=body.name, client_id=body.client_id, app=body.app, company_id=company,
                       scopes=sorted(set(body.scopes)), created_by=user.id)
    db.add(s)
    await db.flush()
    await _audit(db, user, "SERVICE_ACCOUNT_CREATED", "service_account", s.id, f"{body.app} {body.client_id}")
    await db.commit()
    return _sa_out(s)


@router.get("/service-accounts", dependencies=[Depends(require_permission("users", "view"))])
async def list_service_accounts(db: AsyncSession = Depends(get_db)):
    return [_sa_out(s) for s in (await db.execute(select(ServiceAccount).order_by(ServiceAccount.name))).scalars().all()]


@router.patch("/service-accounts/{sa_id}", dependencies=[Depends(require_permission("users", "edit"))])
async def update_service_account(sa_id: uuid.UUID, body: ServiceAccountPatch, db: AsyncSession = Depends(get_db),
                                 user=Depends(get_current_user)):
    s = await db.get(ServiceAccount, sa_id)
    if s is None:
        raise HTTPException(404, detail="Service account not found")
    if body.scopes is not None:
        if not body.scopes or set(body.scopes) - set(SERVICE_SCOPES):
            raise HTTPException(422, detail="Unknown service-account scope.")
        s.scopes = sorted(set(body.scopes))
    if body.is_active is not None:
        s.is_active = body.is_active
    await _audit(db, user, "SERVICE_ACCOUNT_CHANGED", "service_account", s.id, f"active={s.is_active} scopes={s.scopes}")
    await db.commit()
    return _sa_out(s)
