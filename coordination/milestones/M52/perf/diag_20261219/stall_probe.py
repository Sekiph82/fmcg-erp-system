# 25 concurrent clients for N s against the running perf web tier; logs every request (start, end, path, status, server process time)
import asyncio, json, os, random, sys, time
import httpx
BASE = "http://127.0.0.1:8252"; P = "/api/v1"; N = int(sys.argv[2]); OUT = sys.argv[1]
PATHS = ["/finance/reports/receivables", "/sales/invoices/", "/sales/orders/", "/crm/leads", "/dashboard/summary", "/inventory/stock", "/crm-contacts"]
rows = []
async def user(c, end):
    while time.time() < end:
        p = random.choice(PATHS) if random.random() > 0.15 else "/health"
        url = BASE + (p if p == "/health" else P + p)
        t0 = time.time()
        try:
            r = await c.get(url, timeout=60); st = r.status_code; srv = r.headers.get("x-process-time")
        except Exception as e:
            st = type(e).__name__; srv = None
        rows.append((round(t0, 3), round(time.time() - t0, 3), p, st, srv))
        await asyncio.sleep(random.uniform(0.2, 1.0))
async def main():
    h = {"Authorization": "Bearer " + os.environ["M52_TOKEN"]}
    async with httpx.AsyncClient(headers=h, limits=httpx.Limits(max_connections=40)) as c:
        end = time.time() + N
        await asyncio.gather(*[user(c, end) for _ in range(25)])
    json.dump(rows, open(OUT, "w"))
    slow = sorted([r for r in rows if r[1] > 3], key=lambda r: r[0])
    print(len(rows), "requests;", len(slow), "over 3 s")
    for r in slow[:30]: print(r)
asyncio.run(main())
