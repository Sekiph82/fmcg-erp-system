"""M52 test fixture: one PENDING legacy trade-spend entry in the persona company, printed as its id.

The legacy trade-spend register no longer takes new entries through the API (M57.S01.T021, audit E8: 410), but approving an
entry that is still pending stays allowed. Flow VO-TS approves one entry per cell, so each run inserts its own entry here.
Disposable test databases only (DATABASE_URL); synthetic POVU data. Usage: python scripts/m52_fixture_trade_spend.py <marker>
"""
import asyncio
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main(marker: str) -> None:
    import os
    url = os.environ.get("DATABASE_URL", "")
    if "m52_walk" not in url:
        sys.exit("refusing: DATABASE_URL is not the disposable m52_walk database")
    if url.startswith("postgresql://"):
        os.environ["DATABASE_URL"] = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    from sqlalchemy import select, text

    from app.db.session import AsyncSessionLocal
    from app.models.marketing import TradeSpend, TradeSpendType
    from app.models.company import UserCompanyAccess
    from app.models.user import User

    async with AsyncSessionLocal() as db:
        owner = (await db.execute(select(User).where(User.username == "m52_owner"))).scalars().one()
        company = (await db.execute(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == owner.id))).scalars().first()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)})
        row = TradeSpend(spend_type=TradeSpendType.SHELF_PLACEMENT, amount=Decimal("1500"), currency="KES", spend_date=date.today(),
                         notes=f"M52 {marker} POVU shelf display")
        if hasattr(TradeSpend, "company_id"):
            row.company_id = company
        db.add(row)
        await db.commit()
        print(row.id)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
