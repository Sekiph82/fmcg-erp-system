"""M60 INT-R025: edge collector hardening, against in-process simulators (no real devices, no DB).

- `--test-connections` crashed on every start (it read args.check_connections).
- The SQLite buffer had no size cap and used the rollback journal; a failing put (disk full) escaped the poll and stopped the loop.
- Modbus TCP accepted an answer to another request (no transaction id check).
- A serial frame cut off without its terminator was parsed as a reading (a half weight).
- An OPC-UA subscription that lost its server returned "nothing new" for ever; it now reports the loss and subscribes again."""
import asyncio
import json
import socket
import sqlite3
import struct
import sys

import pytest

from app.edge.buffer import EdgeBuffer
from app.edge.collector import Collector
from app.edge.config import DeviceConfig, EdgeConfig, TagConfig
from app.edge.drivers import FakeDriver, build_driver


def dev(**kw):
    return DeviceConfig(**{"device_code": "POVU-EDGE-1", "template": "generic", **kw})


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_test_connections_flag_runs_the_check_and_exits(tmp_path, monkeypatch, capsys):
    from app.edge import collector
    cfg = tmp_path / "edge.json"
    cfg.write_text(json.dumps({"collector_id": "edge-1", "devices": [{"device_code": "POVU-FAKE-1", "protocol": "fake"}]}))
    monkeypatch.setattr(sys, "argv", ["collector", "--config", str(cfg), "--test-connections"])
    with pytest.raises(SystemExit) as e:
        collector.main()
    assert e.value.code == 1                                        # a fake device sends nothing: reported, not a crash
    out = json.loads(capsys.readouterr().out)
    assert out["POVU-FAKE-1"]["ok"] is False and "nothing readable" in out["POVU-FAKE-1"]["detail"]


def test_buffer_uses_wal_is_capped_and_counts_what_it_dropped(tmp_path):
    b = EdgeBuffer(str(tmp_path / "q.sqlite"), max_messages=3)
    assert b.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    for i in range(5):
        assert b.put({"message_id": f"m{i}", "device_code": "POVU-EDGE-1", "readings": []}) is True
    assert b.size() == 3 and [m["message_id"] for m in b.peek(10)] == ["m2", "m3", "m4"]      # the oldest go first
    assert b.dropped() == 2
    assert b.put({"message_id": "m4"}) is False and b.dropped() == 2                            # a duplicate is not a drop
    b.close()


def test_a_failing_buffer_write_does_not_stop_the_poll_loop():
    class FullDisk(EdgeBuffer):
        def put(self, message):
            raise sqlite3.OperationalError("database or disk is full")
    d = dev(device_code="POVU-CW-1", template="checkweigher", options={"target": 500})
    c = Collector(EdgeConfig(devices=[d]), FullDisk(), transport=None,
                  drivers={"POVU-CW-1": FakeDriver(d, [{"fields": {"weight": 501}, "ts": "2026-12-17T08:00:00+00:00", "quality": True}])})
    assert asyncio.run(c.poll_device(d)) == 0
    assert "disk is full" in c.last_error


def test_modbus_tcp_refuses_an_answer_to_another_request():
    async def main():
        async def handle(r, w):
            head = await r.readexactly(12)
            tid, _, _, unit, func, start, count = struct.unpack(">HHHBBHH", head)
            pdu = struct.pack(">BBH", func, 2, 42)
            w.write(struct.pack(">HHHB", tid + 7, 0, len(pdu) + 1, unit) + pdu)                  # a stale / foreign transaction id
            await w.drain()
        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        try:
            await build_driver(dev(protocol="modbus_tcp", host="127.0.0.1", port=port,
                                   tags=[TagConfig(name="count", address="holding:1:1", data_type="uint16")])).poll()
        finally:
            srv.close()
    with pytest.raises(IOError, match="transaction"):
        asyncio.run(main())


@pytest.mark.asyncio
async def test_serial_frame_without_its_terminator_is_not_a_reading():
    pytest.importorskip("serial")
    scale = dev(protocol="serial", path="loop://", template="industrial_scale", frame_regex=r"(?P<weight>[-+]?\d+\.\d+)",
                options={"request": "12.50\r\n13.0", "eol": "\\r\\n", "idle_timeout": 0.3},       # "13.0" of "13.05": cut off
                tags=[TagConfig(name="weight", data_type="float", unit="kg")])
    samples = await build_driver(scale).poll()
    assert [s["fields"]["weight"] for s in samples] == [12.5]                     # "13.0" was cut off mid-frame: dropped


async def _opcua_server(port):
    from asyncua import Server
    srv = Server()
    await srv.init()
    srv.set_endpoint(f"opc.tcp://127.0.0.1:{port}/povu/")
    idx = await srv.register_namespace("urn:povu:r025")
    obj = await srv.nodes.objects.add_object(idx, "Scale")
    weight = await obj.add_variable(f"ns={idx};s=Scale.Weight", "Weight", 1000.5)
    await weight.set_writable()
    return srv, weight


@pytest.mark.asyncio
async def test_opcua_subscription_reports_a_lost_server_and_subscribes_again():
    pytest.importorskip("asyncua")
    port = free_port()
    srv, weight = await _opcua_server(port)
    await srv.start()
    cfg = dev(protocol="opcua", host="127.0.0.1", port=port, path="povu/", options={"mode": "subscribe", "publish_ms": 50},
              tags=[TagConfig(name="weight", address=weight.nodeid.to_string())])
    d = build_driver(cfg)
    try:
        await d.poll()
        await asyncio.sleep(0.4)
        assert [s["fields"]["weight"] for s in await d.poll()] == [1000.5]
        await srv.stop()                                                          # the PLC restarts
        await asyncio.sleep(0.5)
        with pytest.raises(IOError, match="OPC-UA connection lost"):
            await d.poll()
        srv2, weight2 = await _opcua_server(port)
        await srv2.start()
        try:
            await weight2.write_value(1001.25)
            await d.poll()                                                        # subscribes again
            await asyncio.sleep(0.5)
            assert [s["fields"]["weight"] for s in await d.poll()][-1:] == [1001.25]
        finally:
            await d.close()
            await srv2.stop()
    finally:
        await d.close()


def test_a04_meter_template_gives_the_meter_unit_only_to_the_meter_reading():
    """Own audit A04: every numeric field of a meter got the meter's unit (a voltage arrived as kWh). Other fields now carry only
    the unit configured for their tag."""
    from app.edge.config import DeviceConfig
    from app.edge.templates import interpret
    cfg = DeviceConfig(device_code="POVU-EM-1", template="energy_meter")
    r, _ = interpret(cfg, {"fields": {"reading": 1234.5, "voltage": 230, "export_kwh": 12}, "ts": "2026-12-17T08:00:00+03:00",
                           "quality": True}, {})
    units = {x["metric_name"]: x["unit"] for x in r}
    assert units == {"energy_kwh": "kWh", "voltage": None, "export_kwh": None}, units
