"""M60.G4b edge device drivers against in-process simulators (no real devices, no DB): OPC-UA (asyncua server), Modbus (pymodbus server,
TCP and RTU-over-TCP), serial (pyserial loop://), the config checks and the connection test, and a full
collector pass that turns the readings into buffered ERP messages."""
import asyncio
import socket
import struct

import pytest

pytest.importorskip("asyncua")
pytest.importorskip("pymodbus")
pytest.importorskip("serial")

from app.edge.buffer import EdgeBuffer  # noqa: E402
from app.edge.collector import Collector  # noqa: E402
from app.edge.config import DeviceConfig, EdgeConfig, TagConfig  # noqa: E402
from app.edge.drivers import build_driver, check_connection  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def dev(**kw):
    return DeviceConfig(**{"device_code": "POVU-DEV-1", "template": "generic", **kw})


# ── config checks ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_industrial_config_is_checked():
    ok = dev(protocol="opcua", host="10.0.0.5", tags=[TagConfig(name="weight", address="ns=2;s=Line1.Weight")])
    assert ok.protocol == "opcua"
    for kw in ({"protocol": "opcua", "tags": [TagConfig(name="w", address="ns=2;i=1")]},                             # no host
               {"protocol": "opcua", "host": "h", "tags": [TagConfig(name="w")]},                                  # no NodeId
               {"protocol": "opcua", "host": "h", "tags": [TagConfig(name="w", address="ns=2;i=1")], "options": {"mode": "x"}},
               {"protocol": "modbus_pymodbus", "tags": [TagConfig(name="w", address="holding:0")]},                 # tcp without host
               {"protocol": "modbus_pymodbus", "options": {"transport": "rtu"}, "tags": [TagConfig(name="w", address="holding:0")]},
               {"protocol": "modbus_pymodbus", "host": "h", "options": {"transport": "udp"}, "tags": [TagConfig(name="w", address="holding:0")]},
               {"protocol": "serial"}, {"protocol": "serial", "path": "COM3", "frame_regex": "(unclosed"}):
        with pytest.raises(ValueError):
            dev(**kw)
    assert dev(protocol="serial", path="COM3").protocol == "serial"


# ── OPC-UA ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _opcua_server(port):
    from asyncua import Server
    srv = Server()
    await srv.init()
    srv.set_endpoint(f"opc.tcp://127.0.0.1:{port}/povu/")
    idx = await srv.register_namespace("urn:povu:sim")
    obj = await srv.nodes.objects.add_object(idx, "Line1")
    weight = await obj.add_variable(idx, "Weight", 1000.5)
    plate = await obj.add_variable(idx, "Plate", "KDA 001A")
    await weight.set_writable()
    return srv, idx, weight, plate


@pytest.mark.asyncio
async def test_opcua_read_and_connection_test():
    port = free_port()
    srv, idx, weight, plate = await _opcua_server(port)
    async with srv:
        cfg = dev(protocol="opcua", host="127.0.0.1", port=port, path="povu/", tags=[
            TagConfig(name="weight", address=weight.nodeid.to_string(), unit="kg"), TagConfig(name="plate", address=plate.nodeid.to_string(), data_type="str")])
        s = (await build_driver(cfg).poll())[0]
        assert s["fields"] == {"weight": 1000.5, "plate": "KDA 001A"} and s["quality"] is True
        res = await check_connection(cfg)
        assert res["ok"] and res["fields"] == ["plate", "weight"] and res["latency_ms"] is not None
    bad = await check_connection(dev(protocol="opcua", host="127.0.0.1", port=free_port(), tags=[TagConfig(name="w", address="ns=2;i=1")]), timeout=8)
    assert bad["ok"] is False and bad["detail"]


@pytest.mark.asyncio
async def test_opcua_subscription_delivers_each_change():
    port = free_port()
    srv, idx, weight, _ = await _opcua_server(port)
    async with srv:
        cfg = dev(protocol="opcua", host="127.0.0.1", port=port, path="povu/", options={"mode": "subscribe", "publish_ms": 50}, template="industrial_scale",
                  tags=[TagConfig(name="weight", address=weight.nodeid.to_string())])
        d = build_driver(cfg)
        try:
            await d.poll()                                  # opens the subscription (first notification = current value)
            await asyncio.sleep(0.4)
            await weight.write_value(1010.0)
            await asyncio.sleep(0.4)
            await weight.write_value(1020.25)
            await asyncio.sleep(0.4)
            got = [s["fields"]["weight"] for s in await d.poll()]
            assert got[0] == 1000.5 and got[-2:] == [1010.0, 1020.25]
            assert await d.poll() == []                     # nothing new since the last poll
        finally:
            await d.close()


# ── Modbus (pymodbus simulator) ───────────────────────────────────────────────────────────────────────────────────

async def _modbus_server(port, framer):
    from pymodbus.datastore import ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext
    from pymodbus.server import ModbusTcpServer
    f = struct.unpack(">HH", struct.pack(">f", 1234.5))
    hr = ModbusSequentialDataBlock(1, [0] * 100 + [f[0], f[1], 42, 0xFFFE] + [0] * 20)         # 100-101 float32, 102 uint16, 103 int16 -2
    ctx = ModbusServerContext(devices=ModbusDeviceContext(hr=hr, ir=ModbusSequentialDataBlock(1, [7] * 10), co=ModbusSequentialDataBlock(1, [0, 1, 0, 0]),
                                                          di=ModbusSequentialDataBlock(1, [1, 0, 0, 0])), single=True)
    srv = ModbusTcpServer(ctx, framer=framer, address=("127.0.0.1", port))
    task = asyncio.create_task(srv.serve_forever())
    for _ in range(50):
        await asyncio.sleep(0.05)
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            continue
    return srv, task


@pytest.mark.parametrize("transport,framer_name", [("tcp", "SOCKET"), ("rtu_over_tcp", "RTU")])
@pytest.mark.asyncio
async def test_modbus_pymodbus_reads_registers_coils_and_word_order(transport, framer_name):
    from pymodbus.framer import FramerType
    port = free_port()
    srv, task = await _modbus_server(port, getattr(FramerType, framer_name))
    try:
        tags = [TagConfig(name="weight", address="holding:100:2", data_type="float32", unit="kg"), TagConfig(name="count", address="holding:102", data_type="uint16"),
                TagConfig(name="temp", address="holding:103", data_type="int16", scale=0.1), TagConfig(name="ir", address="input:2", data_type="uint16"),
                TagConfig(name="run", address="coil:1"), TagConfig(name="alarm", address="discrete:0")]
        cfg = dev(protocol="modbus_pymodbus", host="127.0.0.1", port=port, options={"transport": transport}, tags=tags, unit_id=1)
        s = (await build_driver(cfg).poll())[0]
        assert s["fields"]["weight"] == 1234.5 and s["fields"]["count"] == 42 and s["fields"]["ir"] == 7
        assert s["fields"]["temp"] == pytest.approx(-0.2) and s["fields"]["run"] is True and s["fields"]["alarm"] is True
        swapped = dev(protocol="modbus_pymodbus", host="127.0.0.1", port=port, options={"transport": transport, "word_order": "little"},
                      tags=[TagConfig(name="w", address="holding:100:2", data_type="float32")])
        assert (await build_driver(swapped).poll())[0]["fields"]["w"] != 1234.5
        res = await check_connection(cfg)
        assert res["ok"] and "weight" in res["fields"]
    finally:
        await srv.shutdown()
        task.cancel()


@pytest.mark.asyncio
async def test_modbus_failures_are_reported_not_hidden():
    res = await check_connection(dev(protocol="modbus_pymodbus", host="127.0.0.1", port=free_port(), tags=[TagConfig(name="w", address="holding:0")]), timeout=10)
    assert res["ok"] is False and res["detail"]
    from pymodbus.framer import FramerType
    port = free_port()
    srv, task = await _modbus_server(port, FramerType.SOCKET)
    try:
        res = await check_connection(dev(protocol="modbus_pymodbus", host="127.0.0.1", port=port, tags=[TagConfig(name="w", address="holding:5000")]), timeout=10)
        assert res["ok"] is False and "modbus" in res["detail"].lower()
    finally:
        await srv.shutdown()
        task.cancel()


# ── serial (pyserial) ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_serial_loop_scale_frames_and_barcode_scanner():
    scale = dev(protocol="serial", path="loop://", template="industrial_scale", frame_regex=r"(?P<stable>ST),GS,\s*(?P<weight>[-+]?\d+\.\d+)\s*kg",
                options={"request": "ST,GS,  12.50 kg\r\nUS,GS,  12.55 kg\r\nST,GS,  13.00 kg\r\n", "eol": "\\r\\n", "idle_timeout": 0.3},
                tags=[TagConfig(name="weight", data_type="float", unit="kg"), TagConfig(name="stable", data_type="bool")])
    samples = await build_driver(scale).poll()
    assert [s["fields"]["weight"] for s in samples] == [12.5, 13.0]                  # the US (unstable) frame does not match the pattern
    code = dev(protocol="serial", path="loop://", frame_regex=r"(?P<barcode>\d{13})", options={"request": "6161100000017\r6161100000024\r", "eol": "\\r", "idle_timeout": 0.3},
               tags=[TagConfig(name="barcode", data_type="str")])
    assert [s["fields"]["barcode"] for s in await build_driver(code).poll()] == ["6161100000017", "6161100000024"]
    res = await check_connection(scale)
    assert res["ok"] and res["fields"] == ["stable", "weight"]
    nothing = dev(protocol="serial", path="loop://", frame_regex=r"(?P<weight>\d+)", options={"idle_timeout": 0.2}, tags=[TagConfig(name="weight")])
    res = await check_connection(nothing)
    assert res["ok"] is False and "nothing readable" in res["detail"]
    missing = await check_connection(dev(protocol="serial", path="COM_DOES_NOT_EXIST_99", options={"idle_timeout": 0.2}))
    assert missing["ok"] is False and missing["detail"]


# ── end to end: a simulated checkweigher on OPC-UA through the collector into the buffer ─────────────────────────────

@pytest.mark.asyncio
async def test_collector_turns_opcua_and_serial_readings_into_erp_messages(tmp_path):
    port = free_port()
    srv, idx, weight, _ = await _opcua_server(port)
    sent = []

    async def transport(msgs):
        sent.extend(msgs)
        return {m["message_id"]: "accepted" for m in msgs}
    async with srv:
        cw = dev(device_code="POVU-CW-OPC", template="checkweigher", protocol="opcua", host="127.0.0.1", port=port, path="povu/",
                 options={"target": 1000, "under_tol": 5, "over_tol": 10, "sku": "POVU-ALC-1L"}, tags=[TagConfig(name="weight", address=weight.nodeid.to_string())])
        sc = dev(device_code="POVU-SC-1", template="industrial_scale", protocol="serial", path="loop://", frame_regex=r"(?P<weight>\d+\.\d+) kg",
                 options={"request": "55.5 kg\r\n", "eol": "\\r\\n", "idle_timeout": 0.3}, tags=[TagConfig(name="weight", unit="kg")])
        col = Collector(EdgeConfig(devices=[cw, sc]), EdgeBuffer(str(tmp_path / "b.sqlite")), transport)
        assert await col.poll_due() >= 2
        assert await col.flush() >= 2
    by = {m["device_code"]: m for m in sent}
    assert by["POVU-CW-OPC"]["events"][0]["data"]["result"] == "OK" and by["POVU-CW-OPC"]["events"][0]["data"]["sku"] == "POVU-ALC-1L"
    assert by["POVU-SC-1"]["readings"][0]["value"] == 55.5 and col.last_error is None
