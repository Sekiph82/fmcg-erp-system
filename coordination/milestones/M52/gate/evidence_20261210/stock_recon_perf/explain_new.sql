-- Equivalent of the SQL emitted by the new reconcile_stock (the 200-row page query).
EXPLAIN (ANALYZE, BUFFERS)
select id, qoh, ledger, n, dn from (
 select s.id, s.quantity_on_hand qoh, coalesce(i.q,0)-coalesce(o.q,0) ledger, (s.quantity_on_hand != coalesce(i.q,0)-coalesce(o.q,0)) diff,
        count(*) over () n, sum(case when s.quantity_on_hand != coalesce(i.q,0)-coalesce(o.q,0) then 1 else 0 end) over () dn
 from stocks s
 left join (select destination_warehouse_id wh, product_id p, material_id m, lot_id l, sum(quantity) q from stock_movements where destination_warehouse_id is not null group by 1,2,3,4) i
   on i.wh=s.warehouse_id and coalesce(i.p,'00000000-0000-0000-0000-000000000000')=coalesce(s.product_id,'00000000-0000-0000-0000-000000000000') and coalesce(i.m,'00000000-0000-0000-0000-000000000000')=coalesce(s.material_id,'00000000-0000-0000-0000-000000000000') and coalesce(i.l,'00000000-0000-0000-0000-000000000000')=coalesce(s.lot_id,'00000000-0000-0000-0000-000000000000')
 left join (select source_warehouse_id wh, product_id p, material_id m, lot_id l, sum(quantity) q from stock_movements where source_warehouse_id is not null group by 1,2,3,4) o
   on o.wh=s.warehouse_id and coalesce(o.p,'00000000-0000-0000-0000-000000000000')=coalesce(s.product_id,'00000000-0000-0000-0000-000000000000') and coalesce(o.m,'00000000-0000-0000-0000-000000000000')=coalesce(s.material_id,'00000000-0000-0000-0000-000000000000') and coalesce(o.l,'00000000-0000-0000-0000-000000000000')=coalesce(s.lot_id,'00000000-0000-0000-0000-000000000000')
) b where diff order by id limit 200;
