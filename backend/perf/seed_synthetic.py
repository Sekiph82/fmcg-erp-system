"""M52.S01.T001 synthetic staged-data generator (set-based bulk INSERT ... SELECT generate_series, no row-by-row ORM).

Usage:  python perf/seed_synthetic.py --dsn postgresql://postgres@127.0.0.1:25432/m52_perf [--scale 1.0]
Scale 1.0 = target volumes (100k contacts, 25k customers, 250k orders+invoices, 500k stock movements + 500k web events
= 1m events, 500k CRM activities, 10k jobs). Deterministic (hashes of the series index, no random()), idempotent only
on an empty target (refuses if the marker table rows exist). Synthetic POVU home-care data only, example.com / povu-demo.test.
Writes counts + checksums to --manifest for the post-run integrity check.
"""
import argparse, asyncio, json, time
import asyncpg

BASE = dict(contacts=100_000, customers=25_000, orders=250_000, stock_movements=500_000, web_events=500_000,
            crm_records=50_000, crm_activities=500_000, jobs=10_000, products=400, warehouses=8)

SKU_NAMES = ["Laundry Detergent", "Dish Liquid", "Bar Soap", "Hand Wash", "Body Lotion", "Bleach", "Floor Cleaner", "Fabric Softener"]


def steps(n):
    c, cu, o, sm, we, cr, ca, j, p, w = (n[k] for k in ("contacts", "customers", "orders", "stock_movements", "web_events",
                                                         "crm_records", "crm_activities", "jobs", "products", "warehouses"))
    names = "ARRAY[" + ",".join(f"'{x}'" for x in SKU_NAMES) + "]"
    # md5-based deterministic pseudo-random int in [0, m)
    def h(expr, m): return f"(('x'||substr(md5(({expr})::text),1,7))::bit(28)::int % {m})"
    return [
        ("products", f"""INSERT INTO products (id,sku,name,category,uom,units_per_carton,reorder_point,is_active,selling_price,standard_cost)
          SELECT gen_random_uuid(),'PERF-SKU-'||lpad(i::text,5,'0'),
                 ({names})[1+i%{len(SKU_NAMES)}]||' '||(250+(i%8)*250)||'ml #'||i,
                 (ARRAY['HOUSEHOLD','PERSONAL_CARE','HOUSEHOLD','OTHER'])[1+i%4]::productcategory,'PCS',12,50,true,
                 100+i%400, 60+i%250 FROM generate_series(1,{p}) i"""),
        ("warehouses", f"""INSERT INTO warehouses (id,code,name,warehouse_type,is_active)
          SELECT gen_random_uuid(),'PERF-WH-'||i,'Perf Warehouse '||i,'FINISHED_GOODS',true FROM generate_series(1,{w}) i"""),
        ("stocks", f"""INSERT INTO stocks (id,stock_type,warehouse_id,product_id,quantity_on_hand,quantity_reserved,quantity_available,is_blocked)
          SELECT gen_random_uuid(),'PRODUCT',w.id,p.id,1000,100,900,false FROM warehouses w CROSS JOIN products p
          WHERE w.code LIKE 'PERF-WH-%' AND p.sku LIKE 'PERF-SKU-%'"""),
        ("customers", f"""INSERT INTO customers (id,code,name,email,phone,city,country,channel,payment_terms_days,currency,is_active,is_prepaid,region,segment)
          SELECT gen_random_uuid(),'PERF-C'||lpad(i::text,6,'0'),'Perf Retail Outlet '||i,'cust'||i||'@povu-demo.test','+2547'||lpad(i::text,7,'0'),
                 (ARRAY['Nairobi','Mombasa','Kisumu','Nakuru','Eldoret'])[1+i%5],'Kenya',
                 (ARRAY['RETAIL','WHOLESALE','DISTRIBUTOR','DIRECT','ONLINE'])[1+i%5]::customerchannel,30,'KES',true,false,
                 (ARRAY['Central','Coast','Western','Rift','North'])[1+i%5],(ARRAY['A','B','C'])[1+i%3]
          FROM generate_series(1,{cu}) i"""),
        ("crm_contacts", f"""INSERT INTO crm_contacts (id,full_name,email,phone,job_title,lifecycle_stage,language,source,notes)
          SELECT gen_random_uuid(),'Perf Contact '||i,'contact'||i||'@example.com','+2547'||lpad((i+100000000)::text,8,'0'),
                 (ARRAY['Buyer','Store Manager','Owner','Procurement'])[1+i%4],
                 (ARRAY['subscriber','lead','mql','sql','customer'])[1+i%5],'en','m52-perf-seed','m52-perf-seed'
          FROM generate_series(1,{c}) i"""),
        ("sales_orders", f"""INSERT INTO sales_orders (id,order_no,customer_id,order_date,requested_delivery_date,status,currency,discount_approval_required,
                              payment_method,payment_status,source,created_at,updated_at)
          SELECT gen_random_uuid(),'PERF-SO-'||lpad(i::text,7,'0'),c.id,
                 DATE '2026-01-01'+({h('i',330)}),DATE '2026-01-03'+({h('i',330)}),
                 (ARRAY['DRAFT','CONFIRMED','ALLOCATED','SHIPPED','INVOICED','INVOICED','INVOICED'])[1+{h('i+1',7)}]::sostatus,'KES',false,
                 (ARRAY['CASH','MPESA','BANK_TRANSFER','CREDIT'])[1+i%4]::paymentmethod,
                 (ARRAY['PENDING','PAID','PARTIALLY_PAID'])[1+{h('i+2',3)}]::sopaymentstatus,'MANUAL',
                 TIMESTAMPTZ '2026-01-01'+({h('i',330)}||' days')::interval, now()
          FROM generate_series(1,{o}) i
          JOIN (SELECT id, row_number() OVER (ORDER BY code) rn FROM customers WHERE code LIKE 'PERF-C%') c ON c.rn = 1+(i % {cu})"""),
        ("so_lines", f"""INSERT INTO so_lines (id,so_id,line_no,product_id,ordered_quantity,unit,unit_price,discount_pct,tax_rate,allocated_quantity,shipped_quantity)
          SELECT gen_random_uuid(),s.id,l,p.id,1+(l*3)%24,'PCS',100+l*10,0,16,0,0
          FROM (SELECT id, row_number() OVER (ORDER BY order_no) rn FROM sales_orders WHERE order_no LIKE 'PERF-SO-%') s
          CROSS JOIN generate_series(1,2) l
          JOIN (SELECT id, row_number() OVER (ORDER BY sku) rn FROM products WHERE sku LIKE 'PERF-SKU-%') p ON p.rn = 1+((s.rn*2+l) % {p})"""),
        ("invoices", f"""INSERT INTO invoices (id,invoice_no,so_id,customer_id,invoice_date,due_date,status,currency,subtotal,tax_amount,total_amount,paid_amount,created_at,updated_at)
          SELECT gen_random_uuid(),'PERF-INV-'||substr(s.order_no,9),s.id,s.customer_id,s.order_date,s.order_date+30,
                 (ARRAY['ISSUED','PAID','PARTIALLY_PAID','OVERDUE','PAID'])[1+{h('length(s.order_no)+s.rn',5)}]::invoicestatus,'KES',
                 1000+(s.rn%500)*10, (1000+(s.rn%500)*10)*0.16, (1000+(s.rn%500)*10)*1.16,
                 CASE WHEN s.rn%2=0 THEN (1000+(s.rn%500)*10)*1.16 ELSE 0 END, s.created_at, now()
          FROM (SELECT *, row_number() OVER (ORDER BY order_no) rn FROM sales_orders WHERE order_no LIKE 'PERF-SO-%') s"""),
        ("stock_movements", f"""INSERT INTO stock_movements (id,reference_number,movement_type,stock_type,movement_date,product_id,source_warehouse_id,destination_warehouse_id,quantity,unit_cost,created_at,updated_at)
          SELECT gen_random_uuid(),'PERF-MV-'||lpad(i::text,8,'0'),
                 (ARRAY['RECEIPT','ISSUE','TRANSFER','ADJUSTMENT','RETURN'])[1+i%5]::movementtype,'PRODUCT',
                 DATE '2026-01-01'+({h('i',330)}),p.id,w.id,w2.id,1+i%48,50+i%100,
                 TIMESTAMPTZ '2026-01-01'+({h('i',330)}||' days')::interval, now()
          FROM generate_series(1,{sm}) i
          JOIN (SELECT id, row_number() OVER (ORDER BY sku) rn FROM products WHERE sku LIKE 'PERF-SKU-%') p ON p.rn = 1+(i % {p})
          JOIN (SELECT id, row_number() OVER (ORDER BY code) rn FROM warehouses WHERE code LIKE 'PERF-WH-%') w ON w.rn = 1+(i % {w})
          JOIN (SELECT id, row_number() OVER (ORDER BY code) rn FROM warehouses WHERE code LIKE 'PERF-WH-%') w2 ON w2.rn = 1+((i+3) % {w})"""),
        ("web_events", f"""INSERT INTO web_events (id,visitor_hash,session_id,event_id,kind,name,path,referrer_host,utm_source,utm_medium,utm_campaign,occurred_at)
          SELECT gen_random_uuid(),md5((i%20000)::text),md5((i%60000)::text||'s'),'perf-ev-'||i,
                 (ARRAY['PAGE','PAGE','PAGE','EVENT'])[1+i%4],
                 CASE WHEN i%4=3 THEN 'add_to_cart' END,
                 (ARRAY['/','/products','/products/dish-liquid','/products/laundry-detergent','/contact','/blog'])[1+i%6],
                 (ARRAY['example.com','search.example.com',NULL])[1+i%3],(ARRAY['newsletter','social',NULL])[1+i%3],'owned','m52-perf',
                 TIMESTAMPTZ '2026-01-01'+({h('i',330)}||' days')::interval+((i%86400)||' seconds')::interval
          FROM generate_series(1,{we}) i"""),
        ("crm_records", f"""INSERT INTO crm_records (id,record_type,lead_code,company_name,contact_person_name,contact_email,source_type,status,temperature,lead_score,
                                 expected_revenue,currency,probability_pct,created_by,created_at,updated_at,account_type,qualified_flag,probability_override)
          SELECT gen_random_uuid(),(ARRAY['LEAD','LEAD','OPPORTUNITY'])[1+i%3]::crmrecordtype,'PERF-L-'||i,'Perf Trading Co '||i,'Perf Person '||i,
                 'lead'||i||'@example.com',(ARRAY['WEBSITE','REFERRAL','FIELD_SALES','EVENT'])[1+i%4]::crmsourcetype,
                 (ARRAY['OPEN','OPEN','OPEN','WON','LOST'])[1+i%5]::crmstatus,(ARRAY['COLD','WARM','HOT'])[1+i%3]::crmtemperature,i%100,
                 5000+(i%100)*1000,'KES',(i%10)*10,'m52-perf-seed',
                 TIMESTAMPTZ '2026-01-01'+({h('i',330)}||' days')::interval, now(),'PROSPECT',false,false
          FROM generate_series(1,{cr}) i"""),
        ("crm_activities", f"""INSERT INTO crm_activities (id,crm_record_id,activity_type,subject,activity_datetime,assigned_to,created_by,result_status)
          SELECT gen_random_uuid(),r.id,(ARRAY['CALL','EMAIL','MEETING','WHATSAPP','VISIT','TASK','NOTE'])[1+i%7]::crmactivitytype,
                 'Perf follow-up '||i,TIMESTAMP '2026-01-01'+({h('i',330)}||' days')::interval,'perf-rep-'||(i%50),'m52-perf-seed',
                 (ARRAY['PLANNED','COMPLETED','COMPLETED'])[1+i%3]::crmactivityresult
          FROM generate_series(1,{ca}) i
          JOIN (SELECT id, row_number() OVER (ORDER BY lead_code) rn FROM crm_records WHERE created_by='m52-perf-seed') r ON r.rn = 1+(i % {cr})"""),
        ("ai_agent_jobs", f"""WITH a AS (INSERT INTO ai_agents (id,name,status,stopped,current_version,budgets) VALUES (gen_random_uuid(),'perf-agent','active',false,1,'{{}}') RETURNING id)
          INSERT INTO ai_agent_jobs (id,agent_id,version,trigger,idempotency_key,status,attempts,tokens,cost)
          SELECT gen_random_uuid(),a.id,1,'schedule','perf-job-'||i,(ARRAY['queued','succeeded','succeeded','failed','running'])[1+i%5],i%3,100+i%900,0.01
          FROM generate_series(1,{j}) i, a"""),
    ]


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--manifest", default="perf_seed_manifest.json")
    a = ap.parse_args()
    n = {k: max(1, int(v * a.scale)) for k, v in BASE.items()}
    n["products"], n["warehouses"] = BASE["products"], BASE["warehouses"]
    con = await asyncpg.connect(a.dsn)
    if await con.fetchval("select count(*) from customers where code like 'PERF-C%'"):
        raise SystemExit("target already seeded; drop and recreate the disposable DB")
    # speed: no sync commit waits for the throwaway DB only
    await con.execute("SET synchronous_commit = off")
    done = {}
    t0 = time.time()
    for name, sql in steps(n):
        t = time.time()
        await con.execute(sql)
        done[name] = round(time.time() - t, 1)
        print(f"{name}: {done[name]}s", flush=True)
    await con.execute("ANALYZE")
    counts = {t: await con.fetchval(f"select count(*) from {t}") for t in
              ("products", "warehouses", "stocks", "customers", "crm_contacts", "sales_orders", "so_lines", "invoices",
               "stock_movements", "web_events", "crm_records", "crm_activities", "ai_agent_jobs")}
    sums = {"invoice_total": str(await con.fetchval("select sum(total_amount) from invoices")),
            "invoice_paid": str(await con.fetchval("select sum(paid_amount) from invoices")),
            "stock_on_hand": str(await con.fetchval("select sum(quantity_on_hand) from stocks")),
            "movement_qty": str(await con.fetchval("select sum(quantity) from stock_movements")),
            "so_line_qty": str(await con.fetchval("select sum(ordered_quantity) from so_lines"))}
    json.dump({"scale": a.scale, "requested": n, "counts": counts, "sums": sums, "step_seconds": done,
               "total_seconds": round(time.time() - t0, 1)}, open(a.manifest, "w"), indent=1)
    print(json.dumps({"counts": counts, "sums": sums, "total_s": round(time.time() - t0, 1)}, indent=1))


asyncio.run(main())
