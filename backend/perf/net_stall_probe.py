"""Re-score 27 item 1: tell a host-to-database network stall from an application stall during a perf run.

Runs next to the load: every 100 ms one `SELECT 1` over the same TCP address the API uses (DSN, through Docker Desktop's port
forward on the laptop) and one Redis PING (REDIS_URL), each with its own timestamp. A round trip over --slow-ms is written as a JSON
line {probe, start, ms}. Pair it with an in-container probe that does not cross the port forward (unix socket, see
perf/net_stall_inside.sh). If the API pauses while this host probe pauses too and the inside probe does not, the pause is in the
host/VM network path, not in the ERP. Stops after --seconds. Synthetic perf database only.
Usage: python perf/net_stall_probe.py --dsn postgresql://user@127.0.0.1:25432/m52_perf --redis redis://127.0.0.1:46380/13 \
       --seconds 900 --out probe.jsonl
"""
import argparse
import asyncio
import json
import time
from datetime import datetime, timezone


async def pg_loop(dsn: str, until: float, slow_ms: float, out) -> dict:
    import asyncpg
    conn = await asyncpg.connect(dsn)
    n = slow = 0
    worst = 0.0
    try:
        while time.monotonic() < until:
            t0 = time.monotonic(); start = datetime.now(timezone.utc).isoformat()
            await conn.fetchval("SELECT 1")
            ms = (time.monotonic() - t0) * 1000; n += 1; worst = max(worst, ms)
            if ms > slow_ms:
                slow += 1; out.write(json.dumps({"probe": "pg_tcp", "start": start, "ms": round(ms, 1)}) + "\n"); out.flush()
            await asyncio.sleep(0.1)
    finally:
        await conn.close()
    return {"probe": "pg_tcp", "n": n, "slow": slow, "worst_ms": round(worst, 1)}


async def redis_loop(url: str, until: float, slow_ms: float, out) -> dict:
    import redis.asyncio as redis
    r = redis.from_url(url, socket_timeout=30)
    n = slow = 0
    worst = 0.0
    try:
        while time.monotonic() < until:
            t0 = time.monotonic(); start = datetime.now(timezone.utc).isoformat()
            await r.ping()
            ms = (time.monotonic() - t0) * 1000; n += 1; worst = max(worst, ms)
            if ms > slow_ms:
                slow += 1; out.write(json.dumps({"probe": "redis_tcp", "start": start, "ms": round(ms, 1)}) + "\n"); out.flush()
            await asyncio.sleep(0.1)
    finally:
        await r.aclose()
    return {"probe": "redis_tcp", "n": n, "slow": slow, "worst_ms": round(worst, 1)}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--redis", default="")
    ap.add_argument("--seconds", type=float, default=900)
    ap.add_argument("--slow-ms", type=float, default=500)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    until = time.monotonic() + a.seconds
    with open(a.out, "w", encoding="utf-8", newline="\n") as out:
        jobs = [pg_loop(a.dsn, until, a.slow_ms, out)] + ([redis_loop(a.redis, until, a.slow_ms, out)] if a.redis else [])
        for s in await asyncio.gather(*jobs):
            out.write(json.dumps({"summary": s}) + "\n")
            print(json.dumps(s))


if __name__ == "__main__":
    asyncio.run(main())
