"""M60.G4 accountant package (no DB): periods, schedule, delivery validation, dataset shape."""
from datetime import date, datetime, timezone

import pytest

from app.services import m60_accountant_package as pk


def test_periods_are_calendar_correct():
    assert pk.period_dates("previous_month", date(2026, 1, 15)) == (date(2025, 12, 1), date(2025, 12, 31))
    assert pk.period_dates("previous_month", date(2026, 3, 1)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert pk.period_dates("previous_week", date(2026, 12, 16)) == (date(2026, 12, 7), date(2026, 12, 13))     # Wednesday -> Mon..Sun before
    assert pk.period_dates("yesterday", date(2026, 12, 16)) == (date(2026, 12, 15), date(2026, 12, 15))
    assert pk.period_dates("month_to_date", date(2026, 12, 16)) == (date(2026, 12, 1), date(2026, 12, 16))
    assert pk.period_dates("year_to_date", date(2026, 12, 16)) == (date(2026, 1, 1), date(2026, 12, 16))
    with pytest.raises(pk.PackageError):
        pk.period_dates("last_decade")


def test_next_run_is_in_the_future_at_a_quiet_hour():
    n = datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc)                     # a Wednesday
    assert pk.next_run("daily", n) == datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc)
    assert pk.next_run("weekly", n) == datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)      # next Monday
    assert pk.next_run("monthly", n) == datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)
    assert pk.next_run("manual", n) is None
    assert pk.next_run("weekly", datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc)) == datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)   # Monday: a week on


def test_delivery_is_validated_and_capped():
    assert pk.clean_delivery({"emails": [" a@povu-demo.test "], "channel_id": "x", "junk": 1}) == {"emails": ["a@povu-demo.test"], "channel_id": "x"}
    with pytest.raises(pk.PackageError):
        pk.clean_delivery({"emails": ["nope"]})
    assert len(pk.clean_delivery({"emails": [f"u{i}@povu-demo.test" for i in range(30)]})["emails"]) == 10


def test_every_dataset_has_a_query_and_no_dataset_holds_payroll_or_personal_columns():
    assert set(pk.FETCH) == set(pk.DATASET_COLUMNS)
    for cols in pk.DATASET_COLUMNS.values():
        assert not {"bank_account", "mpesa_number", "salary_grade", "email", "phone"} & set(cols)
