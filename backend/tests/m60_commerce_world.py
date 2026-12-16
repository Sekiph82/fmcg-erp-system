"""Shared synthetic POVU world for the M60 commerce-connector DB tests (helper, not a test file)."""
from __future__ import annotations

import base64
import hashlib
import hmac
from decimal import Decimal
from uuid import uuid4

from app.models.inventory import Stock, StockType
from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
from app.models.sales import Customer, CustomerChannel
from app.models.user import User


async def make_world(db, stock: Decimal = Decimal("100")) -> dict:
    s = uuid4().hex[:8]
    user = User(email=f"m60-{s}@example.invalid", username=f"m60{s}", full_name="Synthetic", hashed_password="x")
    customer = Customer(code=f"WEB-{s}", name="POVU web store", channel=CustomerChannel.WHOLESALE, currency="KES")
    warehouse = Warehouse(code=f"WEB-W-{s}", name="POVU web warehouse", warehouse_type=WarehouseType.FINISHED_GOODS)
    sku = f"POVU-ALC-1L-{s}".upper()
    product = Product(sku=sku, name="POVU Alcohol 1L", category=ProductCategory.HOUSEHOLD, uom=UnitOfMeasure.PCS)
    db.add_all([user, customer, warehouse, product])
    await db.flush()
    db.add(Stock(stock_type=StockType.PRODUCT, warehouse_id=warehouse.id, product_id=product.id, quantity_on_hand=stock,
                 quantity_reserved=Decimal("0"), quantity_available=stock))
    await db.commit()
    return {"s": s, "user": user.id, "customer": customer.id, "warehouse": warehouse.id, "product": product.id, "sku": sku}


def shopify_sig(body: bytes, secret: str) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
