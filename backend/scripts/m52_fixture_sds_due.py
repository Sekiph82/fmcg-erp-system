"""M52 test fixture: one current safety data sheet whose review is due today, printed as its id.

Flow VO-SDS clicks "Send review reminders" on the SDS page; the sweep reminds the quality.edit holders once per record, so each
cell makes its own record here (file name "M52 <marker> POVU SDS.pdf", the text the reminder carries).
Disposable test databases only (DATABASE_URL); synthetic POVU data. Usage: python scripts/m52_fixture_sds_due.py <marker>
"""
import asyncio
import sys
from datetime import date, timedelta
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
    from app.models.documents import Document, DocumentCategory
    from app.models.master import Product
    from app.models.sds import SdsRecord
    from app.models.user import User

    async with AsyncSessionLocal() as db:
        owner = (await db.execute(select(User).where(User.username == "m52_owner"))).scalars().one()
        company = (await db.execute(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == owner.id))).scalars().first()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)})
        q = select(Product.id).where(Product.is_active.is_(True)).order_by(Product.sku).limit(1)
        if hasattr(Product, "company_id"):
            q = q.where(Product.company_id == company)
        product = (await db.execute(q)).scalars().one()
        today = date.today()
        doc = Document(title=f"M52 {marker} POVU SDS", category=DocumentCategory.QC_DOCUMENT)   # the SDS needs a file record
        if hasattr(Document, "company_id"):
            doc.company_id = company
        db.add(doc)
        await db.flush()
        row = SdsRecord(document_id=doc.id, product_id=product, source="internal", language="en", revision_date=today - timedelta(days=3 * 365),
                        review_due_date=today, status="current", file_name=f"M52 {marker} POVU SDS.pdf")
        if hasattr(SdsRecord, "company_id"):
            row.company_id = company
        db.add(row)
        await db.commit()
        print(row.id)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
