"""Edge collector ingest: idempotent batches of readings + domain events from the factory edge (M60 INT-101..115).

A message is identified by device_code + message_id; the same message sent again (outage retry, collector restart) is
answered DUPLICATE and stores nothing. Readings go through the normal IoT ingest (thresholds, alerts). Meter readings of a
device linked to a utility device also become utility readings. Events are stored in iot_edge_events; weighbridge tickets
and RFID scans wait for a person to link or dismiss them (no automatic goods receipt, dispatch or stock move)."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.iot import IoTDevice, IoTEdgeEvent, IoTIngestMessage, IoTIngestStatus
from app.services.iot_ingest import SensorIn, ingest_reading, parse_recorded_at

logger = logging.getLogger(__name__)
SOURCE = "EDGE"
REVIEW_EVENTS = {"weighbridge_ticket", "rfid_scan"}
METER_TEMPLATES = {"energy_meter", "solar_meter", "water_meter", "steam_meter"}


class EdgeEventIn(BaseModel):
    event_type: str = Field(min_length=1, max_length=60)
    occurred_at: Optional[str] = None
    data: Dict[str, Any] = {}


class EdgeMessageIn(BaseModel):
    message_id: str = Field(min_length=1, max_length=150)
    device_code: str = Field(min_length=1, max_length=100)
    template: Optional[str] = None
    readings: List[Dict[str, Any]] = []
    events: List[EdgeEventIn] = []


class EdgeBatchIn(BaseModel):
    collector_id: str = Field("edge-1", max_length=100)
    items: List[Dict[str, Any]] = Field(max_length=500)


async def _audit(db: AsyncSession, status: IoTIngestStatus, key: str, digest: str, error: Optional[str] = None,
                 count: int = 0, device_id=None) -> IoTIngestMessage:
    row = IoTIngestMessage(source=SOURCE, message_id=key, received_at=datetime.now(timezone.utc), record_count=count,
                           status=status, error_message=error, raw_payload_hash=digest, device_id=device_id)
    db.add(row)
    await db.flush()
    return row


async def _forward_to_utility(db: AsyncSession, device: IoTDevice, reading: SensorIn, key: str) -> None:
    from app.models.utility_management import SourceMethod
    from app.schemas.utility_management import UtilityReadingCreate
    from app.services.utility_reading_service import ingest_reading as utility_ingest
    # own audit A11: the utility ledger stores an instant (timestamptz); a naive UTC value was read as Nairobi time (3 h early)
    at = parse_recorded_at(reading.recorded_at).replace(tzinfo=timezone.utc)
    payload = UtilityReadingCreate(device_id=device.utility_device_id, reading_datetime=at,
                                   raw_value=Decimal(str(reading.value)), unit_of_measure=reading.unit,
                                   source_method=SourceMethod.IOT, source_reference=key[:200])
    try:
        async with db.begin_nested():
            await utility_ingest(db, payload)
    except ValueError as exc:  # duplicate timestamp or unknown utility device: the sensor reading is still kept
        logger.info("edge meter reading not forwarded to utility: %s", exc)


async def _forward_meter_readings(db: AsyncSession, device: IoTDevice, readings: List[SensorIn], key: str) -> None:
    """INT-R026 / own audit A04: only the meter's own register goes to the utility meter. For a device configured with a meter
    template that is the template's metric (options.metric or the template default, e.g. energy_kwh); an export register or a
    second tariff register in the same unit is not the meter reading. Without a template, a reading in (or convertible to) the
    meter's unit, or a unit-less reading that is the message's only one. The reading must be convertible to the meter's unit."""
    from app.edge.templates import METER_DEFAULTS
    from app.models.utility_management import UtilityDevice
    from app.services.utility_reading_service import unit_factor
    meter = await db.get(UtilityDevice, device.utility_device_id)
    if meter is None:
        return
    edge = (device.metadata_json or {}).get("edge") or {}
    template = edge.get("template")
    expected = ((edge.get("options") or {}).get("metric") or METER_DEFAULTS[template][0]) if template in METER_DEFAULTS else None
    for r in readings:
        convertible = r.unit is None or unit_factor(r.unit, meter.unit_of_measure) is not None
        if expected is not None:
            if r.metric_name == expected and convertible:
                await _forward_to_utility(db, device, r, key)
        elif (r.unit and convertible) or (not r.unit and len(readings) == 1):
            await _forward_to_utility(db, device, r, key)


def _bound_collector(device: Optional[IoTDevice]) -> Optional[str]:
    """INT-N016: the collector that polls a configured device (its binding, or the default collector, as GET /edge/config hands it
    out); None for a device without an edge configuration (staff-registered device, unknown device: no binding to check)."""
    from app.core.config import settings
    edge = ((device.metadata_json or {}).get("edge") if device is not None else None) or None
    if not edge:
        return None
    return edge.get("collector_id") or getattr(settings, "EDGE_DEFAULT_COLLECTOR_ID", "edge-1") or "edge-1"


async def _accepted_hash(db: AsyncSession, key: str) -> Optional[str]:
    return (await db.execute(select(IoTIngestMessage.raw_payload_hash).where(
        IoTIngestMessage.source == SOURCE, IoTIngestMessage.message_id == key,
        IoTIngestMessage.status == IoTIngestStatus.ACCEPTED).limit(1))).scalar()


def _seen(mid: str, stored: str, digest: str) -> Dict[str, str]:
    # INT-N016: the same message id with another body is not a resend: the collector reused an id or changed a reading
    if stored == digest:
        return {"message_id": mid, "status": "duplicate"}
    return {"message_id": mid, "status": "conflict", "error": "this message id was stored with another body; nothing was changed"}


async def process_message(db: AsyncSession, raw: Dict[str, Any], collector_id: Optional[str] = None) -> Dict[str, str]:
    digest = hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()
    mid = str(raw.get("message_id") or "")
    try:
        msg = EdgeMessageIn(**raw)
        readings = [SensorIn(**{"source": SOURCE, **r}) for r in msg.readings]
        for r in readings:
            parse_recorded_at(r.recorded_at)
        for e in msg.events:
            parse_recorded_at(e.occurred_at)
    except (ValidationError, ValueError, TypeError) as exc:
        await _audit(db, IoTIngestStatus.REJECTED, f"?|{mid}"[:255], digest, f"invalid: {exc}"[:500])
        return {"message_id": mid, "status": "rejected", "error": str(exc)[:200]}
    key = f"{msg.device_code}|{msg.message_id}"[:255]
    if (stored := await _accepted_hash(db, key)) is not None:
        return _seen(mid, stored, digest)
    device = (await db.execute(select(IoTDevice).where(IoTDevice.device_code == msg.device_code))).scalar_one_or_none()
    bound = _bound_collector(device)
    if collector_id is not None and bound is not None and bound != collector_id:
        err = f"device {msg.device_code} is read by collector {bound}, not {collector_id}"
        await _audit(db, IoTIngestStatus.REJECTED, f"?|{key}"[:255], digest, err, device_id=device.id)
        return {"message_id": mid, "status": "rejected", "error": err}
    try:
        async with db.begin_nested():
            audit = await _audit(db, IoTIngestStatus.ACCEPTED, key, digest, count=len(readings) + len(msg.events),
                                 device_id=device.id if device else None)
            for r in readings:
                await ingest_reading(db, r, ingest_message_id=audit.id, device_id=device.id if device else None)
            for e in msg.events:
                db.add(IoTEdgeEvent(device_id=device.id if device else None, device_code=msg.device_code, message_id=key,
                                    event_type=e.event_type, occurred_at=parse_recorded_at(e.occurred_at), data=e.data,
                                    review_status="PENDING_REVIEW" if e.event_type in REVIEW_EVENTS else "RECORDED"))
    except IntegrityError as exc:
        # INT-N016: a duplicate only when this message is stored now (another request a moment ago); any other database error is an
        # error the collector keeps the message for and sends again
        if (stored := await _accepted_hash(db, key)) is not None:
            return _seen(mid, stored, digest)
        logger.warning("edge message %s not stored: %s", key, exc)
        return {"message_id": mid, "status": "error", "error": "not stored; send it again"}
    if device is not None:
        device.last_seen_at = datetime.now(timezone.utc)
        device.last_message_id = msg.message_id
        # INT-N016: the device's own (server-side) template decides whether it is a meter, not what the message claims
        template = ((device.metadata_json or {}).get("edge") or {}).get("template")
        if device.utility_device_id and template in METER_TEMPLATES and readings:
            await _forward_meter_readings(db, device, readings, key)
    return {"message_id": mid, "status": "accepted"}


async def process_batch(db: AsyncSession, batch: EdgeBatchIn) -> List[Dict[str, str]]:
    results = [await process_message(db, raw, batch.collector_id) for raw in batch.items]
    await db.commit()
    return results
