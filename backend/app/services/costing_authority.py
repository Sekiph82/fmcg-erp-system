"""M57.S01.T021 (audit E14): the one authoritative product unit cost for readers that need "what does a unit cost us".

Order (first that exists wins): the latest period of the product cost roll-up (`product_costs`; actual cost per unit when the period
has one, else that period's standard), else the product's own standard cost (`products.standard_cost`). BOM cost roll-ups
(`advanced_boms.standard_*`) feed the standard through the costing process; FIFO cost layers stay the stock valuation and COGS
source and are not a unit-cost opinion. The source is returned with the value so a reader can show where it came from.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def product_unit_cost(db: AsyncSession, product_id: uuid.UUID) -> tuple[Optional[Decimal], Optional[str]]:
    from app.models.finance import ProductCost
    from app.models.master import Product
    row = (await db.execute(select(ProductCost).where(ProductCost.product_id == product_id)
                            .order_by(ProductCost.period_ym.desc()).limit(1))).scalar_one_or_none()
    if row is not None:
        if row.actual_cost_per_unit is not None:
            return Decimal(row.actual_cost_per_unit), f"product_costs:{row.period_ym}:actual"
        if row.standard_cost_per_unit is not None:
            return Decimal(row.standard_cost_per_unit), f"product_costs:{row.period_ym}:standard"
    standard = (await db.execute(select(Product.standard_cost).where(Product.id == product_id))).scalar_one_or_none()
    if standard is not None:
        return Decimal(standard), "products.standard_cost"
    return None, None
