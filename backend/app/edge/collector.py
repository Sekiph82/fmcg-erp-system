"""Edge collector process: `python -m app.edge.collector --config edge.json` (token in env EDGE_API_TOKEN).

Loop: poll each device on its interval -> templates -> SQLite buffer -> POST to the ERP in batches. When the ERP is
unreachable messages stay in the buffer and are resent (same ids) when it is back."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.edge.buffer import EdgeBuffer
from app.edge.config import DeviceConfig, EdgeConfig
from app.edge.drivers import Driver, build_driver
from app.edge.templates import build_message

log = logging.getLogger("edge")
Transport = Callable[[List[dict]], Awaitable[Dict[str, str]]]   # messages -> {message_id: accepted|duplicate|rejected}


def http_transport(cfg: EdgeConfig, token: str) -> Transport:
    async def send(messages: List[dict]) -> Dict[str, str]:
        import httpx
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(cfg.erp_url.rstrip("/") + "/api/v1/iot/edge/ingest",
                                  json={"collector_id": cfg.collector_id, "items": messages},
                                  headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
            return {x["message_id"]: x["status"] for x in r.json()["results"]}
    return send


async def fetch_remote_config(erp_url: str, token: str, collector_id: str) -> EdgeConfig:
    import httpx
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.get(erp_url.rstrip("/") + "/api/v1/iot/edge/config", params={"collector_id": collector_id},
                             headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        data = r.json()
    return EdgeConfig(collector_id=collector_id, erp_url=erp_url, devices=[DeviceConfig(**d) for d in data["devices"]])


class Collector:
    def __init__(self, cfg: EdgeConfig, buffer: EdgeBuffer, transport: Transport,
                 drivers: Optional[Dict[str, Driver]] = None):
        self.cfg, self.buffer, self.transport = cfg, buffer, transport
        self.states = {d.device_code: buffer.get_state("dev:" + d.device_code) or {} for d in cfg.devices}
        self.drivers = drivers or {d.device_code: build_driver(d, self.states[d.device_code]) for d in cfg.devices}
        self.next_poll = {d.device_code: 0.0 for d in cfg.devices}
        self.last_error: Optional[str] = None

    async def poll_device(self, dev: DeviceConfig) -> int:
        """One poll of one device; failures never stop the loop. Returns messages queued."""
        queued = 0
        try:
            samples = await self.drivers[dev.device_code].poll()
        except Exception as exc:  # device offline, wrong address, bad frame
            self.last_error = f"{dev.device_code}: {exc}"[:300]
            log.warning("poll %s failed: %s", dev.device_code, exc)
            return 0
        state = self.states[dev.device_code]
        try:
            for s in samples:
                msg = build_message(dev, s, state)
                if msg and self.buffer.put(msg):
                    queued += 1
            self.buffer.set_state("dev:" + dev.device_code, state)
        except Exception as exc:  # INT-R025: buffer write failed (disk full, locked file): report it, keep polling the others
            self.last_error = f"buffer: {exc}"[:300]
            log.error("buffering %s failed: %s", dev.device_code, exc)
        return queued

    async def poll_due(self, now: Optional[float] = None) -> int:
        now = time.monotonic() if now is None else now
        total = 0
        for dev in self.cfg.devices:
            if now >= self.next_poll[dev.device_code]:
                self.next_poll[dev.device_code] = now + dev.poll_interval_s
                total += await self.poll_device(dev)
        return total

    async def flush(self) -> int:
        """Send buffered messages; confirmed ones (accepted/duplicate/rejected) leave the queue. Returns messages confirmed."""
        confirmed = 0
        while True:
            batch = self.buffer.peek(self.cfg.batch_size)
            if not batch:
                return confirmed
            try:
                results = await self.transport(batch)
            except Exception as exc:  # ERP or network down: keep everything for the next attempt
                self.buffer.fail([m["message_id"] for m in batch], str(exc))
                self.last_error = f"erp: {exc}"[:300]
                return confirmed
            done = [m["message_id"] for m in batch if results.get(m["message_id"]) in ("accepted", "duplicate", "rejected")]
            if not done:
                return confirmed
            self.buffer.ack(done)
            confirmed += len(done)
            if len(done) < len(batch):
                return confirmed

    async def run(self, stop: Optional[asyncio.Event] = None) -> None:
        stop = stop or asyncio.Event()
        next_flush = 0.0
        try:
            while not stop.is_set():
                await self.poll_due()
                if time.monotonic() >= next_flush:
                    await self.flush()
                    next_flush = time.monotonic() + self.cfg.flush_interval_s
                await asyncio.sleep(0.2)
        finally:
            for d in self.drivers.values():                       # close kept connections (OPC-UA subscriptions)
                await d.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="POVU factory edge collector")
    ap.add_argument("--config", help="local JSON config (EdgeConfig); omit to fetch the device list from the ERP")
    ap.add_argument("--erp-url", default=os.environ.get("EDGE_ERP_URL"))
    ap.add_argument("--collector-id", default=os.environ.get("EDGE_COLLECTOR_ID", "edge-1"))
    ap.add_argument("--test-connections", action="store_true", help="read every configured device once, print the result and exit")
    args = ap.parse_args()
    token = os.environ.get("EDGE_API_TOKEN", "")
    logging.basicConfig(level=logging.INFO)
    if args.config:
        with open(args.config, encoding="utf-8") as fh:
            cfg = EdgeConfig(**json.load(fh))
    else:
        cfg = asyncio.run(fetch_remote_config(args.erp_url, token, args.collector_id))
    if args.erp_url:
        cfg.erp_url = args.erp_url
    if args.test_connections:
        from app.edge.drivers import check_connection
        results = {d.device_code: asyncio.run(check_connection(d)) for d in cfg.devices}
        print(json.dumps(results, indent=2))
        raise SystemExit(0 if all(r["ok"] for r in results.values()) else 1)
    collector = Collector(cfg, EdgeBuffer(cfg.buffer_path, max_messages=cfg.buffer_max_messages), http_transport(cfg, token))
    asyncio.run(collector.run())


if __name__ == "__main__":
    main()
