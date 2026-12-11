"""M52 test fixture: remove one provider's ad account from the disposable walk database, so the ads matrix adds it for real.

The ads matrix cell `ads.<provider>.campaign.account_add.marketer` must see the account being created (201) in its own run, not
answered 409 because an earlier run left it behind. Rows that hang off the account (synced days, drafts, campaign trees, audiences)
are removed by their ON DELETE CASCADE / SET NULL foreign keys; the matrix creates its own records after the add.
Disposable test databases only (DATABASE_URL must be m52_walk); synthetic POVU data.
Usage: python scripts/m52_fixture_ads_account_reset.py <meta|google|linkedin|tiktok>
"""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDERS = {"meta", "google", "linkedin", "tiktok"}


async def main(provider: str) -> None:
    url = os.environ.get("DATABASE_URL", "")
    if "m52_walk" not in url:
        sys.exit("refusing: DATABASE_URL is not the disposable m52_walk database")
    if url.startswith("postgresql://"):
        os.environ["DATABASE_URL"] = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    from sqlalchemy import text

    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        n = (await db.execute(text("DELETE FROM ads_accounts WHERE provider = :p"), {"p": provider})).rowcount
        await db.commit()
    print(f"removed {n} {provider} ad account(s)")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PROVIDERS:
        sys.exit("usage: m52_fixture_ads_account_reset.py <meta|google|linkedin|tiktok>")
    asyncio.run(main(sys.argv[1]))
