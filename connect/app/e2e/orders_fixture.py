"""Synthetic POVU shop for the M54.S01.T002 CONNECT ordering e2e on a DISPOSABLE database (DATABASE_URL): one customer, two POVU
products with list prices, an active portal account and BUYER portal user. Prints the portal user id (hex) for @p-<hex>."""
import asyncio
import uuid
from decimal import Decimal


async def main():
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models.master import Product, ProductCategory, UnitOfMeasure
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.sales import Customer, CustomerChannel
    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        duka = Customer(code=f"DUKA-{s}", name="Duka Bora Kawangware", channel=CustomerChannel.RETAIL, currency="KES")
        db.add_all([duka,
                    Product(sku=f"POVU-SAFI-500-{s}", name="POVU Safi dish liquid 500 ml", category=ProductCategory.HOUSEHOLD,
                            uom=UnitOfMeasure.PCS, selling_price=Decimal("150"), standard_cost=Decimal("90")),
                    Product(sku=f"POVU-ALC-1L-{s}", name="POVU AllClean 1 L", category=ProductCategory.HOUSEHOLD,
                            uom=UnitOfMeasure.PCS, selling_price=Decimal("220"), standard_cost=Decimal("130"))])
        await db.flush()
        acc = PortalAccount(account_code=f"PA-{s}", account_type=PortalAccountType.CUSTOMER, linked_customer_id=str(duka.id),
                            portal_status=PortalAccountStatus.ACTIVE, can_view_prices=True, preferred_language="en")
        db.add(acc)
        await db.flush()
        u = PortalUser(portal_account_id=acc.id, full_name="Amina Achieng", email=f"amina-{s}@example.com",
                       password_hash=hash_password(uuid.uuid4().hex), role_type=PortalUserRole.BUYER, is_active=True)
        db.add(u)
        await db.commit()
        print(u.id.hex, s)

asyncio.run(main())
