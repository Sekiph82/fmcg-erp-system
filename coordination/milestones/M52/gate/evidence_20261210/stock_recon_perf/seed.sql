-- Synthetic POVU volume seed for stock reconciliation profiling (disposable DB only).
insert into warehouses(id,code,name,warehouse_type,is_active) select gen_random_uuid(),'POVU-WH-'||g,'POVU WH '||g,'FINISHED_GOODS',true from generate_series(1,30) g;
insert into products(id,sku,name,category,uom,units_per_carton,reorder_point,is_active) select gen_random_uuid(),'POVU-SKU-'||g,'POVU SKU '||g,'OTHER','PCS',12,0,true from generate_series(1,4000) g;
insert into materials(id,code,name,material_type,uom,reorder_point,minimum_order_qty,lead_time_days,is_active) select gen_random_uuid(),'POVU-MAT-'||g,'POVU MAT '||g,'RAW','KG',0,0,1,true from generate_series(1,1000) g;
insert into lots(id,lot_number,is_quarantine) select gen_random_uuid(),'POVU-LOT-'||g,false from generate_series(1,300) g;
create temp table w as select id, row_number() over (order by code) rn from warehouses;
create temp table p as select id, row_number() over (order by sku) rn from products;
create temp table m as select id, row_number() over (order by code) rn from materials;
create temp table l as select id, row_number() over (order by lot_number) rn from lots;
-- 120k product stocks (every third carries a lot), 30k material stocks; unique key per row
create temp table k as
 select gen_random_uuid() sid, 'PRODUCT'::stocktype st, w.id wid, p.id pid, null::uuid mid,
        case when g%3=0 then (select id from l where rn=1+g%300) end lid, g
 from generate_series(1,120000) g join w on w.rn=1+g%30 join p on p.rn=1+(g/30)%4000
 union all
 select gen_random_uuid(), 'MATERIAL', w.id, null, m.id, null, 200000+g
 from generate_series(1,30000) g join w on w.rn=1+g%30 join m on m.rn=1+(g/30)%1000;
insert into stocks(id,stock_type,warehouse_id,product_id,material_id,lot_id,quantity_on_hand,quantity_reserved,quantity_available,is_blocked)
 select sid,st,wid,pid,mid,lid,
   case when g%20=0 then 7 else 5+g%50 end,0,0,false from k;   -- 5% deliberately differ from the ledger
insert into stock_movements(id,reference_number,movement_type,stock_type,movement_date,product_id,material_id,lot_id,destination_warehouse_id,quantity)
 select gen_random_uuid(),'POVU-R-'||g,'RECEIPT',st,current_date,pid,mid,lid,wid,(5+g%50)+10 from k;
insert into stock_movements(id,reference_number,movement_type,stock_type,movement_date,product_id,material_id,lot_id,source_warehouse_id,quantity)
 select gen_random_uuid(),'POVU-I-'||g,'ISSUE',st,current_date,pid,mid,lid,wid,10 from k;
-- noise: extra receipt/issue pairs and transfers (both warehouses set) on ledger keys without stock rows
insert into stock_movements(id,reference_number,movement_type,stock_type,movement_date,product_id,lot_id,source_warehouse_id,destination_warehouse_id,quantity)
 select gen_random_uuid(),'POVU-T-'||g,'TRANSFER','PRODUCT',current_date,p.id,null,w1.id,w2.id,1+g%9
 from generate_series(1,300000) g join w w1 on w1.rn=1+g%30 join w w2 on w2.rn=1+(g+7)%30 join p on p.rn=1+g%4000;
analyze;
