"""M60.G4 file and channel I/O for the common data sync. Prefix /api/v1/data-sync-io.

  GET  /targets/{target}/template?format=csv|xlsx      empty file with the target's columns (xlsx also has a Guide sheet)
  GET  /targets/{target}/export?format=csv|xlsx        the target's rows (needs the target's view or edit right)
  POST /syncs/{id}/file-import  (multipart file, dry_run, full_snapshot)   CSV / .xlsx / JSON upload with a validation report
  GET  /syncs/{id}/file-export?format=                 the sync's mapped rows as a file
  GET/POST/PATCH/DELETE /channels, POST /channels/{id}/test   Google Sheets / SFTP connections (credential stored encrypted)
  PUT  /syncs/{id}/channel                             bind a sync to a channel (path / sheet range, format)
  POST /syncs/{id}/channel-run?dry_run=                run a channel-bound sync now
  PUT  /employees-gate                                 switch the employee export on/off (HR administrators)
Defining channels and binding syncs is CRM administration (crm.edit_all), like defining a sync; running follows the target's rights.
Every mutation is audited; nothing returns a credential."""
from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.data_sync import _admin, _bust_overview, _may_run, _may_see, _run
from app.core.access_control import has_any_permission
from app.core.deps import get_current_user, get_db
from app.models.data_sync import SyncDefinition
from app.models.m60_channels import SyncChannel
from app.services import data_sync_service as dss
from app.services import m50_sync as m50
from app.services import m60_sync_channels as ch
from app.services import m60_sync_targets as m60
from app.services import pat_service as pats

router = APIRouter()


def _err(e: Exception):
    if isinstance(e, (ch.ChannelError, dss.SyncError)):
        return HTTPException(e.status, str(e))
    return e


def _file(data: bytes, ctype: str, name: str) -> Response:
    return Response(content=data, media_type=ctype, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                             "Cache-Control": "no-store"})


async def _spec(db, target: str):
    if target not in dss.TARGETS:
        raise HTTPException(404, "Unknown target.")
    if dss.TARGETS[target].get("adapter"):
        raise HTTPException(422, "This target depends on a custom setup (object type / link kind); use a sync with options.")
    return dss.TARGETS[target]


def _can_read(u, spec) -> bool:
    return u.is_superuser or has_any_permission(u, (*spec.get("view_perm", ()), *spec["perm"]))


# ── templates and target exports ─────────────────────────────────────────────

@router.get("/targets/{target}/template")
async def template(target: str, format: Literal["csv", "xlsx"] = "xlsx", db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    spec = await _spec(db, target)
    _may_see(user, target)
    return _file(*ch.template_bytes(target, spec, format))


@router.get("/targets/{target}/export")
async def export_target(target: str, format: Literal["csv", "xlsx"] = "xlsx", db: AsyncSession = Depends(get_db),
                        user=Depends(get_current_user)):
    spec = await _spec(db, target)
    if not _can_read(user, spec):
        raise HTTPException(403, f"You may not export {target}.")
    try:
        rows = await m50.export_rows(db, spec, None, {}, user, limit=20000)
    except (dss.SyncError, ch.ChannelError) as e:
        raise _err(e)
    headers, table = ch.target_table(spec, rows)
    pats.audit(db, user, "DATA_SYNC_FILE_EXPORT", "ds_target", target, {"rows": len(table), "format": format})
    await db.commit()
    return _file(*ch.table_bytes(target, headers, table, format))


# ── files bound to a sync ────────────────────────────────────────────────────

async def _sync(db, sid: uuid.UUID) -> SyncDefinition:
    s = await db.get(SyncDefinition, sid)
    if s is None:
        raise HTTPException(404, "Sync not found")
    return s


@router.post("/syncs/{sid}/file-import", dependencies=[Depends(_bust_overview)])
async def file_import(sid: uuid.UUID, file: UploadFile = File(...), dry_run: bool = Form(True), full_snapshot: bool = Form(False),
                      db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    s = await _sync(db, sid)
    if s.direction != "IN":
        raise HTTPException(409, "This is an export sync; it cannot import a file.")
    _may_run(user, s)
    data = await file.read(ch.MAX_FILE_BYTES + 1)
    try:
        headers, rows = ch.parse_file(file.filename or "", data)
        report = ch.header_report(s.mapping, headers)
        if report["missing_columns"]:
            raise HTTPException(422, {"message": "The file lacks columns the sync maps.", **report})
        run = await dss.run_in(db, s, ch.rename_to_sources(rows, s.mapping), dry_run=dry_run, user=user.username, full_snapshot=full_snapshot,
                               actor=user)
    except (dss.SyncError, ch.ChannelError) as e:
        raise _err(e)
    out = {"file_rows": len(rows), **report, "run": _run(run)}
    if dry_run:
        await db.rollback()                    # a dry run never writes, not even its own run record
        return out
    pats.audit(db, user, "DATA_SYNC_FILE_IMPORT", "ds_sync", str(s.id), {"file": (file.filename or "")[:100], "counts": run.counts})
    await db.commit()
    return out


@router.get("/syncs/{sid}/file-export")
async def file_export(sid: uuid.UUID, format: Literal["csv", "xlsx"] = "xlsx", db: AsyncSession = Depends(get_db),
                      user=Depends(get_current_user)):
    s = await _sync(db, sid)
    spec = dss.TARGETS[s.target]
    if not _can_read(user, spec):
        raise HTTPException(403, f"You may not export {s.target}.")
    try:
        rows = await m50.export_rows(db, await m50.spec_for(db, s.target, await m50.options(db, s)), None, await m50.options(db, s), user, limit=20000)
    except (dss.SyncError, ch.ChannelError) as e:
        raise _err(e)
    headers, table = ch.mapped_table(s, rows)
    pats.audit(db, user, "DATA_SYNC_FILE_EXPORT", "ds_sync", str(s.id), {"rows": len(table), "format": format})
    await db.commit()
    return _file(*ch.table_bytes(s.name.replace(" ", "_")[:60], headers, table, format))


# ── channels ─────────────────────────────────────────────────────────────────

class ChannelIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["SHEETS", "SFTP"]
    config: dict = Field(default_factory=dict)
    secret: Optional[dict] = None                  # SHEETS {private_key} | SFTP {password | private_key, passphrase}; write-only
    active: bool = True


class ChannelPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    config: Optional[dict] = None
    secret: Optional[dict] = None
    active: Optional[bool] = None


@router.get("/channels")
async def channels(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    return [ch.out_view(c) for c in (await db.execute(select(SyncChannel).order_by(SyncChannel.name))).scalars()]


@router.post("/channels", status_code=201)
async def create_channel(body: ChannelIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    try:
        c = SyncChannel(name=body.name, kind=body.kind, config=ch.clean_config(body.kind, body.config),
                        secret=ch.secret_json(body.kind, body.secret), active=body.active, created_by=user.username)
    except ch.ChannelError as e:
        raise _err(e)
    if (await db.execute(select(SyncChannel.id).where(SyncChannel.name == body.name))).first():
        raise HTTPException(409, "A channel with this name exists.")
    db.add(c)
    await db.flush()
    pats.audit(db, user, "DATA_SYNC_CHANNEL_CREATED", "ds_channel", str(c.id), {"kind": c.kind, "name": c.name})
    await db.commit()
    return ch.out_view(c)


async def _channel(db, cid) -> SyncChannel:
    c = await db.get(SyncChannel, cid)
    if c is None:
        raise HTTPException(404, "Channel not found")
    return c


@router.patch("/channels/{cid}")
async def update_channel(cid: uuid.UUID, body: ChannelPatch, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = await _channel(db, cid)
    try:
        if body.config is not None:
            c.config = ch.clean_config(c.kind, {**c.config, **body.config})
        if body.secret:
            c.secret = ch.secret_json(c.kind, body.secret)
    except ch.ChannelError as e:
        raise _err(e)
    if body.name:
        c.name = body.name
    if body.active is not None:
        c.active = body.active
    pats.audit(db, user, "DATA_SYNC_CHANNEL_CHANGED", "ds_channel", str(c.id),
               {"changed": [k for k, v in body.model_dump().items() if v not in (None, {})]})
    await db.commit()
    return ch.out_view(c)


@router.delete("/channels/{cid}", status_code=204)
async def delete_channel(cid: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = await _channel(db, cid)
    from app.models.m50_data_sso import SyncOptions
    for o in (await db.execute(select(SyncOptions))).scalars():
        if (o.options or {}).get("channel_id") == str(cid):
            raise HTTPException(409, "A sync still uses this channel; unbind it first.")
    await db.delete(c)
    pats.audit(db, user, "DATA_SYNC_CHANNEL_DELETED", "ds_channel", str(cid), {"name": c.name})
    await db.commit()


@router.post("/channels/{cid}/test")
async def test_channel(cid: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = await _channel(db, cid)
    from datetime import datetime, timezone
    code = None
    try:
        detail = await ch.open_channel(c).ping()
        ok = True
    except ch.ChannelError as e:
        detail, ok, code = str(e), False, e.code
    except Exception as e:               # egress refusal, network error: reported, never a 500 with internals
        detail, ok = f"{type(e).__name__}: {str(e)[:200]}", False
    c.last_test_at, c.last_test_ok, c.last_test_detail = datetime.now(timezone.utc), ok, detail[:500]
    pats.audit(db, user, "DATA_SYNC_CHANNEL_TESTED", "ds_channel", str(c.id), {"ok": ok})
    await db.commit()
    return {"ok": ok, "detail": detail, **({"code": code} if code else {})}


class BindIn(BaseModel):
    channel_id: Optional[uuid.UUID] = None          # null unbinds
    path: Optional[str] = Field(None, max_length=300)           # SHEETS: sheet name/range; SFTP: file pattern (IN) / ignored (OUT)
    format: Literal["csv", "xlsx"] = "csv"
    full_snapshot: bool = False


@router.put("/syncs/{sid}/channel", dependencies=[Depends(_bust_overview)])
async def bind(sid: uuid.UUID, body: BindIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    s = await _sync(db, sid)
    opts = await m50.options(db, s)
    if body.channel_id is None:
        for k in ("channel_id", "path", "format", "full_snapshot"):
            opts.pop(k, None)
    else:
        c = await _channel(db, body.channel_id)
        if s.source_kind != "UPLOAD":
            raise HTTPException(409, "Only file/upload syncs can be bound to a channel.")
        opts.update(channel_id=str(c.id), path=body.path, format=body.format, full_snapshot=body.full_snapshot)
    await m50.set_options(db, s.id, opts)
    pats.audit(db, user, "DATA_SYNC_CHANNEL_BOUND", "ds_sync", str(s.id), {"channel_id": str(body.channel_id) if body.channel_id else None})
    await db.commit()
    return {"sync_id": str(s.id), "channel_id": opts.get("channel_id"), "path": opts.get("path"), "format": opts.get("format")}


@router.post("/syncs/{sid}/channel-run", dependencies=[Depends(_bust_overview)])
async def channel_run(sid: uuid.UUID, dry_run: bool = True, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    s = await _sync(db, sid)
    _may_run(user, s)
    try:
        runs = await ch.run_bound(db, s, dry_run=dry_run, user=user.username, actor=user)
    except (dss.SyncError, ch.ChannelError) as e:
        raise _err(e)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"The channel failed: {type(e).__name__}: {str(e)[:200]}")
    out = [_run(r) for r in runs]
    if dry_run:
        await db.rollback()
        return out
    pats.audit(db, user, "DATA_SYNC_CHANNEL_RUN", "ds_sync", str(s.id), {"runs": len(runs), "counts": [r.counts for r in runs]})
    await db.commit()
    return out


# ── employees gate ───────────────────────────────────────────────────────────

class GateIn(BaseModel):
    enabled: bool


@router.get("/employees-gate")
async def employees_gate(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    if not (user.is_superuser or has_any_permission(user, ("hr.approve", "crm.edit_all"))):
        raise HTTPException(403, "Only HR administrators see this.")
    return {"enabled": await m60.employees_enabled(db)}


@router.put("/employees-gate")
async def set_employees_gate(body: GateIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    if not (user.is_superuser or has_any_permission(user, ("hr.approve",))):
        raise HTTPException(403, "Only HR administrators switch the employee export on or off.")
    await m60.set_employees_enabled(db, body.enabled)
    pats.audit(db, user, "DATA_SYNC_EMPLOYEES_GATE", "ds_target", "employees", {"enabled": body.enabled})
    await db.commit()
    return {"enabled": body.enabled}
