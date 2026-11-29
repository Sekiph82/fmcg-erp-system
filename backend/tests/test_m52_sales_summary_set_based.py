"""M52: /sales/reports/summary is computed with set-based SQL (_sales_summary). The totals must equal what the source rows say:
cancelled orders and invoices are left out of the money totals, drafts are not "confirmed", discount and tax are applied per line.
DB part needs M52_DB=1 (disposable PostgreSQL). Synthetic POVU data only; everything is rolled back."""
import os
import uuid
from datetime import date
from decimal import Decimal

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


@pytest.mark.asyncio
async def test_summary_totals_match_the_source_rows():
    from app.api.v1.endpoints.sales import _sales_summary
    from app.db.session import AsyncSessionLocal, engine
    from app.models.master import Product, ProductCategory
    from app.models.sales import Customer, Invoice, InvoiceStatus, SalesOrder, SOLine, SOStatus

    s, today = uuid.uuid4().hex[:6], date.today()
    try:
        async with AsyncSessionLocal() as db:
            before = await _sales_summary(db)
            shop = Customer(code=f"M52-SUM-{s}", name="Mama Njeri Duka (synthetic)")
            soap = Product(sku=f"M52-SUM-{s}", name="POVU lemon dish soap 750 ml", category=ProductCategory.HOUSEHOLD)
            db.add_all([shop, soap])
            await db.flush()

            def order(n, status, qty, price, disc="0", tax="0"):
                so = SalesOrder(order_no=f"M52-SUM-{s}-{n}", customer_id=shop.id, order_date=today, requested_delivery_date=today, status=status)
                so.lines = [SOLine(line_no=1, product_id=soap.id, ordered_quantity=Decimal(qty), unit_price=Decimal(price),
                                   discount_pct=Decimal(disc), tax_rate=Decimal(tax))]
                return so

            orders = [order(1, SOStatus.CONFIRMED, "10", "280", disc="0.10", tax="0.16"),   # 10 x 280 x 0.9 x 1.16 = 2923.20
                      order(2, SOStatus.DRAFT, "5", "100"),                                  # 500.00, counted but not confirmed
                      order(3, SOStatus.CANCELLED, "99", "999")]                             # left out of the value
            db.add_all(orders)
            await db.flush()

            def invoice(n, status, total, paid):
                return Invoice(invoice_no=f"M52-SUM-{s}-{n}", so_id=orders[0].id, customer_id=shop.id, invoice_date=today, due_date=today,
                               status=status, subtotal=Decimal(total), total_amount=Decimal(total), paid_amount=Decimal(paid))

            db.add_all([invoice(1, InvoiceStatus.PARTIALLY_PAID, "2923.20", "1000"), invoice(2, InvoiceStatus.OVERDUE, "500", "0"),
                        invoice(3, InvoiceStatus.CANCELLED, "7777", "0")])
            await db.flush()

            after = await _sales_summary(db)
            assert after.total_orders - before.total_orders == 3
            assert after.confirmed_orders - before.confirmed_orders == 1
            assert after.total_order_value - before.total_order_value == Decimal("3423.20")
            assert after.total_invoiced - before.total_invoiced == Decimal("3423.20")
            assert after.total_collected - before.total_collected == Decimal("1000.00")
            assert after.overdue_invoices - before.overdue_invoices == 1
            assert after.outstanding_balance == max(after.total_invoiced - after.total_collected, Decimal("0"))
            await db.rollback()
    finally:
        await engine.dispose()
