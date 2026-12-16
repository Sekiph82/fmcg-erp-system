"""M60 INT-R023: personal data (phone numbers, e-mail addresses, names, ID numbers) is masked in stored integration payloads and
in the application's own log lines, not only credentials. No database needed."""
import logging

from app.core.secret_masking import mask_pii, mask_pii_text

STK_CALLBACK = {"Body": {"stkCallback": {
    "MerchantRequestID": "29115-34620561-1", "CheckoutRequestID": "ws_CO_191220191020363925", "ResultCode": 0,
    "CallbackMetadata": {"Item": [{"Name": "Amount", "Value": 1.0}, {"Name": "MpesaReceiptNumber", "Value": "NLJ7RT61SV"},
                                  {"Name": "TransactionDate", "Value": 20191219102115},
                                  {"Name": "PhoneNumber", "Value": 254708374149}]}}}}


def test_text_masks_kenyan_and_international_phones_and_emails_but_not_references_or_amounts():
    raw = ("Customer 0712345678 / +254 712 345 678 / 254712345678 wrote from duka.mama@povu.example about receipt NLJ7RT61SV, "
           "request ws_CO_191220191020363925, amount 1500, date 20191219102115")
    out = mask_pii_text(raw)
    for leak in ("0712345678", "+254 712 345 678", "254712345678", "duka.mama@"):
        assert leak not in out, (leak, out)
    assert "***678" in out and "***@povu.example" in out
    for kept in ("NLJ7RT61SV", "ws_CO_191220191020363925", "1500", "20191219102115"):
        assert kept in out


def test_payload_masks_pii_keys_and_mpesa_name_value_items_keeps_business_fields():
    out = mask_pii({"phone": "254712345678", "PartyA": 254712345678, "email": "a@povu.example", "first_name": "Wanjiru",
                    "LastName": "Otieno", "id_number": "12345678", "amount": 1500, "reference": "INV-POVU-1",
                    "product_name": "POVU AllClean 1 L"})
    assert out["phone"] == "***678" and out["PartyA"] == "***678" and out["email"] == "***@povu.example"
    assert out["first_name"] == out["LastName"] == out["id_number"] == "***"
    assert (out["amount"], out["reference"], out["product_name"]) == (1500, "INV-POVU-1", "POVU AllClean 1 L")
    items = {i["Name"]: i["Value"] for i in mask_pii(STK_CALLBACK)["Body"]["stkCallback"]["CallbackMetadata"]["Item"]}
    assert items["PhoneNumber"] == "***149" and items["MpesaReceiptNumber"] == "NLJ7RT61SV" and items["Amount"] == 1.0
    assert STK_CALLBACK["Body"]["stkCallback"]["CallbackMetadata"]["Item"][3]["Value"] == 254708374149     # input untouched


def test_application_log_lines_are_masked_without_breaking_other_loggers(caplog):
    from app.core.log_redaction import install
    install()
    install()                                                    # idempotent
    caplog.set_level(logging.INFO)
    logging.getLogger("app.services.mpesa_daraja_service").error("Malformed M-Pesa callback: %s | payload=%s",
                                                                ValueError("bad 0712345678"), STK_CALLBACK)
    logging.getLogger("app.services.crm_outbound_service").warning("CRM e-mail %s to %s failed: %s", 7, "duka@povu.example",
                                                                   "token=abc123secret")
    logging.getLogger("app.x").info("plain %d rows", 5)
    text = "\n".join(r.getMessage() for r in caplog.records)
    for leak in ("0712345678", "254708374149", "duka@", "abc123secret"):
        assert leak not in text, (leak, text)
    assert "plain 5 rows" in text and "CRM e-mail 7 to ***@povu.example" in text
    rec = logging.getLogRecordFactory()("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                                         ("127.0.0.1:1", "GET", "/x", "1.1", 200), None)
    assert rec.args == ("127.0.0.1:1", "GET", "/x", "1.1", 200)                 # other loggers' argument tuples are left alone
