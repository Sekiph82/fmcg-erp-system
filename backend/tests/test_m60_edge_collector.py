"""M60 INT-101..115: edge collector (buffer, templates, drivers against local simulators, outage replay). No DB."""
import asyncio
import json
import struct
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.edge.buffer import EdgeBuffer
from app.edge.collector import Collector
from app.edge.config import DeviceConfig, EdgeConfig, TagConfig
from app.edge.drivers import FakeDriver, build_driver
from app.edge.templates import build_message, interpret

TS = "2026-12-16T08:00:00+00:00"


def dev(**kw):
    return DeviceConfig(**{"device_code": "POVU-CW-1", "template": "checkweigher", **kw})


def sample(**fields):
    return {"fields": fields, "ts": TS, "quality": True}


def test_checkweigher_over_under_ok_per_line_and_sku():
    cfg = dev(options={"target": 1000, "under_tol": 5, "over_tol": 10, "sku": "POVU-ALC-1L", "line": "L1"})
    res = [interpret(cfg, sample(weight=w), {})[1][0]["data"]["result"] for w in (990, 1000, 1011, 1010, 995)]
    assert res == ["UNDER", "OK", "OVER", "OK", "OK"]
    assert interpret(cfg, sample(weight=990), {})[1][0]["data"]["sku"] == "POVU-ALC-1L"


def test_filling_machine_tolerance():
    cfg = dev(template="filling_machine", options={"target": 1000, "tolerance_pct": 1})
    r = [interpret(cfg, sample(fill_volume=v), {})[1][0]["data"]["result"] for v in (985, 995, 1020)]
    assert r == ["LOW", "OK", "HIGH"]


def test_weighbridge_pairs_in_and_out_into_ticket():
    cfg = dev(template="weighbridge", options={"direction": "RECEIPT"})
    st = {}
    ev1 = interpret(cfg, sample(weight=18000, plate="KDA 001A", stable=True), st)[1]
    assert ev1[0]["event_type"] == "weighbridge_weigh"
    ev2 = interpret(cfg, {"fields": {"weight": 8000, "plate": "KDA 001A", "stable": True}, "ts": "2026-12-16T09:00:00+00:00"}, st)[1]
    t = ev2[0]
    assert t["event_type"] == "weighbridge_ticket" and t["data"]["net"] == 10000 and t["data"]["gross"] == 18000
    assert st["pending"] == {}
    # unstable weight is ignored
    assert interpret(cfg, sample(weight=5, plate="X", stable=False), {}) == ([], [])


def test_dispatch_direction_swaps_gross_and_tare():
    cfg = dev(template="weighbridge", options={"direction": "DISPATCH"})
    st = {}
    interpret(cfg, sample(weight=7000, plate="KDB 002B"), st)
    t = interpret(cfg, sample(weight=15000, plate="KDB 002B"), st)[1][0]["data"]
    assert (t["gross"], t["tare"], t["net"]) == (15000, 7000, 8000)


def test_meters_vision_lab_rfid_templates():
    r, _ = interpret(dev(template="energy_meter"), sample(value=1234.5), {})
    assert r[0]["metric_name"] == "energy_kwh" and r[0]["unit"] == "kWh"
    assert interpret(dev(template="water_meter"), sample(value=5), {})[0][0]["unit"] == "m3"
    v = interpret(dev(template="vision_inspection"), sample(result="FAIL", defect_code="CAP-MISSING"), {})[1][0]
    assert v["data"] == {**v["data"], "passed": False, "defect_code": "CAP-MISSING"}
    l = interpret(dev(template="lab_instrument"), sample(sample_id="S1", parameter="pH", value=6.8, unit="pH"), {})[1][0]
    assert l["data"]["parameter"] == "pH"
    assert interpret(dev(template="rfid_reader"), sample(tag_id="E200-1", zone="DOCK-1"), {})[1][0]["event_type"] == "rfid_scan"


def test_message_id_is_stable_for_the_same_sample():
    cfg = dev(options={"target": 10})
    a, b = build_message(cfg, sample(weight=10), {}), build_message(cfg, sample(weight=10), {})
    assert a["message_id"] == b["message_id"]
    assert build_message(cfg, sample(weight=11), {})["message_id"] != a["message_id"]


def test_buffer_is_idempotent_and_survives_reopen(tmp_path):
    p = str(tmp_path / "b.sqlite")
    b = EdgeBuffer(p)
    assert b.put({"message_id": "m1"}) and not b.put({"message_id": "m1"})
    b.set_state("k", {"a": 1})
    b.close()
    b = EdgeBuffer(p)
    assert b.size() == 1 and b.get_state("k") == {"a": 1}
    b.ack(["m1"])
    assert b.size() == 0
    b.close()


def test_outage_buffers_then_replays_without_loss_or_duplicates():
    cfg = EdgeConfig(devices=[dev(options={"target": 1000, "under_tol": 5, "over_tol": 5})])
    samples = [{"fields": {"weight": 1000 + i}, "ts": f"2026-12-16T08:00:{i:02d}+00:00", "quality": True} for i in range(5)]
    buf = EdgeBuffer()
    server, up = [], {"v": False}

    async def transport(msgs):
        if not up["v"]:
            raise ConnectionError("internet down")
        out = {}
        for m in msgs:
            out[m["message_id"]] = "duplicate" if m["message_id"] in server else "accepted"
            server.append(m["message_id"]) if m["message_id"] not in server else None
        return out

    c = Collector(cfg, buf, transport, drivers={"POVU-CW-1": FakeDriver(cfg.devices[0], samples)})
    assert asyncio.run(c.poll_due()) == 5
    assert asyncio.run(c.flush()) == 0 and buf.size() == 5      # outage: nothing lost
    up["v"] = True
    assert asyncio.run(c.flush()) == 5 and buf.size() == 0 and len(server) == 5
    # the same samples seen again (collector restarted and re-read a file) are re-queued but the server drops them
    c.drivers["POVU-CW-1"] = FakeDriver(cfg.devices[0], samples)
    c.next_poll["POVU-CW-1"] = 0
    asyncio.run(c.poll_due())
    asyncio.run(c.flush())
    assert len(server) == 5 and buf.size() == 0


def test_device_failure_does_not_stop_other_devices():
    good = dev(device_code="G")
    bad = dev(device_code="B", protocol="modbus_tcp", host="127.0.0.1", port=1)   # nothing listens
    cfg = EdgeConfig(devices=[bad, good])
    c = Collector(cfg, EdgeBuffer(), lambda m: None,
                  drivers={"B": build_driver(bad), "G": FakeDriver(good, [sample(weight=1)])})
    assert asyncio.run(c.poll_due()) == 1 and "B" in c.last_error


# ── protocol simulators ───────────────────────────────────────────────────────

def _run_server(handler):
    async def go():
        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        return srv
    return go


def test_modbus_tcp_driver_against_simulator():
    regs = {100: [0x4248, 0x0000], 102: [18000 >> 16, 18000 & 0xFFFF], 104: [0xFFFE]}   # float32 50.0, uint32 18000, int16 -2

    async def main():
        async def handle(r, w):
            try:
                while True:
                    head = await r.readexactly(12)
                    tid, _, _, unit, func, start, count = struct.unpack(">HHHBBHH", head)
                    words = regs[start][:count]
                    pdu = struct.pack(">BB", func, len(words) * 2) + b"".join(struct.pack(">H", x) for x in words)
                    w.write(struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu)
                    await w.drain()
            except asyncio.IncompleteReadError:
                pass
        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        cfg = dev(template="generic", protocol="modbus_tcp", host="127.0.0.1", port=port, tags=[
            TagConfig(name="temp", address="holding:100:2", data_type="float32"),
            TagConfig(name="count", address="holding:102:2", data_type="uint32", scale=0.5),
            TagConfig(name="delta", address="input:104:1", data_type="int16")])
        out = await build_driver(cfg).poll()
        srv.close()
        return out
    f = asyncio.run(main())[0]["fields"]
    assert f == {"temp": 50.0, "count": 9000.0, "delta": -2}


def test_tcp_ascii_scale_frames():
    async def main():
        async def handle(r, w):
            for line in (b"ST,GS,  1.250kg\r\n", b"US,GS,  1.300kg\r\n", b"noise\r\n"):
                w.write(line)
            await w.drain()
            w.close()
        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        cfg = dev(template="industrial_scale", protocol="tcp_ascii", host="127.0.0.1", port=srv.sockets[0].getsockname()[1],
                  frame_regex=r"(?P<state>ST|US),GS,\s*(?P<weight>[-\d.]+)kg",
                  tags=[TagConfig(name="weight", unit="kg")])
        out = await build_driver(cfg).poll()
        srv.close()
        return cfg, out
    cfg, out = asyncio.run(main())
    assert [s["fields"]["weight"] for s in out] == [1.25, 1.3]
    ev = [interpret(cfg, {**s, "fields": {**s["fields"], "stable": s["fields"]["state"] == "ST"}}, {})[1] for s in out]
    assert len(ev[0]) == 1 and ev[1] == []         # only the stable frame becomes a weighing event


def test_file_drop_csv_lab_instrument(tmp_path):
    (tmp_path / "r1.csv").write_text("sample,param,val,u\nS1,pH,6.8,pH\nS2,Brix,12.1,Bx\n", encoding="utf-8")
    cfg = dev(template="lab_instrument", protocol="file_drop", path=str(tmp_path), tags=[
        TagConfig(name="sample_id", address="sample", data_type="str"), TagConfig(name="parameter", address="param", data_type="str"),
        TagConfig(name="value", address="val"), TagConfig(name="unit", address="u", data_type="str")])
    out = asyncio.run(build_driver(cfg).poll())
    assert [s["fields"]["parameter"] for s in out] == ["pH", "Brix"]
    assert (tmp_path / "processed" / "r1.csv").exists() and asyncio.run(build_driver(cfg).poll()) == []


def test_rest_poll_vision_system():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"inspection": {"ok": "FAIL", "defect": "LABEL-SKEW"}, "ts": TS}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = dev(template="vision_inspection", protocol="rest_poll", path=f"http://127.0.0.1:{srv.server_port}/last", tags=[
            TagConfig(name="result", address="inspection.ok", data_type="str"), TagConfig(name="defect_code", address="inspection.defect", data_type="str")])
        out = asyncio.run(build_driver(cfg).poll())
    finally:
        srv.shutdown()
    ev = interpret(cfg, out[0], {})[1][0]["data"]
    assert ev["passed"] is False and ev["defect_code"] == "LABEL-SKEW"


def test_unknown_protocol_has_no_driver():
    with pytest.raises(ValueError):
        build_driver(dev(protocol="opcua"))
