from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, desc, and_
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List
from datetime import datetime, timezone
from pydantic import BaseModel as _BM
from app.db.session import get_db
from app.core.deps import get_current_user
from app.core.access_control import require_any_permission
SHIFT_ADMIN = require_any_permission(("hr.edit", "hr.approve", "production.edit", "shop_floor.edit", "planning.edit"))
CAL_ADMIN = require_any_permission(("company.edit", "company.manage", "users.edit"))
from app.schemas.calendar import (
    ResourceOut, ResourceCreate, ResourceUpdate,
    EventOut, EventCreate, EventUpdate,
    BookingOut, BookingCreate,
    AvailabilityCheck, SlotRequest,
    CAIRecOut, CAIRecAck,
)
from app.services import calendar_service

router = APIRouter()


def _naive_utc(v: Optional[str]):
    """The screen sends ISO times with "Z"; event times are stored without a zone (UTC)."""
    if not v:
        return None
    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


# ── Resources ─────────────────────────────────────────────────────────────────

@router.get("/resources", response_model=List[ResourceOut])
async def list_resources(
    resource_type: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    return await calendar_service.list_resources(db, resource_type, status)


@router.post("/resources", response_model=ResourceOut, dependencies=[Depends(CAL_ADMIN)])
async def create_resource(data: ResourceCreate, db: AsyncSession = Depends(get_db)):
    return await calendar_service.create_resource(db, data)


@router.patch("/resources/{resource_id}", response_model=ResourceOut, dependencies=[Depends(CAL_ADMIN)])
async def update_resource(
    resource_id: str, data: ResourceUpdate, db: AsyncSession = Depends(get_db)
):
    try:
        return await calendar_service.update_resource(db, resource_id, data)
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Events ────────────────────────────────────────────────────────────────────

@router.get("/events")
async def list_events(
    start: Optional[str] = None,
    end: Optional[str] = None,
    event_type: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Events the user organises or attends; calendar admins see everyone's, without others' private details."""
    start_dt, end_dt = _naive_utc(start), _naive_utc(end)
    return await calendar_service.list_events(db, start_dt, end_dt, event_type, status, viewer=current_user)


@router.post("/events", response_model=EventOut)
async def create_event(data: EventCreate, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    data = data.model_copy(update={"created_by": current_user.username})   # organiser = signed-in user
    try:
        return await calendar_service.create_event(db, data)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/events/{event_id}", response_model=EventOut)
async def get_event(event_id: str, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    e = await calendar_service.get_event(db, event_id)
    if not e or not (calendar_service.is_mine(e, current_user) or calendar_service.sees_all(current_user)):
        raise HTTPException(404, "Event not found")
    if not calendar_service.is_mine(e, current_user):
        return calendar_service.redact(calendar_service._event_to_dict(e))
    return e


@router.patch("/events/{event_id}", response_model=EventOut)
async def update_event(
    event_id: str, data: EventUpdate, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)
):
    await _own_event(db, event_id, current_user)
    try:
        return await calendar_service.update_event(db, event_id, data)
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.delete("/events/{event_id}")
async def cancel_event(event_id: str, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    await _own_event(db, event_id, current_user)
    try:
        await calendar_service.cancel_event(db, event_id)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Bookings ──────────────────────────────────────────────────────────────────

@router.get("/bookings", response_model=List[BookingOut])
async def list_bookings(
    resource_id: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    start_dt, end_dt = _naive_utc(start), _naive_utc(end)
    return await calendar_service.list_bookings(db, resource_id, start_dt, end_dt, status)


@router.post("/bookings", response_model=BookingOut)
async def create_booking(data: BookingCreate, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    data = data.model_copy(update={"booked_by": current_user.username})   # M52.S01.T006: the booker comes from the session
    try:
        return await calendar_service.create_booking(db, data)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/bookings/{booking_id}/confirm", response_model=BookingOut, dependencies=[Depends(CAL_ADMIN)])
async def confirm_booking(booking_id: str, db: AsyncSession = Depends(get_db)):
    try:
        return await calendar_service.confirm_booking(db, booking_id)
    except ValueError as e:
        raise HTTPException(404, str(e))


@router.delete("/bookings/{booking_id}")
async def cancel_booking(booking_id: str, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    from app.models.calendar import ResourceBooking
    b = (await db.execute(select(ResourceBooking).where(ResourceBooking.booking_id == booking_id))).scalar_one_or_none()
    if b is not None and b.booked_by not in (current_user.username, str(current_user.id)) and not calendar_service.sees_all(current_user):
        raise HTTPException(404, "Booking not found")   # only the booker or a calendar administrator cancels (M52.S01.T006)
    try:
        await calendar_service.cancel_booking(db, booking_id)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Availability ──────────────────────────────────────────────────────────────

@router.post("/availability/check")
async def check_availability(data: AvailabilityCheck, db: AsyncSession = Depends(get_db)):
    ok, conflicts = await calendar_service.check_availability(
        db, data.resource_id, data.start_datetime, data.end_datetime, data.exclude_booking_id
    )
    return {"available": ok, "conflicts": len(conflicts)}


@router.post("/availability/slots")
async def get_available_slots(data: SlotRequest, db: AsyncSession = Depends(get_db)):
    return await calendar_service.get_available_slots(db, data)


# ── Recurrence ────────────────────────────────────────────────────────────────

@router.post("/recurrences/{recurrence_id}/exceptions")
async def add_recurrence_exception(
    recurrence_id: str, date: str, db: AsyncSession = Depends(get_db)
):
    try:
        await calendar_service.add_recurrence_exception(db, recurrence_id, date)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── AI ────────────────────────────────────────────────────────────────────────

@router.get("/ai/recs", response_model=List[CAIRecOut])
async def list_ai_recs(db: AsyncSession = Depends(get_db)):
    return await calendar_service.list_ai_recs(db)


@router.post("/ai/run/schedule-optimizer", dependencies=[Depends(CAL_ADMIN)])
async def run_schedule_optimizer(db: AsyncSession = Depends(get_db)):
    count = await calendar_service.run_schedule_optimizer(db)
    return {"generated": count}


@router.post("/ai/run/conflict-resolver", dependencies=[Depends(CAL_ADMIN)])
async def run_conflict_resolver(db: AsyncSession = Depends(get_db)):
    count = await calendar_service.run_conflict_resolver(db)
    return {"generated": count}


@router.patch("/ai/recs/{rec_id}", response_model=CAIRecOut, dependencies=[Depends(CAL_ADMIN)])
async def ack_ai_rec(rec_id: str, data: CAIRecAck, db: AsyncSession = Depends(get_db)):
    try:
        return await calendar_service.ack_ai_rec(db, rec_id, data)
    except ValueError as e:
        raise HTTPException(404, str(e))


# ── Shift Scheduling ─────────────────────────────────────────────────────────

class ShiftIn(_BM):
    user_id: str
    user_name: Optional[str] = None
    department: Optional[str] = None
    shift_date: str          # ISO date YYYY-MM-DD
    shift_type: str = "morning"
    shift_start: str = "06:00"
    shift_end: str = "14:00"
    location: Optional[str] = None
    notes: Optional[str] = None


@router.post("/shifts", status_code=201, dependencies=[Depends(SHIFT_ADMIN)])
async def create_shift(payload: ShiftIn, db: AsyncSession = Depends(get_db)):
    """Create a staff shift schedule entry."""
    from app.models.calendar import ShiftSchedule, ShiftType
    shift = ShiftSchedule(
        user_id=payload.user_id,
        user_name=payload.user_name,
        department=payload.department,
        shift_date=payload.shift_date,
        shift_type=payload.shift_type,
        shift_start=payload.shift_start,
        shift_end=payload.shift_end,
        location=payload.location,
        notes=payload.notes,
    )
    db.add(shift)
    await db.commit()
    await db.refresh(shift)
    return {
        "shift_id": shift.shift_id,
        "user_id": shift.user_id,
        "user_name": shift.user_name,
        "department": shift.department,
        "shift_date": shift.shift_date,
        "shift_type": shift.shift_type,
        "shift_start": shift.shift_start,
        "shift_end": shift.shift_end,
        "approved_flag": shift.approved_flag,
        "location": shift.location,
        "notes": shift.notes,
    }


@router.get("/shifts")
async def list_shifts(
    department: Optional[str] = Query(None),
    user_id: Optional[str] = Query(None),
    shift_date: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
):
    """List shift schedules with optional filters."""
    from app.models.calendar import ShiftSchedule
    q = select(ShiftSchedule)
    if department:
        q = q.where(ShiftSchedule.department == department)
    if user_id:
        q = q.where(ShiftSchedule.user_id == user_id)
    if shift_date:
        q = q.where(ShiftSchedule.shift_date == shift_date)
    if date_from:
        q = q.where(ShiftSchedule.shift_date >= date_from)
    if date_to:
        q = q.where(ShiftSchedule.shift_date <= date_to)
    q = q.order_by(ShiftSchedule.shift_date.asc(), ShiftSchedule.shift_start.asc()).limit(limit)
    result = await db.execute(q)
    shifts = result.scalars().all()
    return [
        {
            "shift_id": s.shift_id,
            "user_id": s.user_id,
            "user_name": s.user_name,
            "department": s.department,
            "shift_date": s.shift_date,
            "shift_type": s.shift_type,
            "shift_start": s.shift_start,
            "shift_end": s.shift_end,
            "location": s.location,
            "approved_flag": s.approved_flag,
            "approved_by": s.approved_by,
            "notes": s.notes,
            "created_at": s.created_at.isoformat() if s.created_at else "",
        }
        for s in shifts
    ]


@router.patch("/shifts/{shift_id}/approve")
async def approve_shift(shift_id: str, db: AsyncSession = Depends(get_db), current_user=Depends(SHIFT_ADMIN)):
    approved_by = current_user.full_name or current_user.username   # the approver is the signed-in user
    """Approve a shift entry."""
    from app.models.calendar import ShiftSchedule
    result = await db.execute(select(ShiftSchedule).where(ShiftSchedule.shift_id == shift_id))
    shift = result.scalar_one_or_none()
    if not shift:
        raise HTTPException(404, "Shift not found")
    shift.approved_flag = True
    shift.approved_by = approved_by
    await db.commit()
    return {"shift_id": shift_id, "approved": True, "approved_by": approved_by}


@router.delete("/shifts/{shift_id}", status_code=204, dependencies=[Depends(SHIFT_ADMIN)])
async def delete_shift(shift_id: str, db: AsyncSession = Depends(get_db)):
    from app.models.calendar import ShiftSchedule
    result = await db.execute(select(ShiftSchedule).where(ShiftSchedule.shift_id == shift_id))
    shift = result.scalar_one_or_none()
    if not shift:
        raise HTTPException(404, "Shift not found")
    await db.delete(shift)
    await db.commit()



async def _own_event(db: AsyncSession, event_id: str, user) -> None:
    from app.core.access_control import has_any_permission
    from app.models.calendar import CalendarEvent
    ev = await db.get(CalendarEvent, event_id)
    if ev is None:
        raise HTTPException(404, "Event not found")
    if not (getattr(user, "is_superuser", False) or ev.created_by in (user.username, str(user.id))
            or has_any_permission(user, ("company.edit", "company.manage", "users.edit"))):
        raise HTTPException(403, "Only the organiser can change this event.")
