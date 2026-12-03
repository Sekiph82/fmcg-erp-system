#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): put the seeded driver trips back to "planned, stop pending, no proof of delivery", so the driver
flow (start trip -> prove delivery) can run once per locale x viewport. The trip is dated today: the driver app lists recent trips only. Touches only the M52-TRIP-* fixtures of DATABASE_URL.

    DATABASE_URL=postgresql://postgres:***@127.0.0.1:25432/m52_walk python backend/scripts/m52_reset_driver_trip.py
"""
import asyncio
import os
import sys

import asyncpg


async def main() -> int:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        async with conn.transaction():
            await conn.execute("delete from proof_of_deliveries where trip_order_id in (select o.id from trip_orders o join delivery_trips t "
                               "on t.id = o.trip_id where t.trip_no like 'M52-TRIP-%')")
            await conn.execute("update trip_orders set status = 'PENDING' where trip_id in (select id from delivery_trips where trip_no like 'M52-TRIP-%')")
            n = await conn.execute("update delivery_trips set status = 'PLANNED', departed_at = null, returned_at = null, trip_date = current_date where trip_no like 'M52-TRIP-%'")
    finally:
        await conn.close()
    print(n)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
