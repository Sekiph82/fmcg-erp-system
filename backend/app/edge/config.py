"""Edge collector configuration. Loaded from a local JSON file or fetched from the ERP (GET /api/v1/iot/edge/config)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator

TEMPLATES = ("checkweigher", "filling_machine", "industrial_scale", "weighbridge", "energy_meter", "solar_meter",
             "water_meter", "steam_meter", "vision_inspection", "lab_instrument", "rfid_reader", "generic")
PROTOCOLS = ("modbus_tcp", "tcp_ascii", "rest_poll", "file_drop", "fake", "opcua", "modbus_pymodbus", "serial")


class TagConfig(BaseModel):
    name: str = Field(min_length=1, max_length=100)     # logical tag the template understands (weight, plate, kwh ...)
    address: Optional[str] = None                       # modbus: "holding:100:2"; rest: JSON path "a.b"; file_drop: CSV column
    data_type: str = "float"                            # modbus: uint16|int16|uint32|int32|float32 ; others: float|int|str|bool
    scale: float = 1.0
    offset: float = 0.0
    unit: Optional[str] = None


class DeviceConfig(BaseModel):
    device_code: str = Field(min_length=1, max_length=100)
    template: str = "generic"
    protocol: str = "fake"
    host: Optional[str] = None
    port: Optional[int] = None
    path: Optional[str] = None                          # rest URL / file-drop folder
    unit_id: int = 1                                    # modbus unit id
    frame_regex: Optional[str] = None                   # tcp_ascii: named groups become tag values (e.g. (?P<weight>[-\d.]+)\s*kg)
    poll_interval_s: float = Field(5.0, gt=0)
    tags: List[TagConfig] = []
    options: Dict[str, Any] = {}                        # template options: target, tolerance_*, sku, line, direction ...
    machine_id: Optional[str] = None

    @model_validator(mode="after")
    def _industrial_protocols_are_complete(self):
        """Config check for the industrial drivers (the plain ones keep their old leniency)."""
        p, o = self.protocol, self.options or {}
        if p == "opcua":
            if not self.host:
                raise ValueError("opcua needs host (and port, default 4840)")
            if not self.tags or any(not t.address for t in self.tags):
                raise ValueError("opcua: every tag needs address = the NodeId, e.g. ns=2;s=Line1.Weight")
            if o.get("mode", "read") not in ("read", "subscribe"):
                raise ValueError("opcua options.mode must be read or subscribe")
        elif p == "modbus_pymodbus":
            transport = o.get("transport", "tcp")
            if transport not in ("tcp", "rtu", "rtu_over_tcp"):
                raise ValueError("modbus_pymodbus options.transport must be tcp, rtu or rtu_over_tcp")
            if transport == "rtu" and not self.path:
                raise ValueError("modbus rtu needs path = the serial port (e.g. COM3 or /dev/ttyUSB0)")
            if transport != "rtu" and not self.host:
                raise ValueError("modbus tcp needs host")
            if not self.tags:
                raise ValueError("modbus needs at least one tag with address like holding:100:2")
        elif p == "serial":
            if not self.path:
                raise ValueError("serial needs path = the serial port (e.g. COM3, /dev/ttyUSB0) or a pyserial URL")
            if self.frame_regex:
                import re
                try:
                    re.compile(self.frame_regex)
                except re.error as exc:
                    raise ValueError(f"serial frame_regex is not a valid pattern: {exc}")
        return self


class EdgeConfig(BaseModel):
    collector_id: str = "edge-1"
    erp_url: str = "http://localhost:8000"
    buffer_path: str = "edge_buffer.sqlite"
    buffer_max_messages: int = Field(500_000, ge=1000)   # INT-R025: beyond this the oldest buffered messages are dropped (and counted)
    batch_size: int = Field(100, ge=1, le=500)
    flush_interval_s: float = 5.0
    devices: List[DeviceConfig] = []
