"""Device drivers. Each poll() returns samples: {"fields": {tag: value}, "ts": ISO-8601 UTC, "quality": bool}.

modbus_tcp and tcp_ascii use only the standard library (asyncio streams), so they need no extra package. OPC-UA (asyncua),
Modbus RTU and serial scales (pyserial/pymodbus) are not here: those packages are not installed yet."""
from __future__ import annotations

import asyncio
import csv
import re
import shutil
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.edge.config import DeviceConfig, TagConfig


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def apply_scale(value: Any, tag: TagConfig) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value * tag.scale + tag.offset
    return value


def cast(value: Any, tag: TagConfig) -> Any:
    t = tag.data_type
    if t in ("float", "float32"):
        return apply_scale(float(str(value).replace(",", ".")), tag)
    if t.startswith("int") or t.startswith("uint"):
        return apply_scale(int(float(value)), tag)
    if t == "bool":
        return str(value).strip().lower() in ("1", "true", "yes", "y", "pass", "ok")
    return str(value).strip()


class Driver:
    def __init__(self, cfg: DeviceConfig, state: Optional[dict] = None):
        self.cfg = cfg
        self.state = state if state is not None else {}

    async def poll(self) -> List[Dict[str, Any]]:
        raise NotImplementedError


class FakeDriver(Driver):
    """Replays scripted samples (tests and dry runs)."""
    def __init__(self, cfg: DeviceConfig, samples: Optional[List[Dict[str, Any]]] = None, state: Optional[dict] = None):
        super().__init__(cfg, state)
        self.queue = list(samples or [])

    async def poll(self):
        out, self.queue = self.queue, []
        return out


# ── Modbus TCP (function 3/4 read registers) ──────────────────────────────────

_MODBUS_WORDS = {"uint16": 1, "int16": 1, "uint32": 2, "int32": 2, "float32": 2, "float": 2}


def decode_registers(regs: List[int], data_type: str) -> Any:
    raw = b"".join(struct.pack(">H", r) for r in regs)
    if data_type == "uint16": return struct.unpack(">H", raw)[0]
    if data_type == "int16": return struct.unpack(">h", raw)[0]
    if data_type == "uint32": return struct.unpack(">I", raw)[0]
    if data_type == "int32": return struct.unpack(">i", raw)[0]
    if data_type in ("float32", "float"): return struct.unpack(">f", raw)[0]
    raise ValueError(f"unsupported modbus data_type {data_type}")


class ModbusTcpDriver(Driver):
    """tag.address = "holding:<start>:<count>" or "input:<start>:<count>" (count optional, default from data_type)."""
    timeout = 3.0

    async def _read(self, reader, writer, tid: int, func: int, start: int, count: int) -> List[int]:
        writer.write(struct.pack(">HHHBBHH", tid, 0, 6, self.cfg.unit_id, func, start, count))
        await writer.drain()
        head = await asyncio.wait_for(reader.readexactly(7), self.timeout)
        _tid, _proto, length, _unit = struct.unpack(">HHHB", head)
        body = await asyncio.wait_for(reader.readexactly(length - 1), self.timeout)
        if body[0] & 0x80:
            raise IOError(f"modbus exception code {body[1]}")
        n = body[1]
        return list(struct.unpack(f">{n // 2}H", body[2:2 + n]))

    async def poll(self):
        reader, writer = await asyncio.wait_for(asyncio.open_connection(self.cfg.host, self.cfg.port or 502), self.timeout)
        try:
            fields: Dict[str, Any] = {}
            for i, tag in enumerate(self.cfg.tags, start=1):
                kind, start, *rest = (tag.address or "holding:0").split(":")
                count = int(rest[0]) if rest else _MODBUS_WORDS.get(tag.data_type, 1)
                regs = await self._read(reader, writer, i, 3 if kind == "holding" else 4, int(start), count)
                fields[tag.name] = apply_scale(decode_registers(regs, tag.data_type), tag)
            return [{"fields": fields, "ts": now_iso(), "quality": True}]
        finally:
            writer.close()


# ── ASCII weight strings over TCP (serial-to-ethernet servers; scales, weighbridges, checkweighers) ──

class TcpAsciiDriver(Driver):
    """Reads frames (lines) and matches cfg.frame_regex; named groups become tag values."""
    idle_timeout = 1.0
    max_frames = 200

    async def poll(self):
        pattern = re.compile(self.cfg.frame_regex or r"(?P<weight>[-+]?\d+(?:\.\d+)?)")
        tags = {t.name: t for t in self.cfg.tags}
        reader, writer = await asyncio.wait_for(asyncio.open_connection(self.cfg.host, self.cfg.port), 3.0)
        samples = []
        try:
            for _ in range(self.max_frames):
                try:
                    line = await asyncio.wait_for(reader.readline(), self.idle_timeout)
                except asyncio.TimeoutError:
                    break
                if not line:
                    break
                m = pattern.search(line.decode("ascii", "replace"))
                if not m:
                    continue
                fields = {}
                for name, val in m.groupdict().items():
                    if val is None:
                        continue
                    tag = tags.get(name) or TagConfig(name=name, data_type="str" if not re.fullmatch(r"[-+]?\d+(\.\d+)?", val) else "float")
                    fields[name] = cast(val, tag)
                samples.append({"fields": fields, "ts": now_iso(), "quality": True})
        finally:
            writer.close()
        return samples


# ── REST poll ─────────────────────────────────────────────────────────────────

def json_path(data: Any, path: str) -> Any:
    for part in path.split("."):
        data = data[int(part)] if isinstance(data, list) else data[part]
    return data


class RestPollDriver(Driver):
    """GET cfg.path; the response is one JSON object or a list of them; tag.address is a dotted JSON path."""
    async def poll(self):
        import httpx
        headers = {k: v for k, v in (self.cfg.options.get("headers") or {}).items()}
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(self.cfg.path, headers=headers)
            resp.raise_for_status()
            body = resp.json()
        rows = body if isinstance(body, list) else [body]
        out = []
        for row in rows:
            fields = {t.name: cast(json_path(row, t.address or t.name), t) for t in self.cfg.tags}
            out.append({"fields": fields, "ts": str(row.get("ts") or row.get("timestamp") or now_iso()) if isinstance(row, dict) else now_iso(),
                        "quality": True})
        return out


# ── CSV file drop (lab instruments, vision systems exporting files) ───────────

class FileDropDriver(Driver):
    """Reads each *.csv in cfg.path once (tag.address = column name), then moves it to a 'processed' folder."""
    async def poll(self):
        folder = Path(self.cfg.path)
        done = folder / "processed"
        done.mkdir(exist_ok=True)
        out = []
        for f in sorted(folder.glob("*.csv")):
            with f.open(newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    fields = {t.name: cast(row[t.address or t.name], t) for t in self.cfg.tags if (t.address or t.name) in row}
                    if fields:
                        out.append({"fields": fields, "ts": row.get("ts") or now_iso(), "quality": True})
            shutil.move(str(f), str(done / f.name))
        return out


DRIVERS = {"modbus_tcp": ModbusTcpDriver, "tcp_ascii": TcpAsciiDriver, "rest_poll": RestPollDriver,
           "file_drop": FileDropDriver, "fake": FakeDriver}


def build_driver(cfg: DeviceConfig, state: Optional[dict] = None) -> Driver:
    cls = DRIVERS.get(cfg.protocol)
    if cls is None:
        raise ValueError(f"protocol {cfg.protocol!r} has no driver here (available: {sorted(DRIVERS)})")
    return cls(cfg, state=state)
