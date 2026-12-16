"""M60.G4 accountant package (prefix /api/v1/accountant-export).

  GET  /datasets                                   what a package holds
  GET  /download?date_from&date_to&format&datasets  build and download now            (finance.export)
  GET/POST /jobs, PATCH/DELETE /jobs/{id}           scheduled packages and where they go  (finance.approve)
  POST /jobs/{id}/run?deliver=                      run one now (deliver=false only builds and reports)   (finance.export)
Delivery is by e-mail attachment and/or an SFTP channel. Every download, run and change is audited."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.deps import get_current_user, get_db, require_permission
from app.models.m60_accountant import AccountantExportJob
from app.services import m60_accountant_package as pk
from app.services import pat_service as pats

router = APIRouter()


def _export(u):
    if not (u.is_superuser or has_permission(u, "finance.export")):
        raise HTTPException(403, "You need the finance export right.")


def _admin(u):
    if not (u.is_superuser or has_permission(u, "finance.approve")):
        raise HTTPException(403, "Only finance approvers set up accountant packages.")


def _out(j: AccountantExportJob) -> dict:
    return {"id": str(j.id), "name": j.name, "file_format": j.file_format, "datasets": j.datasets, "period": j.period, "frequency": j.frequency,
            "delivery": j.delivery, "active": j.active, "next_run_at": j.next_run_at.isoformat() if j.next_run_at else None,
            "last_run_at": j.last_run_at.isoformat() if j.last_run_at else None, "last_status": j.last_status, "last_detail": j.last_detail,
            "last_period": j.last_period, "last_files": j.last_files}


@router.get("/datasets", dependencies=[Depends(require_permission("finance", "export"))])
async def datasets(user=Depends(get_current_user)):
    _export(user)
    return {"datasets": pk.DATASET_COLUMNS, "periods": pk.PERIODS, "frequencies": pk.FREQUENCIES, "formats": pk.FORMATS}


@router.get("/download", dependencies=[Depends(require_permission("finance", "export"))])
async def download(date_from: date, date_to: date, format: Literal["xlsx", "zip"] = "xlsx", datasets: Optional[str] = Query(None),
                   db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _export(user)
    try:
        data, ctype, name, summary = await pk.build(db, date_from, date_to, [d for d in (datasets or "").split(",") if d] or None, format)
    except pk.PackageError as e:
        raise HTTPException(e.status, str(e))
    pats.audit(db, user, "ACCOUNTANT_PACKAGE_DOWNLOADED", "accountant_package", name, {"rows": {k: v["rows"] for k, v in summary.items()}})
    await db.commit()
    return Response(content=data, media_type=ctype, headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


class JobIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    file_format: Literal["xlsx", "zip"] = "xlsx"
    datasets: list[str] = Field(default_factory=list)          # empty = all
    period: Literal["previous_month", "previous_week", "yesterday", "month_to_date", "year_to_date"] = "previous_month"
    frequency: Literal["manual", "daily", "weekly", "monthly"] = "monthly"
    delivery: dict = Field(default_factory=dict)               # {"emails": [...], "channel_id": "<sftp channel>"}
    active: bool = True


class JobPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    file_format: Optional[Literal["xlsx", "zip"]] = None
    datasets: Optional[list[str]] = None
    period: Optional[Literal["previous_month", "previous_week", "yesterday", "month_to_date", "year_to_date"]] = None
    frequency: Optional[Literal["manual", "daily", "weekly", "monthly"]] = None
    delivery: Optional[dict] = None
    active: Optional[bool] = None


def _check(datasets_: list[str], delivery: dict) -> dict:
    bad = [d for d in datasets_ if d not in pk.DATASET_COLUMNS]
    if bad:
        raise HTTPException(422, f"Unknown dataset(s): {', '.join(bad)}.")
    try:
        return pk.clean_delivery(delivery)
    except pk.PackageError as e:
        raise HTTPException(e.status, str(e))


async def _channel_ok(db, delivery: dict):
    if delivery.get("channel_id"):
        from app.models.m60_channels import SyncChannel
        c = await db.get(SyncChannel, uuid.UUID(delivery["channel_id"]))
        if c is None or c.kind != "SFTP":
            raise HTTPException(404, "SFTP channel not found.")


@router.get("/jobs", dependencies=[Depends(require_permission("finance", "export"))])
async def jobs(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _export(user)
    return [_out(j) for j in (await db.execute(select(AccountantExportJob).order_by(AccountantExportJob.name))).scalars()]


@router.post("/jobs", status_code=201, dependencies=[Depends(require_permission("finance", "approve"))])
async def create_job(body: JobIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    delivery = _check(body.datasets, body.delivery)
    await _channel_ok(db, delivery)
    if (await db.execute(select(AccountantExportJob.id).where(AccountantExportJob.name == body.name))).first():
        raise HTTPException(409, "A package with this name exists.")
    j = AccountantExportJob(name=body.name, file_format=body.file_format, datasets=body.datasets, period=body.period, frequency=body.frequency,
                            delivery=delivery, active=body.active, next_run_at=pk.next_run(body.frequency), created_by=user.username, last_files=[])
    db.add(j)
    await db.flush()
    pats.audit(db, user, "ACCOUNTANT_JOB_CREATED", "accountant_job", str(j.id), {"name": j.name, "frequency": j.frequency})
    await db.commit()
    return _out(j)


async def _job(db, jid) -> AccountantExportJob:
    j = await db.get(AccountantExportJob, jid)
    if j is None:
        raise HTTPException(404, "Package not found")
    return j


@router.patch("/jobs/{jid}", dependencies=[Depends(require_permission("finance", "approve"))])
async def update_job(jid: uuid.UUID, body: JobPatch, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    j = await _job(db, jid)
    if body.delivery is not None or body.datasets is not None:
        delivery = _check(body.datasets if body.datasets is not None else j.datasets, body.delivery if body.delivery is not None else j.delivery)
        await _channel_ok(db, delivery)
        j.delivery = delivery
    for f in ("name", "file_format", "datasets", "period", "frequency", "active"):
        v = getattr(body, f)
        if v is not None:
            setattr(j, f, v)
    if body.frequency is not None:
        j.next_run_at = pk.next_run(j.frequency)
    pats.audit(db, user, "ACCOUNTANT_JOB_CHANGED", "accountant_job", str(j.id), {"changed": sorted(k for k, v in body.model_dump().items() if v is not None)})
    await db.commit()
    return _out(j)


@router.delete("/jobs/{jid}", status_code=204, dependencies=[Depends(require_permission("finance", "approve"))])
async def delete_job(jid: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    j = await _job(db, jid)
    await db.delete(j)
    pats.audit(db, user, "ACCOUNTANT_JOB_DELETED", "accountant_job", str(jid), {"name": j.name})
    await db.commit()


@router.post("/jobs/{jid}/run", dependencies=[Depends(require_permission("finance", "export"))])
async def run_job(jid: uuid.UUID, deliver: bool = True, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    _export(user)
    j = await _job(db, jid)
    res = await pk.run_job(db, j, deliver_now=deliver)
    pats.audit(db, user, "ACCOUNTANT_JOB_RUN", "accountant_job", str(j.id), {"status": res["status"], "period": res["period"], "delivered": j.last_files})
    await db.commit()
    return res
