#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): move the walk DB's synthetic public-chat sessions of the last hour two hours back.

The public chat allows 5 new chats per hour per connection (crm_chat_service.NEW_CHATS_PER_HOUR); an a11y run that opens one
chat per locale x viewport from 127.0.0.1 needs 6. Only sessions whose visitor e-mail is a driver address (chat-*@example.com)
are touched. Prints the number of rows moved.

    DATABASE_URL=postgresql://postgres@127.0.0.1:25432/m52_walk python backend/scripts/m52_age_chats.py
"""
import asyncio
import os
import sys

import asyncpg


async def main() -> int:
    url = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
    if "m52_walk" not in url:
        print("refused: not the m52_walk database", file=sys.stderr)
        return 2
    conn = await asyncpg.connect(url)
    try:
        done = await conn.execute(
            "update crm_chat_sessions set created_at = created_at - interval '2 hours' "
            "where created_at > now() - interval '1 hour' and visitor_email like 'chat-%@example.com'")
    finally:
        await conn.close()
    print(done.split()[-1])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
