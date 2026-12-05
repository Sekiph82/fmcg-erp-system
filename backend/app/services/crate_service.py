"""M56.S02.T003 order crates and scan-to-load.

One shipment (= one customer order) is packed into n crates, each labelled `{shipment_no}-{seq:02d}` with the route/stop,
customer and "k/n". At the dock every crate is scanned onto its trip; a crate of another trip is refused and the trip cannot
depart while a crate of its shipments is unscanned. At the POD the crates become DELIVERED, the shop's returnable crate balance
goes up by n and down by the empties collected.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.delivery import CrateMovement, DeliveryTrip, ShipmentCrate, TripOrder, TripOrderStatus, TripStatus
from app.models.sales import SalesOrder, Shipment

MAX_CRATES = 200


async def pack(db: AsyncSession, shipment_id: uuid.UUID, count: int) -> list[ShipmentCrate]:
    sh = await db.get(Shipment, shipment_id)
    if sh is None:
        raise HTTPException(404, "Shipment not found")
    crates = (await db.execute(select(ShipmentCrate).where(ShipmentCrate.shipment_id == shipment_id)
                               .with_for_update())).scalars().all()
    if any(c.status != "PACKED" for c in crates):
        raise HTTPException(409, "Crates of this shipment are already loaded; they cannot be repacked")
    await db.execute(delete(ShipmentCrate).where(ShipmentCrate.shipment_id == shipment_id))
    out = [ShipmentCrate(shipment_id=shipment_id, seq=i, code=f"{sh.shipment_no}-{i:02d}") for i in range(1, count + 1)]
    db.add_all(out)
    await db.flush()
    return out


async def crates_of(db: AsyncSession, shipment_id: uuid.UUID) -> list[ShipmentCrate]:
    return list((await db.execute(select(ShipmentCrate).where(ShipmentCrate.shipment_id == shipment_id)
                                  .order_by(ShipmentCrate.seq))).scalars().all())


async def load_status(db: AsyncSession, trip_id: uuid.UUID) -> dict:
    """Every crate of the trip's open stops, in loading order: the last stop goes in first (reverse delivery sequence)."""
    trip = await db.get(DeliveryTrip, trip_id)
    if trip is None:
        raise HTTPException(404, "Delivery trip not found")
    rows = (await db.execute(
        select(ShipmentCrate, TripOrder.delivery_sequence, Shipment.shipment_no)
        .join(TripOrder, TripOrder.shipment_id == ShipmentCrate.shipment_id)
        .join(Shipment, Shipment.id == ShipmentCrate.shipment_id)
        .where(TripOrder.trip_id == trip_id, TripOrder.status == TripOrderStatus.PENDING)
        .order_by(TripOrder.delivery_sequence.desc(), ShipmentCrate.seq))).all()
    crates = [{"code": c.code, "seq": c.seq, "stop": stop, "shipment_no": no, "status": c.status,
               "loaded": c.status != "PACKED" and c.trip_id == trip_id} for c, stop, no in rows]
    return {"trip_id": str(trip_id), "trip_no": trip.trip_no, "trip_status": trip.status.value, "crates": crates,
            "expected": len(crates), "loaded": sum(c["loaded"] for c in crates),
            "missing": [c["code"] for c in crates if not c["loaded"]]}


async def scan(db: AsyncSession, trip_id: uuid.UUID, code: str, user_id) -> dict:
    trip = (await db.execute(select(DeliveryTrip).where(DeliveryTrip.id == trip_id).with_for_update())).scalar_one_or_none()
    if trip is None:
        raise HTTPException(404, "Delivery trip not found")
    if trip.status not in (TripStatus.PLANNED, TripStatus.LOADING):
        raise HTTPException(409, "This trip has left; crates are no longer loaded onto it")
    crate = (await db.execute(select(ShipmentCrate).where(ShipmentCrate.code == code.strip())
                              .with_for_update())).scalar_one_or_none()
    if crate is None:
        raise HTTPException(404, "Unknown crate label")
    stop = (await db.execute(select(TripOrder.delivery_sequence).where(
        TripOrder.trip_id == trip_id, TripOrder.shipment_id == crate.shipment_id,
        TripOrder.status == TripOrderStatus.PENDING))).scalar_one_or_none()
    if stop is None:
        raise HTTPException(409, "This crate is not for this trip: put it aside")
    duplicate = crate.status == "LOADED" and crate.trip_id == trip_id
    if crate.status == "DELIVERED":
        raise HTTPException(409, "This crate was already delivered")
    if not duplicate:
        crate.status, crate.trip_id, crate.loaded_at, crate.loaded_by_id = "LOADED", trip_id, datetime.now(timezone.utc), user_id
        if trip.status == TripStatus.PLANNED:
            trip.status = TripStatus.LOADING
    await db.flush()
    return {"code": crate.code, "stop": stop, "seq": crate.seq, "duplicate": duplicate}


async def assert_loaded(db: AsyncSession, trip_id: uuid.UUID) -> None:
    """Departure guard: refuse while a crate of an open stop of the trip is not scanned onto it."""
    missing = (await db.execute(
        select(func.count()).select_from(ShipmentCrate)
        .join(TripOrder, TripOrder.shipment_id == ShipmentCrate.shipment_id)
        .where(TripOrder.trip_id == trip_id, TripOrder.status == TripOrderStatus.PENDING,
               (ShipmentCrate.status == "PACKED") | (ShipmentCrate.trip_id.is_distinct_from(trip_id))))).scalar_one()
    if missing:
        raise HTTPException(409, f"{missing} crate(s) of this trip are not scanned onto the vehicle")


async def delivered(db: AsyncSession, shipment_id: uuid.UUID, trip_id, returned: int, user_id) -> None:
    """At the POD: the shipment's crates are DELIVERED, the shop holds them (OUT) and gave back `returned` empties."""
    crates = await crates_of(db, shipment_id)
    for c in crates:
        c.status = "DELIVERED"
    customer_id = (await db.execute(select(SalesOrder.customer_id).join(Shipment, Shipment.so_id == SalesOrder.id)
                                    .where(Shipment.id == shipment_id))).scalar_one()
    if crates:
        db.add(CrateMovement(customer_id=customer_id, shipment_id=shipment_id, trip_id=trip_id, kind="OUT", qty=len(crates),
                             created_by=user_id))
    if returned:
        db.add(CrateMovement(customer_id=customer_id, shipment_id=shipment_id, trip_id=trip_id, kind="RETURN", qty=returned,
                             created_by=user_id))


async def customer_balance(db: AsyncSession, customer_id: uuid.UUID) -> dict:
    out, back = (await db.execute(select(
        func.coalesce(func.sum(case((CrateMovement.kind == "OUT", CrateMovement.qty), else_=0)), 0),
        func.coalesce(func.sum(case((CrateMovement.kind == "RETURN", CrateMovement.qty), else_=0)), 0))
        .where(CrateMovement.customer_id == customer_id))).one()
    return {"customer_id": str(customer_id), "delivered": int(out), "returned": int(back), "balance": int(out) - int(back)}


async def trip_empties(db: AsyncSession, trip_id: uuid.UUID) -> int:
    return int((await db.execute(select(func.coalesce(func.sum(CrateMovement.qty), 0)).where(
        CrateMovement.trip_id == trip_id, CrateMovement.kind == "RETURN"))).scalar_one())
