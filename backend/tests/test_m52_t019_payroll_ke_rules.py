"""M52.S01.T019 Kenya statutory rules: SHIF (2.75 %, minimum KES 300, from Oct 2024) and NSSF Tier I / II by period."""
from decimal import Decimal as D

from app.services.payroll_ke_service import SHIF_FROM, calc_shif, nssf_split


def test_shif_is_2_75_percent_with_a_300_minimum():
    assert calc_shif(D("50000")) == D("1375.00")
    assert calc_shif(D("100000")) == D("2750.00")
    assert calc_shif(D("5000")) == D("300")        # 137.50 -> minimum
    assert calc_shif(D("10909")) == D("300.00")    # 299.9975 rounds to 300.00
    assert SHIF_FROM == (2024, 10)


def test_nssf_feb_2025_tiers():
    assert nssf_split(D("50000"), (2025, 3)) == (D("480.00"), D("2520.00"))   # 6 % of 8,000 + 6 % of 42,000 = 3,000
    assert nssf_split(D("72000"), (2025, 2)) == (D("480.00"), D("3840.00"))   # UEL: 480 + 3,840 = 4,320
    assert sum(nssf_split(D("500000"), (2026, 1))) == D("4320.00")            # capped at the UEL (Year 3 ends 31 Jan 2026)
    assert sum(nssf_split(D("500000"), (2026, 11))) == D("6480.00")           # M57 D2: Year 4 from Feb 2026 (9,000 / 108,000)
    assert nssf_split(D("5000"), (2025, 6)) == (D("300.00"), D("0.00"))       # below the LEL: tier I only


def test_nssf_before_feb_2025_uses_the_year_one_limits():
    assert nssf_split(D("50000"), (2024, 12)) == (D("420.00"), D("1740.00"))  # LEL 7,000 / UEL 36,000, max 2,160
    assert sum(nssf_split(D("500000"), (2024, 6))) == D("2160.00")
