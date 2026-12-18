"""M52 test fixture: one running PILOT production order of an imported FormuLab release recipe, printed as its id.

Flow VO-PLE opens it on the pilot screen ("Measurements and result") and saves measurements; a PILOT order in IN_PROGRESS is the
state in which measurements may be recorded. Order number "M52-PIL-<marker>" is the row the flow clicks.
Disposable test databases only (DATABASE_URL); synthetic POVU data. Usage: python scripts/m52_fixture_pilot_order.py <marker>
"""
import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone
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
    from app.models.ecosystem_identity import ServiceAccount
    from app.models.ecosystem_imports import FormulaReleaseImport
    from app.models.master import Product, Warehouse
    from app.models.production import ProductionOrder, ProductionOrderStatus
    from app.models.recipe import Recipe, RecipeStatus
    from app.models.user import User

    def scoped(q, model, company):
        return q.where(model.company_id == company) if hasattr(model, "company_id") else q

    async with AsyncSessionLocal() as db:
        owner = (await db.execute(select(User).where(User.username == "m52_owner"))).scalars().one()
        company = (await db.execute(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == owner.id))).scalars().first()
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company)})
        product = (await db.execute(scoped(select(Product.id).where(Product.is_active.is_(True)).order_by(Product.sku).limit(1), Product, company))).scalars().one()
        warehouse = (await db.execute(scoped(select(Warehouse.id).order_by(Warehouse.code).limit(1), Warehouse, company))).scalars().one()
        now = datetime.now(timezone.utc)
        sa = ServiceAccount(name="FormuLab (M52)", client_id=f"m52-fl-{marker}", app="formulab", company_id=company, scopes=[])
        recipe = Recipe(product_id=product, version=f"FL-{marker}"[:20], name=f"M52 {marker} POVU pilot release", status=RecipeStatus.DRAFT, is_active=True)
        for row in (sa, recipe):
            if hasattr(row, "company_id") and row.company_id is None:
                row.company_id = company
        db.add_all([sa, recipe])
        await db.flush()
        imp = FormulaReleaseImport(release_id=uuid.uuid4(), recipe_id=recipe.id, product_id=product, formula_id=f"m52-{marker}",
                                   formula_code=f"F-M52-{marker}", version_id="v1", version_number=1, content_sha256="0" * 64,
                                   approver_subject="m52-formulab-approver", approver_user_id=owner.id, approved_at=now, released_at=now,
                                   service_account_id=sa.id)
        order = ProductionOrder(order_no=f"M52-PIL-{marker}", product_id=product, recipe_id=recipe.id, planned_quantity=10, uom="KG",
                                order_type="PILOT", status=ProductionOrderStatus.IN_PROGRESS, target_warehouse_id=warehouse,
                                source_warehouse_id=warehouse, scheduled_start=now, scheduled_end=now + timedelta(hours=4))
        for row in (imp, order):
            if hasattr(row, "company_id"):
                row.company_id = company
        db.add_all([imp, order])
        await db.commit()
        print(order.id)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
