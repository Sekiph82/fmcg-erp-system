"""Post-run data-integrity check: counts/sums equal the seed manifest (+ driver writes), no orphans, no duplicate keys.
python perf/integrity_check.py --dsn postgresql://... --manifest seed_manifest.json --writes N [--out integrity.json]
Exit code 1 on any failure."""
import argparse, asyncio, json
import asyncpg


async def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dsn", required=True); ap.add_argument("--manifest", required=True)
    ap.add_argument("--writes", type=int, default=0, help="successful POST /crm-contacts count reported by the driver (all phases, incl. warm-up)")
    ap.add_argument("--field-orders", type=int, default=0, help="field_orders_ok reported by profile_driver.py (DRAFT orders, offline_id 'field:pfk-...')")
    ap.add_argument("--out"); a = ap.parse_args()
    m = json.load(open(a.manifest)); con = await asyncpg.connect(a.dsn); checks = []

    def rec(name, ok, detail): checks.append({"check": name, "ok": bool(ok), "detail": detail})

    # driver writes are POST /crm-contacts rows tagged notes='m52-perf-write'; a request that timed out client-side may still have been
    # committed, so the tagged count must be >= the successes the driver saw (nothing lost) and the seed rows must be untouched.
    tagged = await con.fetchval("select count(*) from crm_contacts where notes='m52-perf-write'")
    rec("driver writes not lost", tagged >= a.writes, f"driver saw {a.writes} successful writes, DB has {tagged} tagged rows")
    # profile_driver.py field orders: DRAFT sales orders (no invoice, no stock move) tagged offline_id 'field:pfk-%'; same rule as above
    pf = "s.offline_id like 'field:pfk-%'"
    fo = await con.fetchval(f"select count(*) from sales_orders s where {pf}")
    fl = await con.fetchval(f"select count(*) from so_lines l join sales_orders s on s.id=l.so_id where {pf}")
    rec("profile field orders not lost", fo >= a.field_orders, f"driver saw {a.field_orders} successful field orders, DB has {fo} tagged orders")
    extra = {"crm_contacts": tagged, "sales_orders": fo, "so_lines": fl}
    for t, n in m["counts"].items():
        got = await con.fetchval(f"select count(*) from {t}") - extra.get(t, 0)
        rec(f"count {t} (seed rows)", got == n, f"expected {n}, got {got}")
    for k, sql in {"invoice_total": "select sum(total_amount) from invoices", "invoice_paid": "select sum(paid_amount) from invoices",
                   "stock_on_hand": "select sum(quantity_on_hand) from stocks", "movement_qty": "select sum(quantity) from stock_movements",
                   "so_line_qty": f"select sum(l.ordered_quantity) from so_lines l join sales_orders s on s.id=l.so_id where coalesce(s.offline_id, '') not like 'field:pfk-%'"}.items():
        got = str(await con.fetchval(sql)); rec(f"sum {k}", got == m["sums"][k], f"expected {m['sums'][k]}, got {got}")
    for name, sql in {
        "orphan invoices (so)": "select count(*) from invoices i left join sales_orders s on s.id=i.so_id where s.id is null",
        "orphan invoices (customer)": "select count(*) from invoices i left join customers c on c.id=i.customer_id where c.id is null",
        "orphan so_lines": "select count(*) from so_lines l left join sales_orders s on s.id=l.so_id where s.id is null",
        "orphan crm_activities": "select count(*) from crm_activities a left join crm_records r on r.id=a.crm_record_id where r.id is null",
        "duplicate order_no": "select count(*) from (select order_no from sales_orders group by 1 having count(*)>1) x",
        "duplicate invoice_no": "select count(*) from (select invoice_no from invoices group by 1 having count(*)>1) x",
        "duplicate contact email": "select count(*) from (select lower(email) from crm_contacts where email is not null group by 1 having count(*)>1) x",
        "invoice paid > total": "select count(*) from invoices where paid_amount > total_amount",
        "negative stock": "select count(*) from stocks where quantity_on_hand < 0",
    }.items():
        v = await con.fetchval(sql); rec(name, v == 0, f"{v} offending rows")
    bad = [c for c in checks if not c["ok"]]
    res = {"passed": len(checks) - len(bad), "failed": len(bad), "checks": checks}
    print(json.dumps({"passed": res["passed"], "failed": res["failed"], "failures": bad}, indent=1))
    if a.out: json.dump(res, open(a.out, "w"), indent=1)
    raise SystemExit(1 if bad else 0)


asyncio.run(main())
