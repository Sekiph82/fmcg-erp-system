-- Final shape: one ledger aggregate (receipts positive, issues negative) keyed on nil-coalesced ids, one hash-joinable equality join.
EXPLAIN (ANALYZE, BUFFERS)
select id, qoh, ledger, n, dn from (
 select s.id, s.quantity_on_hand qoh, coalesce(l.q,0) ledger, (s.quantity_on_hand != coalesce(l.q,0)) diff,
        count(*) over () n, sum(case when s.quantity_on_hand != coalesce(l.q,0) then 1 else 0 end) over () dn
 from stocks s
 left join (select wh, p, m, lt, sum(q) q from (
      select destination_warehouse_id wh, coalesce(product_id,'00000000-0000-0000-0000-000000000000'::uuid) p, coalesce(material_id,'00000000-0000-0000-0000-000000000000'::uuid) m, coalesce(lot_id,'00000000-0000-0000-0000-000000000000'::uuid) lt, quantity q from stock_movements where destination_warehouse_id is not null
      union all
      select source_warehouse_id, coalesce(product_id,'00000000-0000-0000-0000-000000000000'::uuid), coalesce(material_id,'00000000-0000-0000-0000-000000000000'::uuid), coalesce(lot_id,'00000000-0000-0000-0000-000000000000'::uuid), -quantity from stock_movements where source_warehouse_id is not null) u
      group by 1,2,3,4) l
   on l.wh=s.warehouse_id and l.p=coalesce(s.product_id,'00000000-0000-0000-0000-000000000000') and l.m=coalesce(s.material_id,'00000000-0000-0000-0000-000000000000') and l.lt=coalesce(s.lot_id,'00000000-0000-0000-0000-000000000000')
) b where diff order by id limit 200;
