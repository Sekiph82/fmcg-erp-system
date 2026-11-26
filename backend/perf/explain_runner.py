"""EXPLAIN (ANALYZE, BUFFERS) the hot-path queries of the M52 perf mix against the seeded disposable DB.
python perf/explain_runner.py --dsn postgresql://postgres@127.0.0.1:25432/m52_perf --out explain_before.json
Each query runs 1 warm-up + 3 measured; the report keeps the best execution time, buffers and whether a Seq Scan / external sort
was used. Query texts mirror the SQL the ORM emits for the endpoints named in the label."""
import argparse, asyncio, json
import asyncpg

Q = {
 "crm list: records newest first (GET /crm/records)": "select * from crm_records order by created_at desc limit 50",
 "crm list: open leads newest first (GET /crm/leads?status=OPEN)": "select * from crm_records where record_type='LEAD' and status='OPEN' order by created_at desc limit 50",
 "crm activities: global list by due date (GET /crm/activities)": "select * from crm_activities order by due_datetime asc limit 200",
 "crm activities: one record (record 360 / timeline)": "select * from crm_activities where crm_record_id=(select id from crm_records order by lead_code offset 777 limit 1) order by due_datetime asc limit 200",
 "crm activities: overdue planned (CRM dashboard)": "select count(id) from crm_activities where due_datetime < now() and result_status='PLANNED'",
 "crm contacts: list by name (GET /crm-contacts)": "select * from crm_contacts order by full_name limit 50",
 "crm contacts: search ilike (GET /crm-contacts?q=)": "select * from crm_contacts where full_name ilike '%Contact 4%' or email ilike '%Contact 4%' or phone ilike '%Contact 4%' order by full_name limit 50",
 "search: customers ilike (GET /search/)": "select id,name from customers where name ilike '%Outlet 1234%' limit 6",
 "search: sales order no ilike": "select id,order_no from sales_orders where order_no ilike '%0001234%' limit 6",
 "search: invoice no ilike": "select id,invoice_no from invoices where invoice_no ilike '%0001234%' limit 6",
 "sales: orders newest first (GET /sales/orders/)": "select * from sales_orders order by order_date desc, created_at desc limit 50",
 "sales: invoices by due date (GET /sales/invoices/)": "select * from invoices order by due_date, invoice_date desc limit 50",
 "sales: invoices of one customer": "select * from invoices where customer_id=(select id from customers order by code offset 1000 limit 1)",
 "finance: open receivables (GET /finance/reports/receivables)": "select * from invoices where status in ('ISSUED','PARTIALLY_PAID','OVERDUE') order by due_date",
 "finance: open receivables first page, limit 500 (after T005 pagination)": "select * from invoices where status in ('ISSUED','PARTIALLY_PAID','OVERDUE') order by due_date, id limit 500",
 "warehouse: movements of one warehouse (GET /inventory/movements?warehouse_id=)": "select * from stock_movements where source_warehouse_id=(select id from warehouses order by code limit 1) or destination_warehouse_id=(select id from warehouses order by code limit 1) order by movement_date desc limit 50",
 "warehouse: movements newest first": "select * from stock_movements order by movement_date desc limit 50",
 "warehouse: stock of one warehouse (GET /inventory/stock?warehouse_id=)": "select * from stocks where warehouse_id=(select id from warehouses order by code limit 1) limit 50",
 "warehouse: stock of one product": "select * from stocks where product_id=(select id from products order by sku offset 10 limit 1)",
 "sync: stock ledger by destination (data-sync/reconcile/stock)": "select destination_warehouse_id, product_id, material_id, lot_id, sum(quantity) from stock_movements where destination_warehouse_id is not null group by 1,2,3,4",
 "dashboard: CRM open pipeline rows (GET /crm/dashboard)": "select expected_revenue, probability_pct from crm_records where status='OPEN'",
 "dashboard: CRM open pipeline sum (set-based replacement)": "select coalesce(sum(expected_revenue*probability_pct/100),0) from crm_records where status='OPEN'",
 "dashboard: avg order value (GET /analytics/sales)": "select avg((select coalesce(sum(l.ordered_quantity*l.unit_price*(1-l.discount_pct)*(1+l.tax_rate)),0) from so_lines l where l.so_id=o.id)) from sales_orders o where o.order_date >= date '2026-10-28' and o.status not in ('CANCELLED','DRAFT')",
 "report: web events last 30 days (GET /web-analytics/summary)": "select * from web_events where occurred_at >= timestamptz '2026-10-27' order by occurred_at limit 200000",
}

async def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dsn", required=True); ap.add_argument("--out", required=True); a = ap.parse_args()
    con = await asyncpg.connect(a.dsn); await con.execute("SET max_parallel_workers_per_gather=2")
    res = {}
    for name, sql in Q.items():
        best = None
        for i in range(4):
            raw = await con.fetchval("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)
            plan = json.loads(raw)[0]
            if i and (best is None or plan["Execution Time"] < best["Execution Time"]): best = plan
        def walk(n, acc):
            acc.append(n)
            for c in n.get("Plans", []): walk(c, acc)
            return acc
        nodes = walk(best["Plan"], [])
        res[name] = {"ms": round(best["Execution Time"], 2), "planning_ms": round(best["Planning Time"], 2),
                     "shared_hit": best["Plan"].get("Shared Hit Blocks", 0), "shared_read": best["Plan"].get("Shared Read Blocks", 0),
                     "seq_scans": [f"{n['Relation Name']} (rows={n.get('Actual Rows')}x{n.get('Actual Loops')})" for n in nodes if n["Node Type"] in ("Seq Scan", "Parallel Seq Scan")],
                     "index_scans": [n.get("Index Name") for n in nodes if "Index" in n["Node Type"] and n.get("Index Name")],
                     "sort_disk": any(n.get("Sort Space Type") == "Disk" for n in nodes), "sql": sql}
        print(f"{res[name]['ms']:9.2f} ms  {name}", flush=True)
    json.dump(res, open(a.out, "w"), indent=1)

asyncio.run(main())
