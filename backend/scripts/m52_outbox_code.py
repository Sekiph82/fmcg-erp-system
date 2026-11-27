#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): print the 6-digit code of the newest local visitor-verification mail for an address.
Reads the m51_visitor_mail_outbox table of DATABASE_URL (the app's local outbox mode; no real mail exists).

    DATABASE_URL=postgresql://postgres:***@127.0.0.1:25432/m52_walk python backend/scripts/m52_outbox_code.py visitor@example.com
"""
import asyncio
import os
import re
import sys

import asyncpg


async def main(email: str) -> int:
    url = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(url)
    try:
        row = await conn.fetchrow("select body from m51_visitor_mail_outbox where lower(to_email)=lower($1) order by created_at desc limit 1", email)
    finally:
        await conn.close()
    m = re.search(r"\b(\d{6})\b", row["body"]) if row else None
    print(m.group(1) if m else "")
    return 0 if m else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1])))
