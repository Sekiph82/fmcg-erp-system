"""M57.S01.T020 reconciliation views over the canonical links of migration 20261220_0111 (audit E4, E5, E6, E10).

Read-only: they list what a person must look at (conflicting targets, unlinked trips, vehicles or spare parts outside the CMMS/stock
ledger) and never change data.
"""
from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def target_reconciliation(db: AsyncSession, user_id: Optional[uuid.UUID] = None, limit: int = 200) -> dict:
    """E4: the same person's targets from different stores for the same period with different values, and daily field targets
    summed over a commission/quota period."""
    params = {"u": user_id, "n": limit}
    conflicts = (await db.execute(text(
        "SELECT a.user_id, a.source, a.source_id, a.target_value, b.source AS other_source, b.source_id AS other_source_id, "
        "b.target_value AS other_target_value, a.period_start, a.period_end FROM sales_targets a JOIN sales_targets b "
        "ON a.user_id = b.user_id AND a.source < b.source AND a.period_start = b.period_start AND a.period_end = b.period_end "
        "AND a.target_value <> b.target_value WHERE a.user_id IS NOT NULL "
        "AND (CAST(:u AS uuid) IS NULL OR a.user_id = CAST(:u AS uuid)) ORDER BY a.period_start DESC LIMIT :n"), params)).mappings().all()
    daily = (await db.execute(text(
        "SELECT p.user_id, p.source, p.source_id, p.period_start, p.period_end, p.target_value, sum(d.target_value) AS daily_total, "
        "count(d.id) AS daily_targets FROM sales_targets p JOIN sales_targets d ON d.user_id = p.user_id "
        "AND d.source = 'field_daily' AND d.period_start BETWEEN p.period_start AND p.period_end "
        "WHERE p.source <> 'field_daily' AND p.user_id IS NOT NULL AND (CAST(:u AS uuid) IS NULL OR p.user_id = CAST(:u AS uuid)) "
        "GROUP BY p.user_id, p.source, p.source_id, p.period_start, p.period_end, p.target_value "
        "ORDER BY p.period_start DESC LIMIT :n"), params)).mappings().all()
    unassigned = (await db.execute(text(
        "SELECT source, count(*) AS n FROM sales_targets WHERE scope_type = 'REP' AND user_id IS NULL GROUP BY source"))).all()
    return {"period_conflicts": [dict(r) for r in conflicts], "daily_vs_period": [dict(r) for r in daily],
            "rep_targets_without_user": {s: n for s, n in unassigned}}


async def trip_reconciliation(db: AsyncSession, limit: int = 200) -> dict:
    """E5: fleet trips and delivery trips that are not linked (no unique same-day, same-plate partner)."""
    fleet = (await db.execute(text(
        "SELECT f.id, f.trip_no, f.trip_date, v.plate_number, f.status::text AS status, "
        "(SELECT count(*) FROM delivery_trips d WHERE d.trip_date = f.trip_date "
        " AND fleet_norm_plate(d.vehicle_plate) = fleet_norm_plate(v.plate_number)) AS candidates "
        "FROM fleet_trips f JOIN fleet_vehicles v ON v.id = f.vehicle_id WHERE f.delivery_trip_id IS NULL "
        "ORDER BY f.trip_date DESC, f.trip_no LIMIT :n"), {"n": limit})).mappings().all()
    delivery = (await db.execute(text(
        "SELECT d.id, d.trip_no, d.trip_date, d.vehicle_plate, d.status::text AS status FROM delivery_trips d "
        "WHERE NOT EXISTS (SELECT 1 FROM fleet_trips f WHERE f.delivery_trip_id = d.id) "
        "ORDER BY d.trip_date DESC, d.trip_no LIMIT :n"), {"n": limit})).mappings().all()
    return {"unlinked_fleet_trips": [dict(r) for r in fleet], "unlinked_delivery_trips": [dict(r) for r in delivery]}


async def maintenance_reconciliation(db: AsyncSession, limit: int = 200) -> dict:
    """E6/E10: vehicles as CMMS assets (with their maintenance cost) and spare parts as stock items of MAINT-STORE."""
    vehicles_without_asset = (await db.execute(text(
        "SELECT count(*) FROM fleet_vehicles v WHERE NOT EXISTS (SELECT 1 FROM assets a WHERE a.fleet_vehicle_id = v.id)"))).scalar()
    vehicle_maintenance = (await db.execute(text(
        "SELECT v.id AS vehicle_id, v.vehicle_code, v.plate_number, a.id AS asset_id, a.asset_no, count(m.id) AS records, "
        "COALESCE(sum(m.cost), 0) AS maintenance_cost, COALESCE(sum(m.downtime_days), 0) AS downtime_days "
        "FROM fleet_vehicles v LEFT JOIN assets a ON a.fleet_vehicle_id = v.id "
        "LEFT JOIN fleet_maintenance_records m ON m.vehicle_id = v.id "
        "GROUP BY v.id, v.vehicle_code, v.plate_number, a.id, a.asset_no ORDER BY maintenance_cost DESC LIMIT :n"),
        {"n": limit})).mappings().all()
    spares_without_item = (await db.execute(text("SELECT count(*) FROM spare_parts WHERE material_id IS NULL"))).scalar()
    spare_mismatch = (await db.execute(text(
        "SELECT sp.id, sp.part_no, sp.current_stock, COALESCE((SELECT sum(s.quantity_on_hand) FROM stocks s "
        " JOIN warehouses w ON w.id = s.warehouse_id WHERE s.material_id = sp.material_id AND w.code = 'MAINT-STORE' "
        " AND w.company_id = sp.company_id), 0) AS ledger_quantity FROM spare_parts sp WHERE sp.material_id IS NOT NULL "
        "AND sp.current_stock <> COALESCE((SELECT sum(s.quantity_on_hand) FROM stocks s JOIN warehouses w ON w.id = s.warehouse_id "
        " WHERE s.material_id = sp.material_id AND w.code = 'MAINT-STORE' AND w.company_id = sp.company_id), 0) LIMIT :n"),
        {"n": limit})).mappings().all()
    return {"vehicles_without_asset": vehicles_without_asset, "vehicle_maintenance": [dict(r) for r in vehicle_maintenance],
            "spare_parts_without_stock_item": spares_without_item, "spare_stock_not_matching_ledger": [dict(r) for r in spare_mismatch]}
