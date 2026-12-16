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


# ── the standard Kenya column sets (owner decision 2026-12-16) ──────────────────────────────────────────────────────────────────────

KENYA = {
    "general_ledger_journal": "date,journal_no,document_type,document_no,account_code,account_name,description,debit_kes,credit_kes,currency,fx_rate,amount_fcy,cost_centre,branch,reference,posted_by",
    "sales_invoices": "invoice_date,invoice_no,etims_cu_invoice_no,customer_code,customer_name,customer_kra_pin,net_kes,vat_rate,vat_kes,total_kes,currency,fx_rate,due_date,payment_status,sales_order_no,branch",
    "purchase_invoices": "invoice_date,supplier_invoice_no,internal_no,supplier_code,supplier_name,supplier_kra_pin,net_kes,vat_rate,vat_kes,withholding_tax_kes,total_kes,currency,fx_rate,due_date,purchase_order_no,payment_status",
    "receipts_payments": "date,receipt_or_payment_no,direction,party_code,party_name,method,mpesa_receipt_no,bank_reference,amount_kes,currency,allocated_invoice_nos",
    "vat_summary": "period,output_vat_standard,output_vat_zero_rated,output_vat_exempt,input_vat,withholding_vat_credits,net_vat_payable",
    "trial_balance": "account_code,account_name,opening_debit,opening_credit,period_debit,period_credit,closing_debit,closing_credit",
}


def test_kenya_default_columns_are_exactly_the_agreed_sets():
    for ds, cols in KENYA.items():
        assert pk.DATASET_COLUMNS[ds] == cols.split(","), ds
        assert ds in pk.FETCH
    assert list(pk.DATASET_COLUMNS)[:6] == list(KENYA)                       # the Kenya package comes first


def test_column_map_is_validated_and_kept_in_the_delivery():
    ok = pk.clean_delivery({"column_map": {"sales_invoices": {"vat_kes": " VAT Amount ", "net_kes": ""}}})
    assert ok["column_map"] == {"sales_invoices": {"vat_kes": "VAT Amount"}}
    for bad in ({"nope": {"a": "b"}}, {"sales_invoices": {"not_a_column": "x"}}, ["x"]):
        with pytest.raises(pk.PackageError):
            pk.clean_delivery({"column_map": bad})


@pytest.mark.asyncio
async def test_build_writes_header_rows_renames_and_totals_reconcile(monkeypatch):
    from decimal import Decimal as D

    from app.services import m60_sync_channels as ch
    d0 = date(2026, 11, 3)
    sales = [{"invoice_date": d0, "invoice_no": "POVU-INV-1", "net_kes": D("1000.00"), "vat_kes": D("160.00"), "total_kes": D("1160.00"), "_tax_class": "STANDARD"},
             {"invoice_date": d0, "invoice_no": "POVU-INV-2", "net_kes": D("500.00"), "vat_kes": D("0.00"), "total_kes": D("500.00"), "_tax_class": "ZERO_RATED"},
             {"invoice_date": d0, "invoice_no": "POVU-INV-3", "net_kes": D("300.00"), "vat_kes": D("0.00"), "total_kes": D("300.00"), "_tax_class": "EXEMPT"}]
    purch = [{"invoice_date": d0, "supplier_invoice_no": "PI-1", "net_kes": D("200.00"), "vat_kes": D("32.00"), "total_kes": D("232.00")}]

    async def s(db, a, b):
        return sales

    async def p(db, a, b):
        return purch
    monkeypatch.setitem(pk.FETCH, "sales_invoices", s)
    monkeypatch.setitem(pk.FETCH, "purchase_invoices", p)
    monkeypatch.setattr(pk, "_sales_invoices", s)
    monkeypatch.setattr(pk, "_purchase_invoices", p)
    data, _, _, summary = await pk.build(None, date(2026, 11, 1), date(2026, 11, 30), ["sales_invoices", "purchase_invoices", "vat_summary"], "zip",
                                         {"sales_invoices": {"vat_kes": "VAT Amount"}})
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(data))
    hdr, rows = ch.parse_file("sales_invoices.csv", z.read("sales_invoices.csv"))
    assert z.read("sales_invoices.csv").decode("utf-8-sig").splitlines()[0] == KENYA["sales_invoices"].replace("vat_kes", "VAT Amount")
    assert len(rows) == 3
    assert z.read("purchase_invoices.csv").decode("utf-8-sig").splitlines()[0] == KENYA["purchase_invoices"]
    vat = ch.parse_file("vat_summary.csv", z.read("vat_summary.csv"))[1][0]
    assert z.read("vat_summary.csv").decode("utf-8-sig").splitlines()[0] == KENYA["vat_summary"]
    # the VAT summary is the sum of the invoices
    assert D(vat["output_vat_standard"]) == D(summary["sales_invoices"]["totals"]["vat_kes"]) == D("160.00")
    assert D(vat["output_vat_zero_rated"]) == D("500.00") and D(vat["output_vat_exempt"]) == D("300.00")
    assert D(vat["input_vat"]) == D(summary["purchase_invoices"]["totals"]["vat_kes"]) == D("32.00")
    assert vat["withholding_vat_credits"] == "" and D(vat["net_vat_payable"]) == D("128.00") and vat["period"] == "2026-11"
