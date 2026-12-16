"""M60 INT-R020: an HTTP 200 is not a fiscal acceptance; unsupported cancel/status calls answer instead of crashing and never
downgrade a submission; the HTTP integrator skeleton never runs in production; an OSCU sale without a receipt is not marked
ACCEPTED and is not resent; a POS reprint does not resend a sale KRA already has. No DB, no network."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.models.tax_regulatory import ETimsStatus
from app.services.etims_connector import HttpETIMSConnector
from app.services.etims_oscu import OscuETIMSConnector
from app.services.etims_retry_queue import due_for_retry
from tests.test_m60_etims_oscu import PAYLOAD, settings as oscu_settings


def run(c):
    return asyncio.run(c)


def _http(env="sandbox"):
    s = SimpleNamespace(ETIMS_ENV=env, ETIMS_API_URL="http://integrator.test", ETIMS_SALES_SUBMIT_PATH="/sales")
    return HttpETIMSConnector(api_url=s.ETIMS_API_URL, submit_path=s.ETIMS_SALES_SUBMIT_PATH, settings=s)


def _answer(body: dict, status: int = 200):
    async def handler(request):
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


def test_a_2xx_with_a_refusal_code_is_rejected_not_submitted():
    from app.core import provider_http
    provider_http.set_test_transport(_answer({"resultCd": "901", "resultMsg": "Invalid TIN"}))
    try:
        r = run(_http().submit_invoice({"invoiceNo": "POVU-INV-R020"}))
    finally:
        provider_http.set_test_transport(None)
    assert (r.success, r.status, r.error_code, r.kra_response_message) == (False, "REJECTED", "901", "Invalid TIN")


def test_a_2xx_with_a_success_code_stays_submitted():
    from app.core import provider_http
    provider_http.set_test_transport(_answer({"resultCd": "000", "rcptNo": "KRA-77"}))
    try:
        r = run(_http().submit_invoice({"invoiceNo": "POVU-INV-R020"}))
    finally:
        provider_http.set_test_transport(None)
    assert (r.success, r.status, r.control_unit_invoice_no) == (True, "SUBMITTED", "KRA-77")


def test_the_http_skeleton_never_fiscalises_in_production_and_cancel_status_answer():
    called = MagicMock()
    with patch("app.services.etims_connector.provider_client", called):
        r = run(_http("production").submit_invoice({"invoiceNo": "POVU-INV-R020"}))
    assert (r.success, r.status, r.error_code) == (False, "ERROR", "NOT_PRODUCTION_READY") and not called.called
    c, s = run(_http().cancel_invoice("REF-1", "wrong price")), run(_http().get_submission_status("REF-1"))
    assert (c.success, c.error_code, s.success, s.error_code) == (False, "NOT_SUPPORTED", False, "NOT_SUPPORTED")


def test_an_oscu_sale_without_receipt_number_or_signature_is_not_accepted_and_not_resent():
    c = OscuETIMSConnector(oscu_settings(ETIMS_CMC_KEY="k"))
    for d in ({"rcptNo": 5, "sdcId": "SDC"}, {"rcptSign": "S", "sdcId": "SDC"}, None):
        c._post = AsyncMock(return_value={"resultCd": "000", "resultMsg": "It is succeeded", "data": d})
        r = run(c.submit_invoice(PAYLOAD))
        assert (r.success, r.status, r.error_code) == (False, "SUBMITTED", "NO_RECEIPT")
        sub = SimpleNamespace(status=ETimsStatus(r.status), attempt_count=1, request_payload=PAYLOAD, last_attempt_at=None)
        assert due_for_retry(sub, datetime.now(timezone.utc), 8) is False


@pytest.mark.parametrize("action", ["cancel", "poll"])
def test_an_unsupported_cancel_or_poll_never_downgrades_an_accepted_submission(monkeypatch, action):
    from app.api.v1.endpoints import tax_regulatory as ep
    from app.schemas.tax_regulatory import ETimsCancelRequest
    monkeypatch.setattr("app.services.etims_connector.get_etims_connector",
                        lambda _s: OscuETIMSConnector(oscu_settings(ETIMS_CMC_KEY="k")))     # OSCU: no cancel, no status poll
    sub = SimpleNamespace(id="s1", status=ETimsStatus.ACCEPTED, provider_reference="P000000000X-POVU-INV-0001", attempt_count=1,
                          retry_count=1, error_code=None, control_unit_invoice_no="SIM-SDC-0001/1")
    res = MagicMock()
    res.scalar_one_or_none.return_value = sub
    db = SimpleNamespace(execute=AsyncMock(return_value=res), commit=AsyncMock(), refresh=AsyncMock())
    with pytest.raises(HTTPException) as e:
        if action == "cancel":
            run(ep.cancel_etims("s1", ETimsCancelRequest(reason="wrong price", allow_cancel_accepted=True), db, SimpleNamespace(id="u")))
        else:
            run(ep.poll_etims_status("s1", db, SimpleNamespace(id="u")))
    assert e.value.status_code == 409
    assert (sub.status, sub.attempt_count, sub.error_code) == (ETimsStatus.ACCEPTED, 1, None) and not db.commit.called


@pytest.mark.parametrize("state", ["SUBMITTED", "PENDING", "ACCEPTED"])
def test_a_pos_reprint_does_not_resend_a_sale_kra_already_has(monkeypatch, state):
    from app.api.v1.endpoints import pos
    from app.models.pos import POSSaleStatus
    sent = MagicMock()
    monkeypatch.setattr("app.services.etims_connector.get_etims_connector", sent)
    s = SimpleNamespace(etims_status=state, status=POSSaleStatus.COMPLETED, sale_type="SALE")
    db = SimpleNamespace(refresh=AsyncMock(), commit=AsyncMock())
    run(pos._etims_submit(db, s))
    assert not sent.called and not db.commit.called
