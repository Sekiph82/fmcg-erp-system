"""Time the old (reconcile_stock_before.py.txt) and new (app.services.m50_sync) reconcile_stock on the seeded disposable DB.
Usage: python bench_reconcile_stock.py <dbname> [runs]   (run from backend/ so `app` imports; host 127.0.0.1:25432, user postgres)"""
import asyncio, sys, time, os, pathlib, statistics
from decimal import Decimal
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
sys.path.insert(0, os.getcwd())
from app.services import m50_sync

db, runs = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5
src = (pathlib.Path(__file__).parent / "reconcile_stock_before.py.txt").read_text(encoding="utf-8")
ns = {"select": select, "func": func, "Decimal": Decimal, "AsyncSession": object}
exec(src, ns)
old_fn = ns["reconcile_stock"]

async def main():
    eng = create_async_engine(f"postgresql+asyncpg://postgres@127.0.0.1:25432/{db}")
    S = async_sessionmaker(eng, expire_on_commit=False)
    res = {}
    for name, fn in (("old", old_fn), ("new", m50_sync.reconcile_stock)):
        ts = []
        for i in range(runs + 1):
            async with S() as s:
                t = time.perf_counter(); r = await fn(s); ts.append((time.perf_counter() - t) * 1000)
        res[name] = r
        print(f"{name}: first(cold) {ts[0]:.0f} ms, warm runs ms {[round(x) for x in ts[1:]]}, median warm {statistics.median(ts[1:]):.0f} ms")
    o, n = res["old"], res["new"]
    print("keys equal:", list(o) == list(n), "| stock_rows", o["stock_rows"], n["stock_rows"], "| difference_count", o["difference_count"], n["difference_count"],
          "| balanced", o["balanced"], n["balanced"], "| list lengths", len(o["differences"]), len(n["differences"]))
    # every row the new code lists is a real difference with identical strings; the old list is the first 200 in heap order, the new one the first 200 by id
    async with S() as s:
        full = {}
        # old function with the cap lifted (same code, bigger slice) for a full comparison
        full_src = src.replace("diffs[:200]", "diffs")
        ns2 = dict(ns); exec(full_src, ns2); allold = await ns2["reconcile_stock"](s)
    by_id = {d["stock_id"]: d for d in allold["differences"]}
    print("old uncapped difference count:", len(by_id), "== new count:", len(by_id) == n["difference_count"])
    print("new listed rows all identical to old rows:", all(by_id.get(d["stock_id"]) == d for d in n["differences"]))
    print("new listed rows are the 200 lowest ids:", [d["stock_id"] for d in n["differences"]] == sorted(by_id)[:200])
    await eng.dispose()
asyncio.run(main())
