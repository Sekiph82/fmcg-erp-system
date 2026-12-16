"""Device drivers. Each poll() returns samples: {"fields": {tag: value}, "ts": ISO-8601 UTC, "quality": bool}.

modbus_tcp and tcp_ascii use only the standard library (asyncio streams). The industrial drivers use their own libraries, imported
only when such a device is configured: opcua (asyncua; read or subscribe), modbus_pymodbus (pymodbus; Modbus TCP, RTU over a serial
line, RTU over TCP) and serial (pyserial; scales, barcode scanners, line controllers that send text frames, also loop:// and socket://).
Secrets never travel in the ERP-held device config: an OPC-UA password is read from the collector's environment variable named in
options.password_env."""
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

    async def close(self) -> None:
        """Release a connection kept between polls (subscriptions); most drivers connect per poll and have nothing to do."""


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


def decode_registers(regs: List[int], data_type: str, word_order: str = "big") -> Any:
    if word_order == "little" and len(regs) == 2:             # some PLCs send the low word first
        regs = [regs[1], regs[0]]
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
        r_tid, proto, length, unit = struct.unpack(">HHHB", head)
        if r_tid != tid or proto != 0 or unit != self.cfg.unit_id or not 3 <= length <= 254:
            # INT-R025: an answer to another (late, retried) request or a foreign frame is never read as this tag's value
            raise IOError(f"modbus answer does not match the request (transaction {r_tid} != {tid}, unit {unit}, length {length})")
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


# ── Modbus through pymodbus: TCP, RTU over a serial line, RTU over TCP ─────────────────────────────────────────────────

class PymodbusDriver(Driver):
    """options.transport: "tcp" (host, port; default) | "rtu" (path = serial port, options baudrate/parity/stopbits/bytesize) | "rtu_over_tcp".
    tag.address = "holding:<start>[:<count>]" | "input:<start>[:<count>]" | "coil:<start>" | "discrete:<start>"; options.word_order big|little."""
    timeout = 3.0

    def _client(self):
        from pymodbus.client import AsyncModbusSerialClient, AsyncModbusTcpClient
        from pymodbus.framer import FramerType
        o = self.cfg.options
        kind = o.get("transport", "tcp")
        if kind == "rtu":
            return AsyncModbusSerialClient(self.cfg.path, framer=FramerType.RTU, baudrate=int(o.get("baudrate", 9600)), bytesize=int(o.get("bytesize", 8)),
                                           parity=str(o.get("parity", "N")), stopbits=int(o.get("stopbits", 1)), timeout=self.timeout, retries=1)
        framer = FramerType.RTU if kind == "rtu_over_tcp" else FramerType.SOCKET
        return AsyncModbusTcpClient(self.cfg.host, port=self.cfg.port or 502, framer=framer, timeout=self.timeout, retries=1)

    async def poll(self):
        client = self._client()
        try:
            if not await client.connect():
                raise IOError(f"cannot connect to the modbus device ({self.cfg.host or self.cfg.path})")
            fields: Dict[str, Any] = {}
            for tag in self.cfg.tags:
                kind, start, *rest = (tag.address or "holding:0").split(":")
                start = int(start)
                word_order = self.cfg.options.get("word_order", "big")
                if kind in ("coil", "discrete"):
                    rr = await (client.read_coils if kind == "coil" else client.read_discrete_inputs)(start, count=1, device_id=self.cfg.unit_id)
                    if rr.isError():
                        raise IOError(f"modbus error reading {tag.name}: {rr}")
                    fields[tag.name] = bool(rr.bits[0])
                    continue
                count = int(rest[0]) if rest else _MODBUS_WORDS.get(tag.data_type, 1)
                rr = await (client.read_holding_registers if kind == "holding" else client.read_input_registers)(start, count=count, device_id=self.cfg.unit_id)
                if rr.isError():
                    raise IOError(f"modbus error reading {tag.name}: {rr}")
                fields[tag.name] = apply_scale(decode_registers(list(rr.registers), tag.data_type, word_order), tag)
            return [{"fields": fields, "ts": now_iso(), "quality": True}]
        finally:
            client.close()


# ── OPC-UA (asyncua): read, or subscribe ──────────────────────────────────────────────────────────────────────────────

class OpcUaDriver(Driver):
    """url = opc.tcp://host:port/<path> (host, port, path). tag.address = NodeId, e.g. "ns=2;s=Line1.Weight" or "ns=2;i=1001".
    options.mode "read" (default): one read of every tag per poll. "subscribe": the connection and subscription stay open and each
    poll returns the data changes received since the last poll (one sample per change, carrying the latest value of every tag).
    Anonymous or user name + password (password from the environment variable options.password_env); security policy None."""
    timeout = 5.0

    def __init__(self, cfg: DeviceConfig, state: Optional[dict] = None):
        super().__init__(cfg, state)
        self._client = None
        self._sub = None
        self._pending: List[Dict[str, Any]] = []
        self._latest: Dict[str, Any] = {}

    def _url(self) -> str:
        path = (self.cfg.path or "").lstrip("/")
        return f"opc.tcp://{self.cfg.host}:{self.cfg.port or 4840}/{path}"

    async def _connect(self):
        import os

        from asyncua import Client
        o = self.cfg.options
        c = Client(self._url(), timeout=self.timeout)
        if o.get("username"):
            c.set_user(str(o["username"]))
            c.set_password(os.environ.get(str(o.get("password_env") or ""), ""))
        await asyncio.wait_for(c.connect(), self.timeout + 2)
        return c

    @staticmethod
    def _good(dv) -> bool:
        sc = getattr(dv, "StatusCode_", None) or getattr(dv, "StatusCode", None)      # StatusCode_ in asyncua 1.x, StatusCode in 2.x
        return sc is None or sc.is_good()

    async def _read_all(self, client) -> List[Dict[str, Any]]:
        fields, ok, ts = {}, True, None
        for tag in self.cfg.tags:
            dv = await client.get_node(tag.address or tag.name).read_data_value()
            ok = ok and self._good(dv)
            ts = ts or (dv.SourceTimestamp.replace(tzinfo=timezone.utc).isoformat() if dv.SourceTimestamp else None)
            fields[tag.name] = cast(dv.Value.Value, tag)
        return [{"fields": fields, "ts": ts or now_iso(), "quality": ok}]

    async def poll(self):
        if self.cfg.options.get("mode") != "subscribe":
            client = await self._connect()
            try:
                return await self._read_all(client)
            finally:
                await client.disconnect()
        if self._client is None:
            await self._subscribe()
        else:
            # INT-R025: a subscription whose server went away (PLC restart, network) would answer "nothing new" for ever; one cheap
            # read of the server clock per poll detects it, the lost connection is closed and the next poll subscribes again
            try:
                from asyncua import ua
                await asyncio.wait_for(self._client.get_node(ua.ObjectIds.Server_ServerStatus_CurrentTime).read_value(), self.timeout)
            except Exception as exc:
                await self.close()
                raise IOError(f"OPC-UA connection lost ({type(exc).__name__}); subscribing again on the next poll") from exc
        out, self._pending = self._pending, []
        return out

    async def _subscribe(self):
        driver = self
        by_node = {}

        class Handler:
            def datachange_notification(self, node, val, data):
                tag = by_node.get(node.nodeid.to_string())
                if tag is None:
                    return
                driver._latest[tag.name] = cast(val, tag)
                dv = data.monitored_item.Value
                ts = dv.SourceTimestamp.replace(tzinfo=timezone.utc).isoformat() if dv.SourceTimestamp else now_iso()
                driver._pending.append({"fields": dict(driver._latest), "ts": ts, "quality": driver._good(dv)})
        client = await self._connect()
        try:
            sub = await client.create_subscription(float(self.cfg.options.get("publish_ms", 500)), Handler())
            for tag in self.cfg.tags:
                node = client.get_node(tag.address or tag.name)
                by_node[node.nodeid.to_string()] = tag
                await sub.subscribe_data_change(node)
        except Exception:
            await client.disconnect()
            raise
        self._client, self._sub = client, sub

    async def close(self):
        c, self._client, self._sub = self._client, None, None
        if c is not None:
            try:
                await asyncio.wait_for(c.disconnect(), self.timeout)
            except Exception:
                pass


# ── serial line (pyserial): scales, barcode scanners, line controllers ───────────────────────────────────────────────

def parse_frame(line: str, pattern: "re.Pattern", tags: Dict[str, TagConfig]) -> Optional[Dict[str, Any]]:
    m = pattern.search(line)
    if not m:
        return None
    fields = {}
    for name, val in m.groupdict().items():
        if val is None:
            continue
        tag = tags.get(name) or TagConfig(name=name, data_type="str" if not re.fullmatch(r"[-+]?\d+(\.\d+)?", val) else "float")
        fields[name] = cast(val, tag)
    return {"fields": fields, "ts": now_iso(), "quality": True} if fields else None


class SerialDriver(Driver):
    """cfg.path = port ("COM3", "/dev/ttyUSB0", or a pyserial URL such as loop:// and socket://host:port). options: baudrate (9600), bytesize,
    parity, stopbits, eol ("\\n" default; frame terminator), request (text sent before reading, for scales that answer on demand, e.g. "W\\r\\n"),
    idle_timeout seconds (1.0). Frames matching cfg.frame_regex (named groups = tags) become samples, like tcp_ascii."""
    max_frames = 200

    def _read_frames(self) -> List[str]:
        import serial
        o = self.cfg.options
        ser = serial.serial_for_url(self.cfg.path, baudrate=int(o.get("baudrate", 9600)), bytesize=int(o.get("bytesize", 8)),
                                    parity=str(o.get("parity", "N")), stopbits=int(o.get("stopbits", 1)), timeout=float(o.get("idle_timeout", 1.0)),
                                    write_timeout=3.0)
        try:
            eol = _unescape(str(o.get("eol", "\\n"))).encode("latin-1")
            if o.get("request"):
                ser.write(_unescape(str(o["request"])).encode("latin-1"))
            lines = []
            for _ in range(self.max_frames):
                try:
                    raw = ser.read_until(eol)
                except serial.SerialException:
                    if lines:                                  # the device hung up after sending: keep what arrived
                        break
                    raise
                if not raw or not raw.endswith(eol):
                    # INT-R025: a frame cut off before its terminator (idle timeout mid-frame) may be half a number: dropped, not parsed
                    break
                lines.append(raw[:-len(eol)].decode("ascii", "replace"))
            return lines
        finally:
            ser.close()

    async def poll(self):
        pattern = re.compile(self.cfg.frame_regex or r"(?P<weight>[-+]?\d+(?:\.\d+)?)")
        tags = {t.name: t for t in self.cfg.tags}
        lines = await asyncio.wait_for(asyncio.to_thread(self._read_frames), float(self.cfg.options.get("idle_timeout", 1.0)) * self.max_frames + 10)
        return [s for s in (parse_frame(ln, pattern, tags) for ln in lines) if s]


def _unescape(s: str) -> str:
    return s.replace("\\r", "\r").replace("\\n", "\n").replace("\\t", "\t")


async def check_connection(cfg: DeviceConfig, timeout: float = 15.0) -> Dict[str, Any]:
    """One real poll of the device as configured: {"ok", "detail", "latency_ms", "fields"}. Subscriptions are tested with a plain read."""
    import time
    if cfg.protocol == "opcua" and cfg.options.get("mode") == "subscribe":
        cfg = cfg.model_copy(update={"options": {**cfg.options, "mode": "read"}})
    start = time.monotonic()
    driver = build_driver(cfg)
    try:
        samples = await asyncio.wait_for(driver.poll(), timeout)
    except asyncio.TimeoutError:
        return {"ok": False, "detail": f"no answer within {timeout:g} seconds", "latency_ms": None, "fields": []}
    except Exception as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {str(exc)[:200]}", "latency_ms": None, "fields": []}
    finally:
        await driver.close()
    if not samples:
        return {"ok": False, "detail": "connected, but the device sent nothing readable (check the frame pattern or the addresses)",
                "latency_ms": round((time.monotonic() - start) * 1000), "fields": []}
    return {"ok": True, "detail": f"{len(samples)} sample(s) read", "latency_ms": round((time.monotonic() - start) * 1000), "fields": sorted(samples[0]["fields"])}


DRIVERS = {"modbus_tcp": ModbusTcpDriver, "tcp_ascii": TcpAsciiDriver, "rest_poll": RestPollDriver,
           "file_drop": FileDropDriver, "fake": FakeDriver,
           "opcua": OpcUaDriver, "modbus_pymodbus": PymodbusDriver, "serial": SerialDriver}


def build_driver(cfg: DeviceConfig, state: Optional[dict] = None) -> Driver:
    cls = DRIVERS.get(cfg.protocol)
    if cls is None:
        raise ValueError(f"protocol {cfg.protocol!r} has no driver here (available: {sorted(DRIVERS)})")
    return cls(cfg, state=state)
