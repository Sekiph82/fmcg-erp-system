"""A van route day is the Nairobi calendar day (UTC+3), while sale times are stored as naive UTC: a sale at 00:30 in Nairobi
is 21:30 UTC of the day before and still belongs to the day-end of its own Nairobi day (found by the DB suite run near midnight)."""
from datetime import date, datetime

from app.services.van_sales_service import route_day_start


def test_route_day_starts_at_nairobi_midnight():
    assert route_day_start(date(2026, 12, 22)) == datetime(2026, 12, 21, 21, 0)


def test_sale_after_nairobi_midnight_is_on_that_day():
    start = route_day_start(date(2026, 12, 22))
    sale = datetime(2026, 12, 21, 21, 30)          # 00:30 on 22 Dec in Nairobi
    assert start <= sale < route_day_start(date(2026, 12, 23))
    assert not (route_day_start(date(2026, 12, 21)) <= sale < start)
