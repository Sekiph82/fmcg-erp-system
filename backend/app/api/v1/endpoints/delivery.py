from __future__ import annotations
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.core.deps import get_current_user, require_permission
from app.crud import delivery as crud
from app.models.delivery import TripStatus
from app.services import crate_service
from app.schemas.delivery import (
    DeliveryTripCreate, DeliveryTripUpdate, DeliveryTripRead,
    ProofOfDeliveryCreate, ProofOfDeliveryRead,
)

router = APIRouter()


async def _tell_driver(db: AsyncSession, td: DeliveryTripRead) -> None:
    """M54.S01.T004: the assigned driver gets a task notice (ERP bell, push, and POVU CONNECT via connect_notify)."""
    from app.schemas.notifications import NotificationCreate
    from app.models.notifications import NotificationType
    from app.services.notifications_service import create_notification
    veh = f", vehicle {td.vehicle_plate}" if td.vehicle_plate else ""
    await create_notification(db, NotificationCreate(
        user_id=str(td.driver_user_id), title=f"Delivery trip {td.trip_no} assigned to you",
        message=f"{td.trip_date}: {td.order_count} stop(s){veh}. Open the Field App, My deliveries, to start the trip.",
        notification_type=NotificationType.TASK_ASSIGNED, reference_type="delivery_trip", reference_id=str(td.id), module="delivery"))


# ── Delivery Trips ────────────────────────────────────────────────────────────

@router.get("/trips", response_model=List[DeliveryTripRead],
            dependencies=[Depends(require_permission("sales", "view"))])
async def list_trips(
    status: Optional[TripStatus] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
):
    trips = await crud.list_trips(db, status=status, limit=limit)
    result = []
    for t in trips:
        td = DeliveryTripRead.model_validate(t)
        td.order_count = len(t.orders)
        result.append(td)
    return result


async def _driver_logins(db: AsyncSession) -> list[dict]:
    """Active logins of staff who can drive a trip: an active employee or sales rep linked to a user."""
    from sqlalchemy import or_, select
    from app.models.field_sales import SalesRep
    from app.models.hr import Employee, EmployeeStatus
    from app.models.user import User

    rows = (await db.execute(
        select(User.id, User.full_name, User.username).where(User.is_active.is_(True), or_(
            User.id.in_(select(Employee.user_id).where(Employee.user_id.is_not(None), Employee.status == EmployeeStatus.ACTIVE)),
            User.id.in_(select(SalesRep.user_id).where(SalesRep.user_id.is_not(None), SalesRep.is_active.is_(True)))))
        .order_by(User.full_name))).all()
    return [{"id": str(r.id), "name": r.full_name or r.username} for r in rows]


@router.get("/driver-logins", dependencies=[Depends(require_permission("sales", "create"))])
async def driver_logins(db: AsyncSession = Depends(get_db)):
    """Who can be set as a trip's driver; that person then sees the trip in the Field App (My deliveries)."""
    return await _driver_logins(db)


@router.post("/trips", response_model=DeliveryTripRead, status_code=201,
             dependencies=[Depends(require_permission("sales", "create"))])
async def create_trip(
    data: DeliveryTripCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if data.driver_user_id and str(data.driver_user_id) not in {d["id"] for d in await _driver_logins(db)}:
        raise HTTPException(422, "The driver must be an active employee or sales rep login.")
    trip = await crud.create_trip(db, data, current_user.id)
    await db.commit()
    trip = await crud.get_trip(db, trip.id)  # reload with orders: the response reads them (lazy load fails after commit)
    td = DeliveryTripRead.model_validate(trip)
    td.order_count = len(trip.orders)
    if td.driver_user_id:
        await _tell_driver(db, td)
    return td


@router.get("/trips/{trip_id}", response_model=DeliveryTripRead,
            dependencies=[Depends(require_permission("sales", "view"))])
async def get_trip(trip_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    trip = await crud.get_trip(db, trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Delivery trip not found")
    td = DeliveryTripRead.model_validate(trip)
    td.order_count = len(trip.orders)
    return td


@router.patch("/trips/{trip_id}", response_model=DeliveryTripRead,
              dependencies=[Depends(require_permission("sales", "edit"))])
async def update_trip(
    trip_id: uuid.UUID,
    data: DeliveryTripUpdate,
    db: AsyncSession = Depends(get_db),
):
    trip = await crud.get_trip(db, trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Delivery trip not found")
    if data.driver_user_id and str(data.driver_user_id) not in {d["id"] for d in await _driver_logins(db)}:
        raise HTTPException(422, "The driver must be an active employee or sales rep login.")
    before = trip.driver_user_id
    if data.status == TripStatus.IN_TRANSIT and trip.status != TripStatus.IN_TRANSIT:
        await crate_service.assert_loaded(db, trip_id)   # M56.S02.T003: no departure with an unscanned crate
    trip = await crud.update_trip(db, trip, data)
    await db.commit()
    td = DeliveryTripRead.model_validate(trip)
    td.order_count = len(trip.orders)
    if td.driver_user_id and td.driver_user_id != before:   # newly assigned or reassigned
        await _tell_driver(db, td)
    return td


@router.post("/trips/{trip_id}/orders/{trip_order_id}/status",
             dependencies=[Depends(require_permission("sales", "edit"))])
async def update_order_status(
    trip_id: uuid.UUID,
    trip_order_id: uuid.UUID,
    status: str,
    failure_reason: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    to = await crud.update_trip_order_status(db, trip_order_id, status, failure_reason)
    if not to:
        raise HTTPException(status_code=404, detail="Trip order not found")
    await db.commit()
    return {"ok": True}


# ── Proof of Delivery ─────────────────────────────────────────────────────────

@router.get("/pod", response_model=List[ProofOfDeliveryRead],
            dependencies=[Depends(require_permission("sales", "view"))])
async def list_pods(limit: int = Query(50, le=200), db: AsyncSession = Depends(get_db)):
    return await crud.list_pods(db, limit=limit)


@router.get("/pod/shipment/{shipment_id}", response_model=ProofOfDeliveryRead,
            dependencies=[Depends(require_permission("sales", "view"))])
async def get_pod(shipment_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    pod = await crud.get_pod_by_shipment(db, shipment_id)
    if not pod:
        raise HTTPException(status_code=404, detail="POD not found")
    return pod


@router.post("/pod", response_model=ProofOfDeliveryRead, status_code=201,
             dependencies=[Depends(require_permission("sales", "create"))])
async def create_pod(
    data: ProofOfDeliveryCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.models.sales import Shipment, ShipmentStatus
    from sqlalchemy import select
    # lock the shipment so a resent POD neither duplicates the proof nor the invoice (M47.S01.T002)
    res = await db.execute(select(Shipment).where(Shipment.id == data.shipment_id).with_for_update())
    shipment = res.scalar_one_or_none()
    existing = await crud.get_pod_by_shipment(db, data.shipment_id)
    if existing is not None:
        return existing
    pod = await crud.create_pod(db, data, current_user.id)
    trip_id = None
    if data.trip_order_id:
        from app.models.delivery import TripOrder
        trip_id = (await db.execute(select(TripOrder.trip_id).where(TripOrder.id == data.trip_order_id))).scalar_one_or_none()
    await crate_service.delivered(db, data.shipment_id, trip_id, data.crates_returned, current_user.id)
    if shipment and shipment.status == ShipmentStatus.DISPATCHED:
        # same as the field app: the invoice is cut at delivery and e-mailed (never blocks the delivery)
        from app.services.invoice_delivery_service import invoice_on_delivery

        await invoice_on_delivery(db, shipment.id, current_user.id)
        shipment.status = ShipmentStatus.DELIVERED
    await db.commit()
    return pod


# ── M56.S02.T003 order crates and scan-to-load ─────────────────────────────────────

class CratePackIn(BaseModel):
    count: int = Field(ge=1, le=crate_service.MAX_CRATES)


class CrateScanIn(BaseModel):
    code: str = Field(min_length=1, max_length=80)


def _crate(c) -> dict:
    return {"id": str(c.id), "seq": c.seq, "code": c.code, "status": c.status,
            "trip_id": str(c.trip_id) if c.trip_id else None, "loaded_at": c.loaded_at.isoformat() if c.loaded_at else None}


@router.post("/shipments/{shipment_id}/crates", status_code=201,
             dependencies=[Depends(require_permission("sales", "create"))])
async def pack_crates(shipment_id: uuid.UUID, body: CratePackIn, db: AsyncSession = Depends(get_db)):
    """Pack the shipment (one order) into `count` crates; repacking is allowed until a crate is loaded."""
    crates = await crate_service.pack(db, shipment_id, body.count)
    await db.commit()
    return [_crate(c) for c in crates]


@router.get("/shipments/{shipment_id}/crates", dependencies=[Depends(require_permission("sales", "view"))])
async def list_crates(shipment_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    return [_crate(c) for c in await crate_service.crates_of(db, shipment_id)]


@router.get("/trips/{trip_id}/load", dependencies=[Depends(require_permission("sales", "view"))])
async def trip_load(trip_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Crates to load, last stop first, with what is scanned and what is missing; plus empties collected on the trip."""
    out = await crate_service.load_status(db, trip_id)
    out["empties_collected"] = await crate_service.trip_empties(db, trip_id)
    return out


@router.post("/trips/{trip_id}/load-scan", dependencies=[Depends(require_permission("sales", "edit"))])
async def load_scan(trip_id: uuid.UUID, body: CrateScanIn, db: AsyncSession = Depends(get_db),
                    current_user=Depends(get_current_user)):
    res = await crate_service.scan(db, trip_id, body.code, current_user.id)
    await db.commit()
    return res


@router.get("/customers/{customer_id}/crates", dependencies=[Depends(require_permission("sales", "view"))])
async def customer_crates(customer_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Returnable crates the shop holds: delivered full minus empties collected."""
    return await crate_service.customer_balance(db, customer_id)
