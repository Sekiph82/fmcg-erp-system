"""M52 test fixture: one open claim-use flag on a POVU product, printed as its id.

Flow VO-CLR resolves it on the claims screen (brand manager "Resolve"); the detail text "M52 <marker> ..." is the row the flow clicks.
Disposable test databases only (DATABASE_URL); synthetic POVU data. Usage: python scripts/m52_fixture_claim_flag.py <marker>
"""
import asyncio
import sys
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
    from app.models.company import UserCompanyAccess
    from app.models.master import Product
    from app.models.product_claims import ClaimUseFlag
    from app.models.user import User

    async with AsyncSessionLocal() as db:
        owner = (await db.execute(select(User).where(User.username == "m52_owner"))).scalars().one()
        company = (await db.execute(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == owner.id))).scalars().first()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)})
        product = (await db.execute(select(Product.id).where(Product.sku == "M52-DS-750"))).scalars().one()
        flag = ClaimUseFlag(product_id=product, claim_key=f"m52 {marker} kills 99% of germs".lower(), kind="withdrawn_use", surface="label",
                            detail=f"M52 {marker} synthetic label still shows a withdrawn claim", status="open")
        if hasattr(flag, "company_id"):
            flag.company_id = company
        db.add(flag)
        await db.commit()
        print(flag.id)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
