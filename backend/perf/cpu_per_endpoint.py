"""CPU cost (process_time, not wall) per mix endpoint, in-process ASGI, weighted by the driver mix: shows what bounds one worker.
M52_TOKEN=... PYTHONPATH=. python perf/cpu_per_endpoint.py"""
import asyncio, os, sys, time
import httpx
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "load_driver.py")).read().split("def pct")[0]
ns = {}; exec(src, ns)

async def main():
    from app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", headers={"Cookie": "erp_access_token=" + os.environ["M52_TOKEN"]}, timeout=120) as c:
        rows = []
        for cls, w, m, path, params in [x for x in ns["MIX"] if x[2] == "GET"]:
            await c.get(ns["P"] + path, params=params)
            t0, w0 = time.process_time(), time.perf_counter()
            for _ in range(8): r = await c.get(ns["P"] + path, params=params)
            cpu, wall = (time.process_time() - t0) / 8 * 1000, (time.perf_counter() - w0) / 8 * 1000
            rows.append((cls, w, path, r.status_code, cpu, wall))
        tw = sum(r[1] for r in rows)
        for cls, w, path, st, cpu, wall in sorted(rows, key=lambda r: -r[1] * r[4]):
            print(f"{st} w={w:2d} cpu={cpu:7.1f}ms wall={wall:7.1f}ms weighted_cpu_share={w*cpu/sum(x[1]*x[4] for x in rows)*100:4.1f}%  {cls:9} {path}")
        print(f"mix-weighted CPU per request: {sum(x[1]*x[4] for x in rows)/tw:.1f} ms -> single-core ceiling {1000/(sum(x[1]*x[4] for x in rows)/tw):.1f} req/s")
asyncio.run(main())
