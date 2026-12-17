"""
Utility Reading Ingestion Service
──────────────────────────────────
Central validation pipeline for all incoming utility readings regardless of source
(manual entry, CSV import, IoT/SCADA push, external API).

Pipeline:
  1. Duplicate detection   — same device + datetime already exists?
  2. Unit inheritance       — fill unit_of_measure from device if not supplied
  3. Range validation       — raw_value within device min/max alarm limits?
  4. Jump detection         — % change vs previous reading too large?
  5. Quality assignment     — GOOD / SUSPECT / ESTIMATED
  6. Interval consumption   — delta from previous for CUMULATIVE devices
  7. Auto-approval          — MANUAL source with no anomalies → AUTO_APPROVED
  8. Persist                — delegate to CRUD layer
"""
from __future__ import annotations
import secrets

import abc
import logging
import uuid
from decimal import Decimal
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import utility_management as crud
from app.models.utility_management import (
    DataQuality,
    ReadingType,
    ValidatedStatus,
)
from app.schemas.utility_management import UtilityReadingCreate, UtilityReadingRead

logger = logging.getLogger(__name__)

# ── Configuration constants ───────────────────────────────────────────────────

# If raw_value deviates from previous by more than this fraction, flag anomaly
JUMP_THRESHOLD_PCT: float = 300.0   # 300 % change

# Prefix for auto-generated reading numbers
READING_NO_PREFIX = "RDG"


# ── IoT ingestion adapter (abstract) ─────────────────────────────────────────

class IoTIngestionAdapter(abc.ABC):
    """
    Abstract base for IoT/SCADA source adapters.
    Implement to wire a specific IoT broker / SCADA system into the pipeline.

    Usage:
        class MyMQTTAdapter(IoTIngestionAdapter):
            async def fetch_pending(self) -> list[UtilityReadingCreate]:
                ...
    """

    @abc.abstractmethod
    async def fetch_pending(self) -> list[UtilityReadingCreate]:
        """Fetch unprocessed readings from the IoT source."""
        ...

    async def ingest_all(self, db: AsyncSession, user_id: Optional[uuid.UUID] = None) -> int:
        """Convenience method: fetch pending and ingest via service pipeline."""
        payloads = await self.fetch_pending()
        count = 0
        for payload in payloads:
            try:
                await ingest_reading(db, payload, user_id=user_id)
                count += 1
            except Exception as exc:
                logger.warning("IoT ingest failed for device=%s dt=%s: %s",
                               payload.device_id, payload.reading_datetime, exc)
        return count


# ── Units (M60 INT-R026) ─────────────────────────────────────────────────────
# a reading in another unit of the same quantity is converted to the meter's unit; any other unit is refused (never read as-is)
_UNIT_BASE = {"wh": ("energy", Decimal("0.001")), "kwh": ("energy", Decimal(1)), "mwh": ("energy", Decimal(1000)),
              "l": ("volume", Decimal("0.001")), "m³": ("volume", Decimal(1))}
_UNIT_ALIAS = {"m3": "m³", "m^3": "m³", "cubic metre": "m³", "cubic meter": "m³", "litre": "l", "liter": "l", "litres": "l", "liters": "l"}


def _norm_unit(u: Optional[str]) -> str:
    n = (u or "").strip().lower()
    return _UNIT_ALIAS.get(n, n)


def unit_factor(given: Optional[str], meter_unit: str) -> Optional[Decimal]:
    """Factor that turns a value in `given` into `meter_unit`; None when they are different quantities (or unknown and unequal)."""
    g, m = _norm_unit(given), _norm_unit(meter_unit)
    if g == m:
        return Decimal(1)
    if g in _UNIT_BASE and m in _UNIT_BASE and _UNIT_BASE[g][0] == _UNIT_BASE[m][0]:
        return _UNIT_BASE[g][1] / _UNIT_BASE[m][1]
    return None


# ── Auto-generated reading number ────────────────────────────────────────────

def _generate_reading_no() -> str:
    import time
    ts = int(time.time() * 1000)
    rnd = secrets.token_hex(4).upper()
    return f"{READING_NO_PREFIX}-{ts}-{rnd}"


# ── Main ingest function ──────────────────────────────────────────────────────

async def ingest_reading(
    db: AsyncSession,
    data: UtilityReadingCreate,
    *,
    user_id: Optional[uuid.UUID] = None,
) -> UtilityReadingRead:
    """
    Validate and persist a single utility reading.

    Raises:
        ValueError — on duplicate reading or critical validation failure.
    Returns:
        UtilityReadingRead schema for the saved record.
    """

    # ── 1. Load device ────────────────────────────────────────────────────────
    device = await crud.get_device(db, data.device_id)
    if not device:
        raise ValueError(f"Device {data.device_id} not found")
    # INT-N017: readings of one meter take turns (each sees the previous one; one reading per meter and time is a unique index)
    from sqlalchemy import select
    from app.models.utility_management import UtilityDevice
    await db.execute(select(UtilityDevice.id).where(UtilityDevice.id == device.id).with_for_update())

    # ── 2. Duplicate check ────────────────────────────────────────────────────
    is_dup = await crud.check_duplicate_reading(db, data.device_id, data.reading_datetime)
    if is_dup:
        raise ValueError(
            f"Duplicate reading: device {device.device_code} already has a reading "
            f"at {data.reading_datetime.isoformat()}"
        )

    # ── 3. Unit: the meter's own; another unit of the same quantity is converted, a different quantity refused (INT-R026) ──
    unit = device.unit_of_measure
    if data.unit_of_measure and _norm_unit(data.unit_of_measure) != _norm_unit(unit):
        factor = unit_factor(data.unit_of_measure, unit)
        if factor is None:
            raise ValueError(f"Reading unit {data.unit_of_measure} does not match the meter's unit {unit}")
        data = data.model_copy(update={"raw_value": Decimal(str(data.raw_value)) * factor})
    data = data.model_copy(update={"unit_of_measure": unit})

    # ── 4. Range validation ───────────────────────────────────────────────────
    anomaly = False
    anomaly_parts: list[str] = []
    quality = DataQuality.GOOD

    raw = float(data.raw_value)

    if device.min_alarm_limit is not None and raw < float(device.min_alarm_limit):
        anomaly = True
        anomaly_parts.append(
            f"Below min alarm limit ({device.min_alarm_limit} {unit})"
        )
        quality = DataQuality.SUSPECT

    if device.max_alarm_limit is not None and raw > float(device.max_alarm_limit):
        anomaly = True
        anomaly_parts.append(
            f"Exceeds max alarm limit ({device.max_alarm_limit} {unit})"
        )
        quality = DataQuality.SUSPECT

    # ── 5. Abnormal jump detection ────────────────────────────────────────────
    prev = await crud.get_previous_reading(db, data.device_id, data.reading_datetime)
    interval_consumption: Optional[float] = None

    if prev is not None:
        prev_val = float(prev.raw_value)
        if prev_val != 0:
            pct_change = abs(raw - prev_val) / abs(prev_val) * 100
            if pct_change > JUMP_THRESHOLD_PCT:
                anomaly = True
                anomaly_parts.append(
                    f"Abnormal jump: {pct_change:.1f}% change from previous "
                    f"({prev_val} → {raw})"
                )
                quality = DataQuality.SUSPECT

        # ── 6. Interval consumption for cumulative devices ────────────────────
        if device.reading_type == ReadingType.CUMULATIVE:
            delta = raw - prev_val
            interval_consumption = delta if delta >= 0 else None
            if delta < 0:   # INT-R026: reset, rollover or a new meter: no consumption is guessed, a person reviews it
                anomaly = True
                anomaly_parts.append(f"Counter went backwards ({prev_val} → {raw}): reset, rollover or meter change; "
                                     "no consumption is taken from this reading")
                quality = DataQuality.SUSPECT

    anomaly_note = "; ".join(anomaly_parts) if anomaly_parts else None

    # ── 7. Validation status ──────────────────────────────────────────────────
    validated_status = ValidatedStatus.PENDING
    if not anomaly:
        validated_status = ValidatedStatus.AUTO_APPROVED

    # ── 8. Reading number ─────────────────────────────────────────────────────
    reading_no = data.reading_no or _generate_reading_no()
    # Ensure uniqueness
    existing_no = await crud.get_reading_by_no(db, reading_no)
    if existing_no:
        reading_no = _generate_reading_no()

    # ── 9. Persist ────────────────────────────────────────────────────────────
    obj = await crud.create_reading(
        db,
        reading_no=reading_no,
        data=data,
        adjusted_value=None,
        interval_consumption=interval_consumption,
        quality=quality,
        is_anomaly=anomaly,
        anomaly_note=anomaly_note,
        validated_status=validated_status,
        user_id=user_id,
    )

    logger.info(
        "Reading ingested: no=%s device=%s dt=%s anomaly=%s quality=%s",
        obj.reading_no, device.device_code, data.reading_datetime, anomaly, quality.value,
    )
    if device.reading_type == ReadingType.CUMULATIVE:
        await _recompute_following(db, data.device_id, data.reading_datetime, raw)

    # ── 10. Build response ────────────────────────────────────────────────────
    # Reload with device relationship for denormalised fields
    obj = await crud.get_reading(db, obj.id)
    return _enrich_reading(obj)


async def _recompute_following(db: AsyncSession, device_id, at, raw: float) -> None:
    """Own audit A05: a reading inserted before an existing one (manual entry, CSV or sync backfill) splits that reading's interval.
    The next reading's interval is recomputed from the new one, so the consumption is not counted twice."""
    from sqlalchemy import select
    from app.models.utility_management import UtilityReading
    nxt = (await db.execute(select(UtilityReading).where(UtilityReading.device_id == device_id, UtilityReading.reading_datetime > at)
                            .order_by(UtilityReading.reading_datetime).limit(1).with_for_update())).scalar_one_or_none()
    if nxt is None:
        return
    delta = float(nxt.raw_value) - raw
    nxt.interval_consumption = delta if delta >= 0 else None
    notes = []
    if delta < 0:
        notes.append(f"Counter went backwards ({raw} → {float(nxt.raw_value)}) after an earlier reading was added; no consumption is taken")
    elif raw != 0 and abs(delta) / abs(raw) * 100 > JUMP_THRESHOLD_PCT:
        # INT-N017: the new interval gets the same jump check a new reading gets
        notes.append(f"Abnormal jump: {abs(delta) / abs(raw) * 100:.1f}% change from the earlier reading added later "
                     f"({raw} → {float(nxt.raw_value)})")
    if notes:
        nxt.is_anomaly, nxt.quality = True, DataQuality.SUSPECT
        if nxt.validated_status != ValidatedStatus.REJECTED:
            nxt.validated_status = ValidatedStatus.PENDING
        note = "; ".join(notes)
        nxt.anomaly_note = f"{nxt.anomaly_note}; {note}" if nxt.anomaly_note else note
    await db.flush()


def _enrich_reading(obj) -> UtilityReadingRead:
    from app.schemas.utility_management import UtilityReadingRead
    return UtilityReadingRead(
        id=obj.id,
        reading_no=obj.reading_no,
        device_id=obj.device_id,
        device_code=obj.device.device_code if obj.device else None,
        device_name=obj.device.name if obj.device else None,
        asset_id=obj.asset_id,
        reading_datetime=obj.reading_datetime,
        raw_value=obj.raw_value,
        adjusted_value=obj.adjusted_value,
        unit_of_measure=obj.unit_of_measure,
        cumulative_value=obj.cumulative_value,
        interval_consumption=obj.interval_consumption,
        source_method=obj.source_method,
        source_reference=obj.source_reference,
        quality=obj.quality,
        is_anomaly=obj.is_anomaly,
        anomaly_note=obj.anomaly_note,
        validated_status=obj.validated_status,
        validation_notes=obj.validation_notes,
        department=obj.department,
        building_area=obj.building_area,
        shift_ref=obj.shift_ref,
        batch_id=obj.batch_id,
        notes=obj.notes,
        created_at=obj.created_at,
    )
