"""M60 INT-077 / G-10: KRA eTIMS OSCU connector against a local OSCU simulator. No DB."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.core import provider_http
from app.models.tax_regulatory import ETimsStatus
from app.services.etims_connector import get_etims_connector
from app.services.etims_oscu import OscuETIMSConnector
from app.services.etims_retry_queue import due_for_retry
from tests.provider_sim.etims_oscu_app import CMC_KEY, create_etims_oscu_app

PAYLOAD = {"tin": "P000000000X", "bhfId": "00", "sdcId": "SER1", "invoiceNo": "POVU-INV-0001", "invoiceDate": "2026-12-16",
           "custNm": "POVU Safi Duka", "custTin": "", "currency": "KES", "subtotal": 1000.0, "taxAmt": 160.0, "totalAmt": 1160.0,
           "itemList": [{"itemSeq": 1, "itemNm": "POVU-ALC-1L", "itemCd": "KE2NTXU0000001", "itemClsCd": "5020230602",
                         "taxTyCd": "B", "qty": 10.0, "unitPrice": 100.0, "discountRt": 0.0, "taxRt": 0.16,
                         "taxAmt": 160.0, "lineTotal": 1000.0}]}


def settings(**kw):
    base = dict(ETIMS_PROVIDER="oscu", ETIMS_API_URL="http://oscu.test", ETIMS_PIN="P000000000X", ETIMS_BRANCH_ID="00",
                ETIMS_DEVICE_SERIAL_NO="SER1", ETIMS_ENV="sandbox", ETIMS_CMC_KEY="", ETIMS_FIELD_MAP_JSON="",
                ETIMS_DUPLICATE_CODES="924", ETIMS_QR_URL_TEMPLATE="https://qr.example.test/r?Data={tin}{bhf}{rcptSign}",
                ETIMS_CONFIGURED=True, ETIMS_SALES_SUBMIT_PATH="/x")
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def sim():
    app = create_etims_oscu_app()
    provider_http.set_test_transport(httpx.ASGITransport(app=app))
    yield app
    provider_http.set_test_transport(None)


def run(c):
    return asyncio.run(c)


def test_factory_selects_oscu_only_when_configured():
    assert isinstance(get_etims_connector(settings()), OscuETIMSConnector)
    assert get_etims_connector(settings(ETIMS_CONFIGURED=False)).PROVIDER_NAME == "simulation"
    assert get_etims_connector(settings(ETIMS_PROVIDER="http")).__class__.__name__ == "HttpETIMSConnector"


def test_initialise_then_sale_gives_cu_number_signature_and_qr(sim):
    c = OscuETIMSConnector(settings())
    assert run(c.submit_invoice(PAYLOAD)).error_code == "NOT_INITIALISED"        # never sells before initialisation
    info = run(c.initialize())
    assert info["ok"] and "cmcKey" not in str(info) and c.get_cmc_key() == CMC_KEY
    r = run(c.submit_invoice(PAYLOAD))
    assert r.success and r.status == "ACCEPTED"
    assert r.control_unit_invoice_no == "SIM-SDC-0001/1" and r.signed_invoice_hash == "SIGN00000001SIM"
    assert r.invoice_qr_data == "https://qr.example.test/r?Data=P000000000X00SIGN00000001SIM"
    sent = sim.state.sales["POVU-INV-0001"]
    assert sent["taxblAmtB"] == 1000.0 and sent["taxAmtB"] == 160.0 and sent["taxRtB"] == 16.0 and sent["totAmt"] == 1160.0


def test_duplicate_invoice_number_is_not_sent_twice_as_new(sim):
    c = OscuETIMSConnector(settings(ETIMS_CMC_KEY=CMC_KEY))
    assert run(c.submit_invoice(PAYLOAD)).success
    again = run(c.submit_invoice(PAYLOAD))
    assert again.status == "REJECTED" and again.error_code == "DUPLICATE" and len(sim.state.sales) == 1


def test_offline_goes_to_retry_pending_and_resend_succeeds(sim):
    c = OscuETIMSConnector(settings(ETIMS_CMC_KEY=CMC_KEY))
    sim.state.down = True
    r = run(c.submit_invoice(PAYLOAD))
    assert (r.success, r.status, r.error_code) == (False, "RETRY_PENDING", "NETWORK_ERROR") and not sim.state.sales
    sim.state.down = False
    assert run(c.submit_invoice(PAYLOAD)).status == "ACCEPTED"


def test_wrong_key_and_bad_totals_are_rejected_not_retried(sim):
    assert run(OscuETIMSConnector(settings(ETIMS_CMC_KEY="nope")).submit_invoice(PAYLOAD)).status == "REJECTED"
    c = OscuETIMSConnector(settings(ETIMS_CMC_KEY=CMC_KEY))
    r = run(c.submit_invoice({**PAYLOAD, "itemList": []}))
    assert r.status == "REJECTED"


def test_register_item_and_sync(sim):
    c = OscuETIMSConnector(settings(ETIMS_CMC_KEY=CMC_KEY))
    assert run(c.register_item({"itemCd": "KE2NTXU0000001", "itemClsCd": "5020230602", "itemNm": "POVU-ALC-1L", "taxTyCd": "B", "dftPrc": 100}))["ok"]
    assert not run(c.register_item({"itemCd": "X", "itemNm": "no class"}))["ok"]
    assert run(c.sync_codes())["data"]["clsList"][0]["cdCls"] == "04"
    assert run(c.sync_notices())["data"]["noticeList"]


def test_field_map_renames_fields_for_the_real_sandbox(sim):
    c = OscuETIMSConnector(settings(ETIMS_FIELD_MAP_JSON='{"custNm": "customerName"}'))
    assert "customerName" in c.build_sales_body(PAYLOAD) and "custNm" not in c.build_sales_body(PAYLOAD)


def test_cancel_requires_credit_note():
    r = run(OscuETIMSConnector(settings()).cancel_invoice("ref", "x"))
    assert r.error_code == "CREDIT_NOTE_REQUIRED"


def test_retry_queue_backoff_and_limits():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    def sub(attempts, ago_min, status=ETimsStatus.RETRY_PENDING, payload={"a": 1}):
        return SimpleNamespace(status=status, attempt_count=attempts, request_payload=payload,
                               last_attempt_at=now - timedelta(minutes=ago_min))
    assert due_for_retry(sub(1, 2), now, 8) and not due_for_retry(sub(3, 2), now, 8)    # waits 4 minutes after 3 attempts
    assert not due_for_retry(sub(8, 999), now, 8) and not due_for_retry(sub(1, 999, ETimsStatus.ACCEPTED), now, 8)
    assert not due_for_retry(sub(1, 999, payload=None), now, 8)


def test_retry_queue_run_resends_stored_payload_and_marks_accepted(sim):
    from app.services.etims_retry_queue import run_retry_queue
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    sub = SimpleNamespace(status=ETimsStatus.RETRY_PENDING, attempt_count=1, request_payload=PAYLOAD, created_at=now,
                          last_attempt_at=now - timedelta(minutes=30), retry_count=1, error_code="NETWORK_ERROR")

    class Scalars:
        def all(self): return [sub]

    class Res:
        def scalars(self): return Scalars()
        def scalar_one_or_none(self): return sub          # the per-submission claim (own audit A10)

    class FakeDb:
        committed = 0
        async def execute(self, q): return Res()
        async def commit(self): self.committed += 1

    db = FakeDb()
    out = run(run_retry_queue(db, OscuETIMSConnector(settings(ETIMS_CMC_KEY=CMC_KEY)), now=now))
    assert out["accepted"] == 1 and sub.status == ETimsStatus.ACCEPTED and sub.control_unit_invoice_no == "SIM-SDC-0001/1"
    assert sub.attempt_count == 2 and db.committed == 1
