"""M52: a production order with a mistyped year is refused with a validation error (422), not a 500 from the date conversion."""
import uuid
from datetime import datetime

import pytest
from pydantic import ValidationError

from app.schemas.production import ProductionOrderCreate


def _order(start: datetime, end: datetime) -> dict:
    return dict(order_no="PO-POVU-1", product_id=uuid.uuid4(), recipe_id=uuid.uuid4(), planned_quantity="100",
                target_warehouse_id=uuid.uuid4(), scheduled_start=start, scheduled_end=end)


def test_normal_dates_accepted():
    o = ProductionOrderCreate(**_order(datetime(2026, 12, 16, 8), datetime(2026, 12, 16, 17)))
    assert o.scheduled_start.year == 2026


@pytest.mark.parametrize("year", [4706, 1970, 2101])
def test_implausible_year_refused(year):
    with pytest.raises(ValidationError, match="between the years 2000 and 2100"):
        ProductionOrderCreate(**_order(datetime(year, 3, 4, 8), datetime(2026, 3, 4, 17)))
