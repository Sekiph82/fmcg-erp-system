#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): keep the seeded open e-signature envelope (M52-Q-0003, status SENT) at the top of the provider list.

The provider tab lists the newest 200 envelopes. The walk's e-signature flow adds completed and voided envelopes, which push the
seeded open one off the list, so the refresh / cancel controls of the persona matrix cells disappear. Disposable DATABASE_URL only.

    python backend/scripts/m52_fixture_esign_open.py
"""
import asyncio
import os
import sys

import asyncpg


async def main() -> int:
    if "m52_walk" not in os.environ.get("DATABASE_URL", ""):
        sys.exit("refusing: DATABASE_URL is not the disposable m52_walk database")
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        n = await conn.execute("update esign_envelopes set created_at = now() where status = 'SENT' and source_ref like 'M52-Q-0003 %'")
    finally:
        await conn.close()
    print(n)
    return 0 if n != "UPDATE 0" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
