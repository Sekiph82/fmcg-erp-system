"""M58.S01.T001 attendance gate API (mounted at /attendance-gate). See app.services.attendance_gate_service.

Employee (any signed-in employee, own data only): POST /me/location, GET /me.
Reader (hr.attendance_scan): GET /terminals/active, POST /terminals/pair (the gate device types HR's code), POST /scan.
HR: pairing code / unpair a reader's device (hr.edit), M58.S01.T002 owner 2026-12-21.
HR: sites and terminals (hr.view / hr.edit), exceptions (hr.edit to request, hr.approve to decide, second person),
report (hr.view), fill a draft timesheet from gate punches (hr.edit). No public route writes attendance.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db, require_permission
from app.models.attendance_gate import AttendanceException, AttendancePunch, AttendanceSite, AttendanceTerminal
from app.services import attendance_gate_service as svc

router = APIRouter()
VIEW = Depends(require_permission("hr", "view"))
EDIT = Depends(require_permission("hr", "edit"))
APPROVE = Depends(require_permission("hr", "approve"))
SCAN = Depends(require_permission("hr", "attendance_scan"))


async def _get(db: AsyncSession, model, oid):
    o = await db.get(model, oid)
    if o is None:
        raise HTTPException(404, "Not Found")
    return o


# ── the employee ─────────────────────────────────────────────────────────────

class LocationIn(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    accuracy_m: float = Field(..., gt=0, le=100000)
    fix_at: datetime


async def _me(db: AsyncSession, user):
    from app.api.v1.endpoints.business_cards import _my_card
    from app.models.hr import EmployeeStatus
    from app.services.business_card_service import is_live

    emp, card = await _my_card(db, user)
    if not is_live(card, emp) or emp.status not in (EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE):
        raise HTTPException(403, "Your card is not valid for attendance. Please contact HR.")
    return emp


@router.post("/me/location")
async def my_location(body: LocationIn, request: Request, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.core import rate_limit as rl

    emp = await _me(db, user)
    out = await svc.record_location(db, emp, body.lat, body.lng, body.accuracy_m, body.fix_at, rl.client_ip(request))
    await db.commit()
    return out


@router.get("/me")
async def my_attendance(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    emp = await _me(db, user)
    zone = await svc.default_zone(db)
    since = datetime.now(zone).date() - timedelta(days=14)
    days = sorted({p.work_date for p in (await db.execute(select(AttendancePunch).where(
        AttendancePunch.employee_id == emp.id, AttendancePunch.work_date >= since))).scalars()}, reverse=True)
    await db.commit()   # the card may have been created on first use
    return {"notice": svc.NOTICE, "days": [svc._public(await svc.day_summary(db, emp.id, d, zone)) for d in days]}


# ── sites and terminals ──────────────────────────────────────────────────────

class SiteIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    radius_m: int = Field(150, ge=10, le=5000)
    max_accuracy_m: int = Field(100, ge=5, le=1000)
    timezone: str = Field("Africa/Nairobi", max_length=60)
    is_active: bool = True
    trusted_networks: Optional[str] = Field(None, max_length=500)   # e.g. the site Wi-Fi's public address/CIDR


class TerminalIn(BaseModel):
    site_id: uuid.UUID
    name: str = Field(..., min_length=1, max_length=120)
    direction: Literal["IN", "OUT"]
    is_active: bool = True


@router.get("/sites", dependencies=[VIEW])
async def list_sites(db: AsyncSession = Depends(get_db)):
    return [svc.site_out(s) for s in (await db.execute(select(AttendanceSite).order_by(AttendanceSite.name))).scalars()]


@router.post("/sites", dependencies=[EDIT])
async def save_site(body: SiteIn, site_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db)):
    s = await _get(db, AttendanceSite, site_id) if site_id else AttendanceSite()
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    svc.tz(s)
    svc.parse_networks(s.trusted_networks)
    s.trusted_networks = (s.trusted_networks or "").strip() or None
    db.add(s)
    await db.commit()
    return svc.site_out(s)


@router.get("/terminals", dependencies=[VIEW])
async def list_terminals(db: AsyncSession = Depends(get_db)):
    return [svc.terminal_out(t) for t in (await db.execute(select(AttendanceTerminal).order_by(AttendanceTerminal.name))).scalars()]


@router.get("/terminals/active", dependencies=[SCAN])
async def active_terminals(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(AttendanceTerminal, AttendanceSite).join(AttendanceSite).where(
        AttendanceTerminal.is_active.is_(True), AttendanceSite.is_active.is_(True)).order_by(AttendanceTerminal.name))).all()
    return [{**svc.terminal_out(t), "site": s.name} for t, s in rows]


@router.post("/terminals", dependencies=[EDIT])
async def save_terminal(body: TerminalIn, terminal_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db)):
    await _get(db, AttendanceSite, body.site_id)
    t = await _get(db, AttendanceTerminal, terminal_id) if terminal_id else AttendanceTerminal()
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    db.add(t)
    await db.commit()
    return svc.terminal_out(t)


@router.post("/terminals/{terminal_id}/pairing", dependencies=[EDIT])
async def pairing_code(terminal_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    out = await svc.start_pairing(db, await _get(db, AttendanceTerminal, terminal_id), user)
    await db.commit()
    return out


@router.post("/terminals/{terminal_id}/unpair", dependencies=[EDIT])
async def unpair(terminal_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    out = await svc.unpair_device(db, await _get(db, AttendanceTerminal, terminal_id), user)
    await db.commit()
    return out


# ── the reader ───────────────────────────────────────────────────────────────

class PairIn(BaseModel):
    code: str = Field(..., min_length=8, max_length=20)
    device_label: str = Field(..., min_length=1, max_length=120)


@router.post("/terminals/pair")
async def pair(body: PairIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user), _=SCAN):
    out = await svc.pair_device(db, body.code, body.device_label, user)
    await db.commit()
    return out


class ScanIn(BaseModel):
    terminal_id: uuid.UUID
    code: str = Field(..., max_length=2000)
    request_id: Optional[str] = Field(None, max_length=80)
    device_key: Optional[str] = Field(None, max_length=100)   # from pairing; required once the reader is paired


@router.post("/scan")
async def scan(body: ScanIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user), _=SCAN):
    try:
        out = await svc.scan(db, body.terminal_id, body.code, body.request_id, user, body.device_key)
    except HTTPException:
        await db.rollback()
        raise
    await db.commit()
    return out


# ── exceptions ───────────────────────────────────────────────────────────────

class ExceptionIn(BaseModel):
    kind: Literal["ADD", "VOID"]
    employee_id: uuid.UUID
    reason: str = Field(..., min_length=5, max_length=1000)
    site_id: Optional[uuid.UUID] = None
    direction: Optional[Literal["IN", "OUT"]] = None
    punched_at: Optional[datetime] = None
    punch_id: Optional[uuid.UUID] = None


@router.get("/exceptions", dependencies=[VIEW])
async def list_exceptions(status: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    q = select(AttendanceException).order_by(AttendanceException.created_at.desc()).limit(500)
    if status:
        q = q.where(AttendanceException.status == status)
    return [svc.exception_out(x) for x in (await db.execute(q)).scalars()]


@router.post("/exceptions", dependencies=[EDIT])
async def request_exception(body: ExceptionIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    x = await svc.request_exception(db, user, **body.model_dump())
    await db.commit()
    return svc.exception_out(x)


@router.post("/exceptions/{xid}/{decision}", dependencies=[APPROVE])
async def decide_exception(xid: uuid.UUID, decision: Literal["approve", "reject"], db: AsyncSession = Depends(get_db),
                           user=Depends(get_current_user)):
    x = await db.get(AttendanceException, xid, with_for_update=True)
    if x is None:
        raise HTTPException(404, "Not Found")
    x = await svc.decide_exception(db, x, user, decision == "approve")
    await db.commit()
    return svc.exception_out(x)


# ── report and timesheets ────────────────────────────────────────────────────

@router.get("/report", dependencies=[VIEW])
async def report(start: date, end: date, employee_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db)):
    if end < start or (end - start).days > 62:
        raise HTTPException(422, "Choose a period of at most 62 days")
    return await svc.report(db, start, end, employee_id)


@router.get("/punches", dependencies=[VIEW])
async def punches(employee_id: uuid.UUID, start: date, end: date = Query(...), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(AttendancePunch).where(
        AttendancePunch.employee_id == employee_id, AttendancePunch.work_date >= start, AttendancePunch.work_date <= end)
        .order_by(AttendancePunch.punched_at))).scalars()
    return [{"id": str(p.id), "direction": p.direction, "punched_at": p.punched_at.isoformat(), "work_date": p.work_date.isoformat(),
             "source": p.source, "voided": p.voided_at is not None, "accuracy_m": float(p.accuracy_m) if p.accuracy_m else None,
             "distance_m": float(p.distance_m) if p.distance_m else None} for p in rows]


@router.post("/timesheets/{timesheet_id}/fill", dependencies=[EDIT])
async def fill_timesheet(timesheet_id: uuid.UUID, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from app.models.timesheets import TimesheetHeader

    ts = await db.get(TimesheetHeader, timesheet_id, with_for_update=True)
    if ts is None:
        raise HTTPException(404, "Not Found")
    n = await svc.fill_timesheet(db, ts, user)
    await db.commit()
    return {"lines_added": n}
