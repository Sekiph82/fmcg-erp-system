"""M58.S01.T001 attendance at a registered gate reader with the existing M42 business-card QR (GitHub issue #3).

The QR is the card's public URL (/kartvizit/<slug>): an identifier anyone can copy, never a secret. A punch is recorded only when
  1. the signed-in employee has just sent one fresh GPS fix inside an active site's geofence (single-use evidence, 2 minutes), and
  2. a signed-in user with hr.attendance_scan scans that card on an active reader of the same site, in the same company.
The scanned text is only parsed against the configured URL pattern; it is never fetched. GPS is supporting evidence, not proof of
identity or presence. Punches are never edited: corrections and GPS-failure / no-phone entries are exceptions approved by a second
person. Each punch updates the existing HR and ESS daily attendance rows; overtime reaches payroll only through an approved timesheet.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.crud.audit import log_event
from app.models.attendance_gate import (AttendanceException, AttendanceLocationCheck, AttendancePunch, AttendanceSite,
                                        AttendanceTerminal)
from app.models.hr import EmployeeShiftAssignment, ShiftTemplate

EVIDENCE_TTL = timedelta(minutes=2)
FIX_MAX_AGE = timedelta(seconds=60)
FIX_MAX_AHEAD = timedelta(seconds=30)
RETENTION_DAYS = 30                 # raw coordinates are deleted after this; punches keep only accuracy and distance
OVERNIGHT_TAIL = timedelta(hours=6)  # a punch this long after an overnight shift's end still belongs to that shift
SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# M58.S01.T002 (owner 2026-12-21): a browser cannot read the phone's mock-location setting, so these are the signs the server can
# check. A flagged check still counts (GPS jumps happen); the reader and HR see the flag and HR decides.
MAX_SPEED_MS = 70.0          # ~250 km/h between two fixes of the same employee
MIN_JUMP_M = 1000.0          # smaller jumps are GPS noise, not travel
MIN_PHONE_ACCURACY_M = 2.0   # phone GPS does not report better than this; mock apps often send 0-1 m
CENTRE_EXACT_M = 0.5         # a fix exactly on the configured site centre was typed, not measured
GPS_FLAGS = ("IMPOSSIBLE_TRAVEL", "REPEATED_POSITION", "SITE_CENTRE_EXACT", "ACCURACY_TOO_GOOD")
NOTICE = ("Your location is read once, only when you press the button, to confirm you are at the site. "
          "It is kept for 30 days and seen only by HR.")


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(a))


def tz(site: AttendanceSite) -> ZoneInfo:
    try:
        return ZoneInfo(site.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(409, "The site's time zone is not valid") from None


def card_slug(code: str) -> str:
    """The slug of a scanned M42 card URL. Only {PUBLIC_APP_URL}/kartvizit/<slug> is accepted; nothing is fetched."""
    s = (code or "").strip()
    base = settings.PUBLIC_APP_URL.rstrip("/") + "/kartvizit/"
    if len(s) > 300 or not s.lower().startswith(base.lower()):
        raise HTTPException(422, "This is not a company business card")
    slug = s[len(base):]
    if not SLUG_RE.fullmatch(slug) or len(slug) > 120:
        raise HTTPException(422, "This is not a company business card")
    return slug


# ── shifts ───────────────────────────────────────────────────────────────────

async def shift_for(db: AsyncSession, employee_id, d: date) -> Optional[ShiftTemplate]:
    return (await db.execute(
        select(ShiftTemplate).join(EmployeeShiftAssignment, EmployeeShiftAssignment.shift_template_id == ShiftTemplate.id)
        .where(EmployeeShiftAssignment.employee_id == employee_id, EmployeeShiftAssignment.effective_from <= d,
               or_(EmployeeShiftAssignment.effective_to.is_(None), EmployeeShiftAssignment.effective_to >= d))
        .order_by(EmployeeShiftAssignment.effective_from.desc()).limit(1))).scalar_one_or_none()


def overnight(sh: Optional[ShiftTemplate]) -> bool:
    return sh is not None and sh.end_time <= sh.start_time


def shift_window(sh: ShiftTemplate, d: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(d, sh.start_time, zone)
    end = datetime.combine(d + timedelta(days=1) if overnight(sh) else d, sh.end_time, zone)
    return start, end


async def work_date_for(db: AsyncSession, employee_id, at: datetime, zone: ZoneInfo) -> date:
    """The shift day a punch belongs to: an early-morning punch after yesterday's overnight shift stays on yesterday."""
    local = at.astimezone(zone)
    prev = local.date() - timedelta(days=1)
    sh = await shift_for(db, employee_id, prev)
    if overnight(sh) and local <= shift_window(sh, prev, zone)[1] + OVERNIGHT_TAIL:
        return prev
    return local.date()


def summarize(punches: list[AttendancePunch], sh: Optional[ShiftTemplate], d: date, zone: ZoneInfo) -> dict:
    """Pair IN -> OUT in time order (repeated pairs are breaks). Late/early/overtime only against an assigned shift."""
    ps = sorted((p for p in punches if p.voided_at is None), key=lambda p: p.punched_at)
    intervals, flags, open_in = [], [], None
    for p in ps:
        if p.direction == "IN":
            if open_in is not None:
                flags.append("DOUBLE_IN")
                continue
            open_in = p.punched_at
        elif open_in is None:
            flags.append("OUT_WITHOUT_IN")
        else:
            intervals.append((open_in, p.punched_at))
            open_in = None
    if open_in is not None:
        flags.append("MISSING_OUT")
    if any(p.gps_flags for p in ps):
        flags.append("GPS_CHECK")   # M58.S01.T002: a punch used a location with signs of faking; HR reviews
    worked = sum((b - a).total_seconds() for a, b in intervals) / 60
    breaks = sum((intervals[i + 1][0] - intervals[i][1]).total_seconds() for i in range(len(intervals) - 1)) / 60
    first_in = next((p.punched_at for p in ps if p.direction == "IN"), None)
    last_out = next((p.punched_at for p in reversed(ps) if p.direction == "OUT"), None)
    late = early = overtime = 0
    if sh is not None:
        start, end = shift_window(sh, d, zone)
        if first_in is not None:
            late = max(0, int((first_in - start).total_seconds() // 60))
        if last_out is not None and open_in is None:
            early = max(0, int((end - last_out).total_seconds() // 60))
        overtime = max(0, int(worked - (end - start).total_seconds() / 60))
    loc = (lambda t: t.astimezone(zone).isoformat(timespec="minutes") if t else None)
    return {"work_date": d.isoformat(), "punches": len(ps), "first_in": loc(first_in), "last_out": loc(last_out),
            "worked_minutes": int(worked), "break_minutes": int(breaks), "late_minutes": late, "early_minutes": early,
            "overtime_candidate_minutes": overtime, "shift": sh.name if sh else None, "flags": flags,
            "_first_in": first_in, "_last_out": last_out}


async def day_punches(db: AsyncSession, employee_id, d: date) -> list[AttendancePunch]:
    return list((await db.execute(select(AttendancePunch).where(
        AttendancePunch.employee_id == employee_id, AttendancePunch.work_date == d))).scalars())


async def punch_zone(db: AsyncSession, punches: list[AttendancePunch], fallback: ZoneInfo) -> ZoneInfo:
    """The time zone of the site where the day was punched (each site has its own); the fallback without punches."""
    return tz(await db.get(AttendanceSite, punches[0].site_id)) if punches else fallback


async def day_summary(db: AsyncSession, employee_id, d: date, zone: ZoneInfo) -> dict:
    ps = await day_punches(db, employee_id, d)
    return summarize(ps, await shift_for(db, employee_id, d), d, await punch_zone(db, ps, zone))


async def reconcile_day(db: AsyncSession, employee_id, d: date, zone: ZoneInfo, actor_id) -> dict:
    """Write the day into the existing HR (hr_attendance) and ESS (ess_attendance_records) rows; leave days are not touched."""
    from app.models.ess import AttendanceStatus as EssStatus
    from app.models.ess import ESSAccount, ESSAttendanceRecord
    from app.models.hr import AttendanceRecord, AttendanceStatus

    sm = await day_summary(db, employee_id, d, zone)
    fi, lo = sm["_first_in"], sm["_last_out"]
    mine = (lambda r: r is not None and (r.notes or "").startswith("gate:"))
    note = (f"gate: {sm['punches']} punches, worked {sm['worked_minutes']} min, breaks {sm['break_minutes']} min, "
            f"late {sm['late_minutes']} min, early {sm['early_minutes']} min" + (f", {' '.join(sm['flags'])}" if sm["flags"] else ""))
    rec = (await db.execute(select(AttendanceRecord).where(AttendanceRecord.employee_id == employee_id,
                                                           AttendanceRecord.attendance_date == d))).scalar_one_or_none()
    if sm["punches"] == 0:                 # e.g. the only punch was voided: the gate's row goes, a manual row stays
        if mine(rec):
            await db.delete(rec)
    elif rec is None or mine(rec):         # a row HR wrote by hand (leave, half day, absent, notes) is never overwritten
        if rec is None:
            rec = AttendanceRecord(employee_id=employee_id, attendance_date=d, status=AttendanceStatus.PRESENT)
            db.add(rec)
        rec.status = AttendanceStatus.LATE if sm["late_minutes"] > 0 else AttendanceStatus.PRESENT
        rec.clock_in = fi.astimezone(zone).time().replace(microsecond=0) if fi else None
        rec.clock_out = lo.astimezone(zone).time().replace(microsecond=0) if lo else None
        rec.notes = note
        rec.recorded_by_id = actor_id
    acc = (await db.execute(select(ESSAccount).where(ESSAccount.hr_employee_id == employee_id))).scalars().first()
    if acc is not None:
        er = (await db.execute(select(ESSAttendanceRecord).where(ESSAttendanceRecord.employee_id == acc.employee_id,
                                                                 ESSAttendanceRecord.attendance_date == d))).scalar_one_or_none()
        if sm["punches"] == 0:
            if mine(er):
                await db.delete(er)
        elif er is None or mine(er):
            if er is None:
                er = ESSAttendanceRecord(employee_id=acc.employee_id, attendance_date=d)
                db.add(er)
            er.check_in = fi.astimezone(zone).replace(tzinfo=None, microsecond=0) if fi else None
            er.check_out = lo.astimezone(zone).replace(tzinfo=None, microsecond=0) if lo else None
            er.hours_worked = Decimal(min(sm["worked_minutes"], 5999)) / 60
            er.late_minutes = sm["late_minutes"]
            er.status = EssStatus.LATE if sm["late_minutes"] > 0 else EssStatus.PRESENT
            er.notes = note
    return sm


# ── employee side: one fresh fix ─────────────────────────────────────────────

def parse_networks(value: Optional[str]) -> list:
    """A site's trusted networks: CIDRs or addresses separated by commas or spaces; 422 on anything else."""
    nets = []
    for tok in re.split(r"[\s,]+", (value or "").strip()):
        if tok:
            try:
                nets.append(ipaddress.ip_network(tok, strict=False))
            except ValueError:
                t = tok[:60]
                raise HTTPException(422, f"Not a network address: {t}")
    return nets


def _from_networks(ip: Optional[str], nets: list) -> bool:
    try:
        addr = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return any(addr.version == n.version and addr in n for n in nets)


async def gps_flags(db: AsyncSession, emp_id, lat: float, lng: float, accuracy_m: float, fix_at: datetime,
                    dist: float) -> list[str]:
    flags = []
    prev = (await db.execute(select(AttendanceLocationCheck).where(AttendanceLocationCheck.employee_id == emp_id)
                             .order_by(AttendanceLocationCheck.fix_at.desc()).limit(1))).scalar_one_or_none()
    if prev is not None:
        jump = haversine_m(float(prev.lat), float(prev.lng), lat, lng)
        secs = max((fix_at - prev.fix_at).total_seconds(), 1.0)
        if jump >= MIN_JUMP_M and jump / secs > MAX_SPEED_MS:
            flags.append("IMPOSSIBLE_TRAVEL")
    same = (await db.execute(select(func.count()).select_from(AttendanceLocationCheck).where(
        AttendanceLocationCheck.employee_id == emp_id, AttendanceLocationCheck.lat == round(lat, 7),
        AttendanceLocationCheck.lng == round(lng, 7)))).scalar()
    if same:
        flags.append("REPEATED_POSITION")
    if dist < CENTRE_EXACT_M:
        flags.append("SITE_CENTRE_EXACT")
    if accuracy_m < MIN_PHONE_ACCURACY_M:
        flags.append("ACCURACY_TOO_GOOD")
    return flags


async def record_location(db: AsyncSession, emp, lat: float, lng: float, accuracy_m: float, fix_at: datetime,
                          client_ip: Optional[str] = None) -> dict:
    now = datetime.now(timezone.utc)
    if fix_at.tzinfo is None:
        raise HTTPException(422, "The location time must include a time zone")
    if fix_at < now - FIX_MAX_AGE or fix_at > now + FIX_MAX_AHEAD:
        raise HTTPException(422, "This location is not fresh. Please try again.")
    sites = list((await db.execute(select(AttendanceSite).where(AttendanceSite.is_active.is_(True)))).scalars())
    near = sorted(((haversine_m(lat, lng, float(s.lat), float(s.lng)), s) for s in sites), key=lambda x: x[0])
    near = [(dist, s) for dist, s in near if dist <= s.radius_m]
    if not near:
        raise HTTPException(422, "You are not at a registered attendance site.")
    dist, site = near[0]
    if accuracy_m > site.max_accuracy_m:
        raise HTTPException(422, "Your location is not accurate enough. Move outdoors or wait a moment, then try again.")
    nets = parse_networks(site.trusted_networks)
    if nets and not _from_networks(client_ip, nets):
        raise HTTPException(422, "Connect your phone to the site Wi-Fi, then verify your location again.")
    await db.execute(text("DELETE FROM attendance_location_checks WHERE created_at < now() - make_interval(days => :d)"),
                     {"d": RETENTION_DAYS})
    last = (await db.execute(select(func.max(AttendanceLocationCheck.fix_at)).where(
        AttendanceLocationCheck.employee_id == emp.id))).scalar()
    if last is not None and fix_at <= last:
        raise HTTPException(422, "This location is not fresh. Please try again.")   # the same fix cannot mint a second check
    flags = await gps_flags(db, emp.id, lat, lng, accuracy_m, fix_at, dist)
    await db.execute(text("DELETE FROM attendance_location_checks WHERE employee_id = :e AND consumed_at IS NULL"), {"e": emp.id})
    ev = AttendanceLocationCheck(employee_id=emp.id, site_id=site.id, lat=lat, lng=lng, accuracy_m=round(accuracy_m, 1),
                                 distance_m=round(dist, 1), fix_at=fix_at, expires_at=func.now() + EVIDENCE_TTL,
                                 flags=",".join(flags) or None)
    db.add(ev)
    await db.flush()
    await db.refresh(ev, attribute_names=["expires_at"])
    return {"site": site.name, "expires_at": ev.expires_at.isoformat(), "seconds": int(EVIDENCE_TTL.total_seconds())}


# ── reader device pairing (M58.S01.T002, owner 2026-12-21) ─────────────────────

PAIRING_TTL = timedelta(minutes=15)
PAIR_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L: read aloud and typed at the gate


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


async def start_pairing(db: AsyncSession, term: AttendanceTerminal, user) -> dict:
    """A one-time code (15 minutes) that pairs the next device to this reader. The current device keeps working until then."""
    code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(8))
    term.pairing_code_hash = _sha(code)
    term.pairing_expires_at = func.now() + PAIRING_TTL
    await db.flush()
    await db.refresh(term, attribute_names=["pairing_expires_at"])
    await log_event(db, event_type="ATTENDANCE_READER_PAIRING_CODE", actor_id=user.id, actor_email=getattr(user, "email", None),
                    module="hr", target_type="attendance_terminal", target_id=str(term.id), target_name=term.name)
    return {"code": f"{code[:4]}-{code[4:]}", "expires_at": term.pairing_expires_at.isoformat()}


async def pair_device(db: AsyncSession, code: str, label: str, user) -> dict:
    """The gate device types the code: it gets the reader's device key (shown once) and any earlier device is replaced."""
    h = _sha(re.sub(r"[\s-]", "", code).upper())
    term = (await db.execute(select(AttendanceTerminal).where(AttendanceTerminal.pairing_code_hash == h,
                                                              AttendanceTerminal.pairing_expires_at > func.now())
                             .with_for_update())).scalar_one_or_none()
    if term is None:
        raise HTTPException(404, "The pairing code is wrong or has expired. Ask HR for a new one.")
    key = secrets.token_urlsafe(32)
    term.device_key_hash, term.device_label, term.device_bound_by = _sha(key), label.strip(), user.id
    term.device_bound_at = func.now()
    term.pairing_code_hash = term.pairing_expires_at = None
    await db.flush()
    await db.refresh(term)
    site = await db.get(AttendanceSite, term.site_id)
    await log_event(db, event_type="ATTENDANCE_READER_PAIRED", actor_id=user.id, actor_email=getattr(user, "email", None),
                    module="hr", target_type="attendance_terminal", target_id=str(term.id), target_name=term.name,
                    details={"device": term.device_label})
    return {"terminal": {**terminal_out(term), "site": site.name if site else None}, "device_key": key}


async def unpair_device(db: AsyncSession, term: AttendanceTerminal, user) -> dict:
    old = term.device_label
    term.device_key_hash = term.device_label = term.device_bound_at = term.device_bound_by = None
    term.pairing_code_hash = term.pairing_expires_at = None
    await db.flush()
    await log_event(db, event_type="ATTENDANCE_READER_UNPAIRED", actor_id=user.id, actor_email=getattr(user, "email", None),
                    module="hr", target_type="attendance_terminal", target_id=str(term.id), target_name=term.name,
                    details={"device": old})
    return terminal_out(term)


def check_device(term: AttendanceTerminal, device_key: Optional[str]) -> None:
    if not term.device_key_hash:
        raise HTTPException(409, "This reader is not paired with a device yet. Ask HR for a pairing code.")
    if not device_key or not hmac.compare_digest(_sha(device_key), term.device_key_hash):
        raise HTTPException(403, "This device is not the registered device for this reader.")


# ── reader side ──────────────────────────────────────────────────────────────

def punch_out(p: AttendancePunch, emp, card, site: AttendanceSite, replay: bool) -> dict:
    zone = tz(site)
    photo = card.photo if card is not None and card.photo and card.photo_consent_at else None
    return {"id": str(p.id), "employee": emp.full_name, "employee_code": emp.employee_code, "photo": photo,
            "direction": p.direction, "punched_at": p.punched_at.astimezone(zone).isoformat(timespec="seconds"),
            "work_date": p.work_date.isoformat(), "site": site.name, "replay": replay,
            "gps_flags": [f for f in (p.gps_flags or "").split(",") if f]}


async def scan(db: AsyncSession, terminal_id, code: str, request_id: Optional[str], user, device_key: Optional[str] = None) -> dict:
    from app.models.hr import Employee, EmployeeBusinessCard, EmployeeStatus
    from app.services.business_card_service import is_live

    term = await db.get(AttendanceTerminal, terminal_id)
    if term is None:
        raise HTTPException(404, "Unknown reader")
    site = await db.get(AttendanceSite, term.site_id)
    if not term.is_active or site is None or not site.is_active:
        raise HTTPException(409, "This reader is switched off")
    check_device(term, device_key)
    if request_id:
        # two copies of the same request (double tap, retry) queue here, so the second one sees the first one's punch
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"gate:{term.id}:{request_id}"})
        p = (await db.execute(select(AttendancePunch).where(AttendancePunch.terminal_id == term.id,
                                                            AttendancePunch.request_id == request_id))).scalar_one_or_none()
        if p is not None:
            emp = await db.get(Employee, p.employee_id)
            card = (await db.execute(select(EmployeeBusinessCard).where(EmployeeBusinessCard.employee_id == emp.id))).scalar_one_or_none()
            return punch_out(p, emp, card, site, True)
    slug = card_slug(code)
    card = (await db.execute(select(EmployeeBusinessCard).where(EmployeeBusinessCard.slug == slug))).scalar_one_or_none()
    emp = await db.get(Employee, card.employee_id) if card is not None else None
    if emp is None:
        raise HTTPException(404, "Unknown card")
    if not is_live(card, emp) or emp.status not in (EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE):
        raise HTTPException(403, "This card is not valid for attendance")
    ev = (await db.execute(text(
        "UPDATE attendance_location_checks SET consumed_at = now() WHERE id = ("
        " SELECT id FROM attendance_location_checks WHERE employee_id = :e AND site_id = :s AND consumed_at IS NULL"
        " AND expires_at > now() ORDER BY created_at DESC LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id, accuracy_m, distance_m, flags"),
        {"e": emp.id, "s": site.id})).first()
    if ev is None:
        raise HTTPException(409, "No fresh location check at this site. Ask the employee to open their card for attendance "
                                 "and allow location, then scan again.")
    now = datetime.now(timezone.utc)
    zone = tz(site)
    p = AttendancePunch(employee_id=emp.id, site_id=site.id, terminal_id=term.id, direction=term.direction, punched_at=now,
                        work_date=await work_date_for(db, emp.id, now, zone), source="READER", evidence_id=ev.id,
                        accuracy_m=ev.accuracy_m, distance_m=ev.distance_m, gps_flags=ev.flags, request_id=request_id,
                        recorded_by=user.id)
    db.add(p)
    term.last_seen_at = now
    await db.flush()
    await reconcile_day(db, emp.id, p.work_date, zone, user.id)
    await log_event(db, event_type="ATTENDANCE_PUNCH", actor_id=user.id, actor_email=getattr(user, "email", None), module="hr",
                    target_type="attendance_punch", target_id=str(p.id), target_name=emp.full_name,
                    details={"direction": p.direction, "terminal": term.name, "site": site.name, "source": "READER",
                             **({"gps_flags": p.gps_flags} if p.gps_flags else {})})
    return punch_out(p, emp, card, site, False)


# ── exceptions (GPS failure, no phone, corrections) ──────────────────────────

async def request_exception(db: AsyncSession, user, *, kind: str, employee_id, reason: str, site_id=None, direction=None,
                            punched_at: Optional[datetime] = None, punch_id=None) -> AttendanceException:
    from app.models.hr import Employee

    emp = await db.get(Employee, employee_id)
    if emp is None:
        raise HTTPException(404, "Unknown employee")
    from app.services.business_card_service import closed
    if kind == "ADD" and closed(emp):
        raise HTTPException(409, "This employee has left; attendance cannot be added")
    if kind == "ADD":
        if site_id is None or direction not in ("IN", "OUT") or punched_at is None or punched_at.tzinfo is None:
            raise HTTPException(422, "A manual punch needs a site, a direction and a time with a time zone")
        if await db.get(AttendanceSite, site_id) is None:
            raise HTTPException(404, "Unknown site")
        if punched_at > datetime.now(timezone.utc) + FIX_MAX_AHEAD:
            raise HTTPException(422, "A punch cannot be in the future")
    else:
        p = await db.get(AttendancePunch, punch_id) if punch_id else None
        if p is None or p.employee_id != employee_id:
            raise HTTPException(404, "Unknown punch")
        if p.voided_at is not None:
            raise HTTPException(409, "This punch is already voided")
    x = AttendanceException(kind=kind, employee_id=employee_id, site_id=site_id, punch_id=punch_id, direction=direction,
                            punched_at=punched_at, reason=reason, status="PENDING", requested_by=user.id)
    db.add(x)
    await db.flush()
    await log_event(db, event_type="ATTENDANCE_EXCEPTION_REQUESTED", actor_id=user.id, module="hr",
                    target_type="attendance_exception", target_id=str(x.id), details={"kind": kind, "reason": reason})
    return x


async def decide_exception(db: AsyncSession, x: AttendanceException, user, approve: bool) -> AttendanceException:
    if x.status != "PENDING":
        raise HTTPException(409, "This exception is already decided")
    from app.models.hr import Employee

    emp = await db.get(Employee, x.employee_id)
    if x.requested_by == user.id or (emp is not None and emp.user_id == user.id):
        raise HTTPException(403, "A second person must approve an attendance exception")
    now = datetime.now(timezone.utc)
    x.status, x.decided_by, x.decided_at = ("APPROVED" if approve else "REJECTED"), user.id, now
    if approve:
        if x.kind == "ADD":
            site = await db.get(AttendanceSite, x.site_id)
            zone = tz(site)
            p = AttendancePunch(employee_id=x.employee_id, site_id=site.id, direction=x.direction, punched_at=x.punched_at,
                                work_date=await work_date_for(db, x.employee_id, x.punched_at, zone), source="EXCEPTION",
                                exception_id=x.id, recorded_by=user.id)
            db.add(p)
        else:
            p = await db.get(AttendancePunch, x.punch_id, with_for_update=True)
            if p.voided_at is not None:
                raise HTTPException(409, "This punch is already voided")
            p.voided_at, p.void_exception_id = now, x.id
            zone = tz(await db.get(AttendanceSite, p.site_id))
        await db.flush()
        await reconcile_day(db, p.employee_id, p.work_date, zone, user.id)
    await log_event(db, event_type="ATTENDANCE_EXCEPTION_" + x.status, actor_id=user.id, module="hr",
                    target_type="attendance_exception", target_id=str(x.id), details={"kind": x.kind})
    return x


# ── reports, own view, timesheets ────────────────────────────────────────────

async def default_zone(db: AsyncSession) -> ZoneInfo:
    s = (await db.execute(select(AttendanceSite).order_by(AttendanceSite.created_at).limit(1))).scalar_one_or_none()
    return tz(s) if s is not None else ZoneInfo("Africa/Nairobi")


def _public(sm: dict) -> dict:
    return {k: v for k, v in sm.items() if not k.startswith("_")}


async def report(db: AsyncSession, start: date, end: date, employee_id=None) -> list[dict]:
    """Per employee and shift day: the worked summary, or ABSENT / LEAVE for an assigned shift day with no punch (report only,
    nothing is deducted)."""
    from app.models.hr import ApprovalStatus, Employee, LeaveRequest

    zone = await default_zone(db)
    q = select(AttendancePunch).where(AttendancePunch.work_date >= start, AttendancePunch.work_date <= end,
                                     AttendancePunch.voided_at.is_(None))
    a = select(EmployeeShiftAssignment.employee_id).where(EmployeeShiftAssignment.effective_from <= end, or_(
        EmployeeShiftAssignment.effective_to.is_(None), EmployeeShiftAssignment.effective_to >= start))
    if employee_id is not None:
        q, a = q.where(AttendancePunch.employee_id == employee_id), a.where(EmployeeShiftAssignment.employee_id == employee_id)
    punches = list((await db.execute(q)).scalars())
    emps = {p.employee_id for p in punches} | set((await db.execute(a)).scalars())
    out = []
    from app.models.hr import EmployeeStatus

    for eid in emps:
        emp = await db.get(Employee, eid)
        current = emp is not None and emp.status in (EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE) and emp.archived_at is None
        leaves = list((await db.execute(select(LeaveRequest).where(
            LeaveRequest.employee_id == eid, LeaveRequest.approval_status == ApprovalStatus.APPROVED,
            LeaveRequest.start_date <= end, LeaveRequest.end_date >= start))).scalars())
        d = start
        while d <= end:
            mine = [p for p in punches if p.employee_id == eid and p.work_date == d]
            sh = await shift_for(db, eid, d)
            row = {"employee_id": str(eid), "employee": emp.full_name if emp else None}
            if mine:
                out.append({**row, **_public(summarize(mine, sh, d, await punch_zone(db, mine, zone))), "status": "WORKED"})
            elif sh is not None and current and shift_window(sh, d, zone)[1] <= datetime.now(zone):
                on_leave = any(lv.start_date <= d <= lv.end_date for lv in leaves)
                out.append({**row, "work_date": d.isoformat(), "shift": sh.name, "status": "LEAVE" if on_leave else "ABSENT"})
            d += timedelta(days=1)
    return sorted(out, key=lambda r: (r["employee"] or "", r["work_date"]))


async def fill_timesheet(db: AsyncSession, ts, user) -> int:
    """Gate hours into a DRAFT timesheet of the same employee: regular hours and a separate overtime line, which counts only
    after the existing timesheet approval. Earlier gate lines are replaced (idempotent)."""
    from app.models.timesheets import ActivityType, TimesheetLine, TimesheetStatus
    from app.services.timesheets_service import MAX_DAILY_HOURS, _recalc_totals

    if ts.hr_employee_id is None:
        raise HTTPException(422, "This timesheet is not linked to an employee")
    if ts.status != TimesheetStatus.DRAFT:
        raise HTTPException(409, "Only a draft timesheet can be filled")
    zone = await default_zone(db)
    await db.execute(TimesheetLine.__table__.delete().where(and_(TimesheetLine.timesheet_id == ts.timesheet_id,
                                                                 TimesheetLine.notes.like("[gate]%"))))
    manual = set((await db.execute(select(TimesheetLine.work_date).where(
        TimesheetLine.timesheet_id == ts.timesheet_id, or_(TimesheetLine.notes.is_(None), ~TimesheetLine.notes.like("[gate]%"))))).scalars())
    cap = int(MAX_DAILY_HOURS * 60)
    n, d = 0, ts.period_start
    while d <= ts.period_end:
        if d in manual:                    # hours typed by hand for that day win; gate hours are not added on top
            d += timedelta(days=1)
            continue
        sm = await day_summary(db, ts.hr_employee_id, d, zone)
        worked = min(sm["worked_minutes"], cap)
        ot = min(sm["overtime_candidate_minutes"], worked)
        reg = worked - ot
        if reg > 0:
            db.add(TimesheetLine(timesheet_id=ts.timesheet_id, work_date=d, activity_type=ActivityType.REGULAR,
                                 hours_worked=(Decimal(reg) / 60).quantize(Decimal("0.01")), notes="[gate] attendance"))
            n += 1
        if ot > 0:
            db.add(TimesheetLine(timesheet_id=ts.timesheet_id, work_date=d, activity_type=ActivityType.OVERTIME, overtime_flag=True,
                                 hours_worked=(Decimal(ot) / 60).quantize(Decimal("0.01")),
                                 notes="[gate] overtime, counts only after timesheet approval"))
            n += 1
        d += timedelta(days=1)
    await db.flush()
    lines = list((await db.execute(select(TimesheetLine).where(TimesheetLine.timesheet_id == ts.timesheet_id))).scalars())
    _recalc_totals(ts, lines)
    await log_event(db, event_type="TIMESHEET_FILLED_FROM_GATE", actor_id=user.id, module="hr", target_type="timesheet",
                    target_id=str(ts.timesheet_id), details={"lines": n})
    return n


def site_out(s: AttendanceSite) -> dict:
    return {"id": str(s.id), "name": s.name, "lat": float(s.lat), "lng": float(s.lng), "radius_m": s.radius_m,
            "max_accuracy_m": s.max_accuracy_m, "timezone": s.timezone, "is_active": s.is_active,
            "trusted_networks": s.trusted_networks or ""}


def terminal_out(t: AttendanceTerminal) -> dict:
    return {"id": str(t.id), "site_id": str(t.site_id), "name": t.name, "direction": t.direction, "is_active": t.is_active,
            "last_seen_at": t.last_seen_at.isoformat() if t.last_seen_at else None,
            "device_paired": bool(t.device_key_hash), "device_label": t.device_label,
            "device_bound_at": t.device_bound_at.isoformat() if t.device_bound_at else None,
            "pairing_expires_at": t.pairing_expires_at.isoformat() if t.pairing_expires_at else None}


def exception_out(x: AttendanceException) -> dict:
    return {"id": str(x.id), "kind": x.kind, "employee_id": str(x.employee_id), "site_id": str(x.site_id) if x.site_id else None,
            "punch_id": str(x.punch_id) if x.punch_id else None, "direction": x.direction,
            "punched_at": x.punched_at.isoformat() if x.punched_at else None, "reason": x.reason, "status": x.status,
            "requested_by": str(x.requested_by) if x.requested_by else None,
            "decided_by": str(x.decided_by) if x.decided_by else None}

