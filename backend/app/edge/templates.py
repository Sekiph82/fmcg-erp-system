"""Device templates: turn one raw sample into ERP readings (iot ingest) and domain events.

options per template (device.options):
  checkweigher      target, under_tol, over_tol (same unit as the weight), sku, line
  filling_machine   target, tolerance_pct (default 1), sku, line
  industrial_scale  (weight, stable)
  weighbridge       direction RECEIPT (loaded in first, empty out) | DISPATCH (empty in first, loaded out)
  *_meter           metric, unit
  vision_inspection sku, line     lab_instrument   (none)     rfid_reader   zone, direction
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Tuple

from app.edge.config import DeviceConfig

METER_DEFAULTS = {"energy_meter": ("energy_kwh", "kWh"), "solar_meter": ("solar_kwh", "kWh"),
                  "water_meter": ("water_m3", "m3"), "steam_meter": ("steam_kg", "kg")}


def message_id(device_code: str, ts: str, fields: Dict[str, Any]) -> str:
    """Same device + timestamp + content always gives the same id, so a replay after a restart is dropped by the ERP."""
    raw = json.dumps([device_code, ts, fields], sort_keys=True, default=str)
    return f"{device_code}-{hashlib.sha1(raw.encode()).hexdigest()[:24]}"


def _num(fields: Dict[str, Any], key: str):
    v = fields.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _truthy(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "y", "pass", "ok", "good")


def interpret(cfg: DeviceConfig, sample: Dict[str, Any], state: Dict[str, Any]) -> Tuple[List[dict], List[dict]]:
    f, ts, o = sample["fields"], sample["ts"], cfg.options
    unit_of = {t.name: t.unit for t in cfg.tags}
    readings: List[dict] = []
    events: List[dict] = []

    def reading(metric: str, value: float, unit=None):
        readings.append({"machine_id": cfg.machine_id or cfg.device_code, "metric_name": metric, "value": value,
                         "unit": unit or unit_of.get(metric), "quality_flag": bool(sample.get("quality", True)),
                         "source": "EDGE", "recorded_at": ts})

    def event(kind: str, data: dict):
        events.append({"event_type": kind, "occurred_at": ts, "data": data})

    t = cfg.template
    if t == "checkweigher":
        w = _num(f, "weight")
        if w is not None:
            target, under, over = float(o.get("target", w)), float(o.get("under_tol", 0)), float(o.get("over_tol", 0))
            result = "UNDER" if w < target - under else "OVER" if w > target + over else "OK"
            reading("weight", w, unit_of.get("weight") or o.get("unit"))
            event("checkweigher_result", {"weight": w, "target": target, "result": result,
                                          "sku": o.get("sku"), "line": o.get("line")})
    elif t == "filling_machine":
        v = _num(f, "fill_volume")
        if v is not None:
            target, tol = float(o.get("target", v)), float(o.get("tolerance_pct", 1.0))
            result = "LOW" if v < target * (1 - tol / 100) else "HIGH" if v > target * (1 + tol / 100) else "OK"
            reading("fill_volume", v, unit_of.get("fill_volume") or o.get("unit"))
            event("fill_check", {"fill_volume": v, "target": target, "tolerance_pct": tol, "result": result,
                                 "deviation_pct": round((v - target) / target * 100, 4) if target else None,
                                 "sku": o.get("sku"), "line": o.get("line")})
    elif t == "industrial_scale":
        w = _num(f, "weight")
        if w is not None:
            stable = _truthy(f.get("stable", True))
            reading("net_weight", w, unit_of.get("weight") or o.get("unit"))
            if stable:
                event("scale_weighing", {"weight": w, "unit": unit_of.get("weight") or o.get("unit")})
    elif t == "weighbridge":
        w, plate = _num(f, "weight"), str(f.get("plate") or "").strip()
        if w is not None and _truthy(f.get("stable", True)):
            reading("gross_weight", w, unit_of.get("weight") or o.get("unit") or "kg")
            if plate:
                pending = state.setdefault("pending", {})
                first = pending.pop(plate, None)
                if first is None:
                    pending[plate] = {"weight": w, "ts": ts}
                    event("weighbridge_weigh", {"plate": plate, "stage": "FIRST", "weight": w})
                else:
                    direction = str(o.get("direction", "RECEIPT")).upper()
                    gross, tare = (first["weight"], w) if direction == "RECEIPT" else (w, first["weight"])
                    event("weighbridge_ticket", {"plate": plate, "direction": direction, "gross": gross, "tare": tare,
                                                 "net": round(gross - tare, 3), "first_at": first["ts"], "second_at": ts,
                                                 "needs_review": gross < tare})
    elif t in METER_DEFAULTS:
        metric, unit = o.get("metric") or METER_DEFAULTS[t][0], o.get("unit") or METER_DEFAULTS[t][1]
        for name, value in f.items():
            n = _num(f, name)
            if n is not None:
                if name in ("value", "reading"):     # own audit A04: only the meter register carries the meter's unit
                    reading(metric, n, unit_of.get(name) or unit)
                else:
                    reading(name, n, unit_of.get(name))
    elif t == "vision_inspection":
        passed = _truthy(f.get("result", f.get("passed", False)))
        event("vision_result", {"passed": passed, "defect_code": f.get("defect_code") or None,
                                "sku": o.get("sku"), "line": o.get("line"), "image_ref": f.get("image_ref")})
    elif t == "lab_instrument":
        event("lab_result", {"sample_id": f.get("sample_id"), "parameter": f.get("parameter"), "value": f.get("value"),
                             "unit": f.get("unit") or unit_of.get("value"), "instrument": cfg.device_code})
    elif t == "rfid_reader":
        if f.get("tag_id"):
            event("rfid_scan", {"tag_id": str(f["tag_id"]), "zone": f.get("zone") or o.get("zone"),
                                "direction": f.get("direction") or o.get("direction")})
    else:  # generic: every numeric field is a reading
        for name in f:
            n = _num(f, name)
            if n is not None:
                reading(name, n)
    return readings, events


def build_message(cfg: DeviceConfig, sample: Dict[str, Any], state: Dict[str, Any]):
    readings, events = interpret(cfg, sample, state)
    if not readings and not events:
        return None
    return {"message_id": message_id(cfg.device_code, sample["ts"], sample["fields"]), "device_code": cfg.device_code,
            "template": cfg.template, "readings": readings, "events": events}
