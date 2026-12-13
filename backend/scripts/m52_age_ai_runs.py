#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): move today's MANUAL agent runs of the M52 walk personas (m52_*) to yesterday, so the per-user
"manual agent runs per day" cap (default 200) does not refuse a walk that runs the agent flows on every locale x viewport, more
than once a day. The cap itself is unchanged and still tested (AI-5b). Refuses any database whose name does not start with m52_.

    DATABASE_URL=postgresql://postgres:***@127.0.0.1:25432/m52_walk python backend/scripts/m52_age_ai_runs.py
"""
import asyncio
import os
import sys

import asyncpg


async def main() -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
    if not dsn.rsplit("/", 1)[-1].split("?")[0].startswith("m52_"):
        print("refusing: not a disposable m52_* database", file=sys.stderr)
        return 2
    conn = await asyncpg.connect(dsn)
    try:
        n = await conn.execute("update ai_agent_jobs set created_at = created_at - interval '1 day' where trigger = 'MANUAL' "
                               "and created_at >= current_date and requested_by in (select id from users where username like 'm52\\_%')")
    finally:
        await conn.close()
    print(n)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
