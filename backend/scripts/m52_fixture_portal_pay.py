#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): let a portal user send an M-Pesa payment request for the seeded M52-SO-* order again, and keep that
order on the first page of the user's order list (reorder and pay cells open it there).

The portal refuses a second request for an order while one is still pending (409, two minutes) and limits requests per user (429, the
login limiter key portal-pay:<user id>). The persona matrix clicks "Pay with M-Pesa" once per locale x viewport x user, so each cell first
closes the pending requests of the seeded orders (status failed) and clears that user's limiter key. Disposable DATABASE_URL only.

    python backend/scripts/m52_fixture_portal_pay.py <portal user e-mail>
"""
import asyncio
import os
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main(email: str) -> int:
    if "m52_walk" not in os.environ.get("DATABASE_URL", ""):
        sys.exit("refusing: DATABASE_URL is not the disposable m52_walk database")
    conn =await asyncpg.connect(os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await conn.execute("update mpesa_transactions set status = 'FAILED' where status = 'PENDING' and so_id in (select id from sales_orders where order_no like 'M52-SO-%')")
        uid = await conn.fetchval("select id from portal_users where lower(email) = lower($1)", email)
        # the portal lists 50 orders per page, newest first; orders placed by earlier cells push the seeded one off page 1
        await conn.execute("update sales_orders set order_date = current_date, created_at = now() where order_no like 'M52-SO-%' and "
                           "customer_id::text = (select a.linked_customer_id from portal_accounts a join portal_users u on u.portal_account_id = a.id "
                           "where lower(u.email) = lower($1))", email)
    finally:
        await conn.close()
    if uid:
        if os.environ.get("DATABASE_URL", "").startswith("postgresql://"):
            os.environ["DATABASE_URL"] = os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+asyncpg://", 1)
        from app.core.login_limiter import _redis_clear_failures
        await _redis_clear_failures(f"portal-pay:{uid}")
    print(uid or "")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1])))
