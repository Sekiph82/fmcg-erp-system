"""M57.S01.T008 (audit D1, D3): Kenya PAYE (no DB needed; the statutory tables are stubbed to the built-in fallback).

D1: from the December 2024 computation SHIF and the Affordable Housing Levy are deducted from pay before PAYE (Tax Laws
(Amendment) Act 2024, in force 27 Dec 2024). Before that only NSSF was deducted. D3: the first band is 0-24,000 inclusive, so it
taxes 24,000 shillings, not 24,001. Figures are worked by hand below from the published bands (10 % / 25 % / 30 %) and the
KES 2,400 monthly personal relief. Synthetic employee.
"""
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.services import payroll_ke_service as svc


def test_first_band_taxes_exactly_24000():
    assert svc._calc_paye_builtin(D("24000")) == D("2400.00")
    assert svc._calc_paye_builtin(D("32333")) == D("4483.25")            # 2,400 + 8,333 x 25 %
    bands = [SimpleNamespace(lower_limit=lo, upper_limit=hi, rate=r) for lo, hi, r in
             [(D("0"), D("24000"), D("0.10")), (D("24001"), D("32333"), D("0.25")), (D("32334"), D("500000"), D("0.30"))]]
    assert svc._calc_paye(D("24000"), bands) == D("2400.00")
    assert svc._calc_paye(D("100000"), bands) == svc._calc_paye_builtin(D("100000")) == D("24783.35")


async def _calc(monkeypatch, year, month):
    async def none(*a, **k):
        return None

    async def empty(*a, **k):
        return []

    monkeypatch.setattr(svc, "_get_tax_bands", empty)
    monkeypatch.setattr(svc, "_get_nhif_tiers", empty)
    monkeypatch.setattr(svc, "_get_statutory_rate", none)
    profile = SimpleNamespace(basic_salary=D("100000"), housing_allowance=D("0"), transport_allowance=D("0"), other_allowances=None)
    return await svc.calculate_employee(None, profile, year, period_month=month)


@pytest.mark.asyncio
async def test_shif_and_housing_levy_reduce_taxable_pay_from_december_2024(monkeypatch):
    r = await _calc(monkeypatch, 2025, 1)
    # NSSF Jan 2025 (Feb 2024 limits): 7,000 x 6 % + 29,000 x 6 % = 2,160; SHIF 2,750; AHL 1,500
    assert (r["nssf_employee"], r["nhif_amount"], r["housing_levy"]) == (D("2160.00"), D("2750.00"), D("1500.00"))
    assert r["taxable_income"] == D("93590.00")
    # 2,400 + 2,083.25 + 61,257 x 30 % = 22,860.35, less 2,400 relief
    assert r["paye_amount"] == D("20460.35")


@pytest.mark.asyncio
async def test_before_december_2024_only_nssf_is_deducted(monkeypatch):
    r = await _calc(monkeypatch, 2024, 11)
    assert r["taxable_income"] == D("97840.00")                           # 100,000 - 2,160
    assert r["paye_amount"] == D("21735.35")                                     # 2,400 + 2,083.25 + 65,507 x 30 % - 2,400
