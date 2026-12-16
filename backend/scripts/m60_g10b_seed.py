"""Seeds the synthetic world of the dealer M-Pesa browser check (M60.G10b) into the database named by DATABASE_URL (a disposable one) and prints
the sign-ins as JSON. POVU data only. usage (from backend/): python scripts/m60_g10b_seed.py"""
import asyncio
import json
import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.db.session import AsyncSessionLocal, engine
from app.services import dealer_mpesa as dm, dealer_network as dn
from tests.m60_g10_support import PW, build_world
from tests.provider_sim.daraja_dealer_app import make_app  # noqa: F401  (documents which simulator the account points to)


async def main() -> dict:
    from sqlalchemy import update
    from app.models.distribution import Distributor
    from app.models.sales import Customer, Invoice, InvoiceStatus, PaymentMethod, SalesOrder

    async with AsyncSessionLocal() as db:
        w = await build_world(db)
        pos = {w.r1: (-1.2860, 36.8300, "0712345678"), w.r2: (-1.2999, 36.8450, "0722345678"), w.r3: (-4.0435, 39.6682, "0733345678")}
        for cid, (lat, lng, phone) in pos.items():
            c = await db.get(Customer, cid)
            c.gps_lat, c.gps_lng, c.phone = Decimal(str(lat)), Decimal(str(lng)), phone
        for r, d in ((w.r1, w.dx), (w.r2, w.dx), (w.r3, w.dy)):
            await dn.assign_retailer(db, r, d, None)
        dx = await db.get(Distributor, w.dx)
        for pid, price in ((w.p1, "130"), (w.p2, "75")):
            await dn.set_retail_price(db, dx, pid, Decimal(price))
            await dn.adjust_stock(db, dx, pid, Decimal("100"), "seed")
        await dm.save_account(db, dx, kind="paybill", shortcode="600111", till_number=None, account_rule="order_code", environment="sandbox",
                              consumer_key="dx-consumer-key", consumer_secret="dx-consumer-secret", passkey="dx-passkey-sim", is_active=True)
        so = SalesOrder(order_no=f"SO-POVU-{uuid.uuid4().hex[:8]}", customer_id=w.cx, order_date=date.today(), requested_delivery_date=date.today(),
                        payment_method=PaymentMethod.CREDIT, currency="KES")
        db.add(so)
        await db.flush()
        db.add(Invoice(invoice_no=f"INV-POVU-{uuid.uuid4().hex[:8]}", so_id=so.id, customer_id=w.cx, invoice_date=date.today(), due_date=date.today() + timedelta(days=14),
                       status=InvoiceStatus.ISSUED, currency="KES", subtotal=Decimal("4000"), total_amount=Decimal("4000"), paid_amount=Decimal("0")))
        await db.commit()
        out = {"password": PW, "suffix": w.s, "dealer_code": f"DX-{w.s}", "p1": str(w.p1), "p2": str(w.p2), "p1_sku": w.p1_sku,
               "users": {k: f"{k}-{w.s}@example.com" for k in ("dx", "dy", "r1", "r2", "r3", "r4")}}
    await engine.dispose()
    return out


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main())))
