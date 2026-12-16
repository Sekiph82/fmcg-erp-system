"""KRA eTIMS OSCU direct connector (M60 INT-077 / G-10).

Flow (KRA eTIMS OSCU API, JSON over HTTPS, base URL = ETIMS_API_URL, sandbox or production):
  1. initialize()          POST /selectInitOsdcInfo {tin, bhfId, dvcSrlNo}  -> data.cmcKey (keep it in ETIMS_CMC_KEY)
  2. register_item()       POST /saveItem                                   (each product once)
  3. submit_invoice()      POST /saveTrnsSalesOsdc                          -> data.rcptNo, sdcId, rcptSign, intrlData ...
  4. sync_codes/notices    POST /selectCodeList, /selectNoticeList          (lastReqDt = yyyymmddHHMMSS)
  Later calls send headers tin, bhfId, cmcKey. resultCd "000" is success.

Offline: a network error, timeout or HTTP 5xx returns status RETRY_PENDING; the retry queue (etims_retry_queue) resends the
stored payload later. The invoice number is the idempotency key on KRA's side.

ASSUMPTIONS TO CONFIRM against the KRA sandbox (written from the published OSCU spec as recalled, not from a live system):
  endpoint names, field names (override any of them with ETIMS_FIELD_MAP_JSON), resultCd "000" = success, the CU invoice
  number format "<sdcId>/<rcptNo>", the receipt QR URL (ETIMS_QR_URL_TEMPLATE), and which resultCd means "duplicate"
  (ETIMS_DUPLICATE_CODES, empty until KRA confirms)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Optional

from app.core.provider_http import provider_client
from app.services.etims_connector import ETimsConnectorResponse

TAX_TYPES = ("A", "B", "C", "D", "E")
SALE_OK = "000"


def _kra_dt(d: Optional[datetime] = None, date_only: bool = False) -> str:
    d = d or datetime.now(timezone.utc)
    return d.strftime("%Y%m%d" if date_only else "%Y%m%d%H%M%S")


def _money(v: Any) -> float:
    return float(Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class OscuETIMSConnector:
    PROVIDER_NAME = "kra_oscu"

    def __init__(self, settings: Any, cmc_key: Optional[str] = None) -> None:
        self.s = settings
        self.base = settings.ETIMS_API_URL.rstrip("/")
        self.environment = getattr(settings, "ETIMS_ENV", "sandbox")
        self.cmc_key = cmc_key or getattr(settings, "ETIMS_CMC_KEY", "") or ""
        raw = getattr(settings, "ETIMS_FIELD_MAP_JSON", "") or ""
        self.field_map: Dict[str, str] = json.loads(raw) if raw else {}
        self.duplicate_codes = {c.strip() for c in (getattr(settings, "ETIMS_DUPLICATE_CODES", "") or "").split(",") if c.strip()}

    def f(self, name: str) -> str:
        return self.field_map.get(name, name)

    def _body(self, **fields: Any) -> Dict[str, Any]:
        return {self.f(k): v for k, v in fields.items()}

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json", "tin": self.s.ETIMS_PIN, "bhfId": self.s.ETIMS_BRANCH_ID}
        if self.cmc_key:
            h["cmcKey"] = self.cmc_key
        return h

    async def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        async with provider_client(timeout=20.0) as client:
            resp = await client.post(f"{self.base}{path}", json=body, headers=self._headers())
        if resp.status_code >= 500:
            raise ConnectionError(f"KRA returned HTTP {resp.status_code}")
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {"resultCd": str(resp.status_code), "resultMsg": resp.text[:300]}
        data.setdefault("_http", resp.status_code)
        return data

    # ── 1. device initialisation ────────────────────────────────────────────────
    async def initialize(self) -> Dict[str, Any]:
        """Initialise the OSCU device; keeps the cmcKey on this instance. Returns device info WITHOUT the key
        (the caller stores the key via get_cmc_key() in the secret store)."""
        data = await self._post("/selectInitOsdcInfo", self._body(tin=self.s.ETIMS_PIN, bhfId=self.s.ETIMS_BRANCH_ID,
                                                                  dvcSrlNo=self.s.ETIMS_DEVICE_SERIAL_NO))
        info = data.get("data") or {}
        ok = data.get("resultCd") == SALE_OK and info.get("cmcKey")
        if ok:
            self.cmc_key = info["cmcKey"]
        return {"ok": bool(ok), "result_code": data.get("resultCd"), "message": data.get("resultMsg"),
                "device": {k: info.get(k) for k in ("taxprNm", "bhfNm", "sdcId", "mrcNo", "dvcId") if info.get(k)}}

    def get_cmc_key(self) -> str:
        return self.cmc_key

    # ── 3. sales ────────────────────────────────────────────────────────────────
    def build_sales_body(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Map the ERP invoice payload (build_etims_payload) to a saveTrnsSalesOsdc body."""
        buckets = {t: {"taxbl": 0.0, "tax": 0.0, "rate": 0.0} for t in TAX_TYPES}
        items = []
        for it in payload.get("itemList", []):
            tt = it.get("taxTyCd") or "D"
            qty, price = float(it["qty"]), float(it["unitPrice"])
            supply = _money(qty * price)
            dc_amt = _money(supply * float(it.get("discountRt", 0)) / 100)
            taxbl = _money(it["lineTotal"])
            tax = _money(it["taxAmt"])
            b = buckets.get(tt, buckets["D"])
            b["taxbl"] += taxbl; b["tax"] += tax
            b["rate"] = float(it.get("taxRt", 0)) * 100
            items.append(self._body(itemSeq=it["itemSeq"], itemCd=it["itemCd"], itemClsCd=it["itemClsCd"], itemNm=it["itemNm"],
                                    pkgUnitCd="NT", pkg=1, qtyUnitCd="U", qty=qty, prc=price, splyAmt=supply,
                                    dcRt=float(it.get("discountRt", 0)), dcAmt=dc_amt, taxTyCd=tt, taxblAmt=taxbl,
                                    taxAmt=tax, totAmt=_money(taxbl + tax)))
        total_tax = _money(sum(b["tax"] for b in buckets.values()))
        total_taxbl = _money(sum(b["taxbl"] for b in buckets.values()))
        inv_date = str(payload.get("invoiceDate", ""))[:10].replace("-", "")
        body = self._body(
            tin=payload["tin"], bhfId=payload["bhfId"], invcNo=payload["invoiceNo"], orgInvcNo=0,
            custTin=payload.get("custTin") or None, custNm=payload.get("custNm") or None,
            salesTyCd="N", rcptTyCd="S", pmtTyCd="01", salesSttsCd="02",
            cfmDt=_kra_dt(), salesDt=inv_date or _kra_dt(date_only=True), totItemCnt=len(items),
            totTaxblAmt=total_taxbl, totTaxAmt=total_tax, totAmt=_money(total_taxbl + total_tax),
            prchrAcptcYn="N", regrNm="POVU ERP", regrId="POVU-ERP", modrNm="POVU ERP", modrId="POVU-ERP",
            itemList=items)
        for t, b in buckets.items():
            body[self.f(f"taxblAmt{t}")] = _money(b["taxbl"])
            body[self.f(f"taxRt{t}")] = b["rate"]
            body[self.f(f"taxAmt{t}")] = _money(b["tax"])
        return body

    def _qr(self, rcpt_sign: str) -> str:
        return self.s.ETIMS_QR_URL_TEMPLATE.format(tin=self.s.ETIMS_PIN, bhf=self.s.ETIMS_BRANCH_ID, rcptSign=rcpt_sign)

    def _resp(self, **kw) -> ETimsConnectorResponse:
        return ETimsConnectorResponse(provider_name=self.PROVIDER_NAME, environment=self.environment, **kw)

    async def submit_invoice(self, payload: Dict[str, Any]) -> ETimsConnectorResponse:
        if not self.cmc_key:
            # never auto-initialise here: device initialisation is a deliberate one-time step
            return self._resp(success=False, status="ERROR", error_code="NOT_INITIALISED",
                              error_message="OSCU device is not initialised: run POST /tax/etims/oscu/initialize and store ETIMS_CMC_KEY")
        try:
            data = await self._post("/saveTrnsSalesOsdc", self.build_sales_body(payload))
        except Exception as exc:   # offline / timeout / 5xx: keep for the retry queue, never lose the invoice
            return self._resp(success=False, status="RETRY_PENDING", error_code="NETWORK_ERROR",
                              error_message=f"KRA unreachable: {exc}"[:300])
        code = str(data.get("resultCd", data.get("_http")))
        if code == SALE_OK and not ((data.get("data") or {}).get("rcptNo") and (data.get("data") or {}).get("rcptSign")):
            # INT-R020: KRA took the sale but returned no receipt number / signature: a receipt cannot be printed and a resend would be
            # a duplicate. SUBMITTED is never resent automatically; the receipt is confirmed on the KRA portal.
            return self._resp(success=False, status="SUBMITTED", provider_reference=f"{self.s.ETIMS_PIN}-{payload['invoiceNo']}",
                              kra_response_code=code, kra_response_message=data.get("resultMsg"), raw_response=data,
                              error_code="NO_RECEIPT",
                              error_message="KRA accepted the sale without a receipt number or signature: confirm it on the KRA "
                                            "portal, do not resend")
        if code == SALE_OK:
            d = data["data"]
            sdc, rcpt = d.get("sdcId"), d.get("rcptNo")
            sign = d["rcptSign"]
            return self._resp(success=True, status="ACCEPTED", provider_reference=f"{self.s.ETIMS_PIN}-{payload['invoiceNo']}",
                              control_unit_invoice_no=f"{sdc}/{rcpt}" if sdc else str(rcpt), signed_invoice_hash=sign or d.get("intrlData"),
                              invoice_qr_data=self._qr(sign), kra_response_code=code, kra_response_message=data.get("resultMsg"),
                              accepted_at=datetime.now(timezone.utc), raw_response=data)
        if code in self.duplicate_codes:
            return self._resp(success=False, status="REJECTED", error_code="DUPLICATE", kra_response_code=code,
                              kra_response_message=data.get("resultMsg"), raw_response=data,
                              error_message="KRA says this invoice number was already sent: confirm the receipt on the KRA portal, do not resend")
        return self._resp(success=False, status="REJECTED", kra_response_code=code, kra_response_message=data.get("resultMsg"),
                          error_code=code, error_message=str(data.get("resultMsg") or "rejected")[:300], raw_response=data)

    async def submit_sales_invoice(self, payload: Dict[str, Any]) -> ETimsConnectorResponse:
        return await self.submit_invoice(payload)

    # ── 2/4. item registration and code/notice sync ─────────────────────────────
    async def register_item(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """item: itemCd, itemClsCd, itemTyCd (1 raw, 2 finished, 3 service), itemNm, taxTyCd, dftPrc, pkgUnitCd, qtyUnitCd, orgnNatCd."""
        body = self._body(tin=self.s.ETIMS_PIN, bhfId=self.s.ETIMS_BRANCH_ID, itemTyCd=item.get("itemTyCd", "2"),
                          orgnNatCd=item.get("orgnNatCd", "KE"), pkgUnitCd=item.get("pkgUnitCd", "NT"),
                          qtyUnitCd=item.get("qtyUnitCd", "U"), isrcAplcbYn="N", useYn="Y", regrNm="POVU ERP", regrId="POVU-ERP",
                          modrNm="POVU ERP", modrId="POVU-ERP",
                          **{k: item[k] for k in ("itemCd", "itemClsCd", "itemNm", "taxTyCd", "dftPrc") if k in item})
        data = await self._post("/saveItem", body)
        return {"ok": data.get("resultCd") == SALE_OK, "result_code": data.get("resultCd"), "message": data.get("resultMsg")}

    async def sync_codes(self, last_req_dt: str = "20180101000000") -> Dict[str, Any]:
        data = await self._post("/selectCodeList", self._body(tin=self.s.ETIMS_PIN, bhfId=self.s.ETIMS_BRANCH_ID, lastReqDt=last_req_dt))
        return {"ok": data.get("resultCd") == SALE_OK, "result_code": data.get("resultCd"), "data": data.get("data") or {}}

    async def sync_notices(self, last_req_dt: str = "20180101000000") -> Dict[str, Any]:
        data = await self._post("/selectNoticeList", self._body(tin=self.s.ETIMS_PIN, bhfId=self.s.ETIMS_BRANCH_ID, lastReqDt=last_req_dt))
        return {"ok": data.get("resultCd") == SALE_OK, "result_code": data.get("resultCd"), "data": data.get("data") or {}}

    # ── connector protocol bits OSCU does not offer as such ─────────────────────
    async def cancel_invoice(self, provider_reference: str, reason: str) -> ETimsConnectorResponse:
        return self._resp(success=False, status="FAILED", provider_reference=provider_reference, error_code="CREDIT_NOTE_REQUIRED",
                          error_message="OSCU has no cancel call: issue a credit note (refund sale) for the invoice instead")

    async def get_submission_status(self, provider_reference: str) -> ETimsConnectorResponse:
        return self._resp(success=False, status="FAILED", provider_reference=provider_reference, error_code="NOT_SUPPORTED",
                          error_message="OSCU answers synchronously with the receipt; there is no status poll")

    async def health_check(self) -> Dict[str, Any]:
        return {"status": "ok" if self.cmc_key else "not_initialised", "provider": self.PROVIDER_NAME, "environment": self.environment,
                "live": True, "initialised": bool(self.cmc_key)}
