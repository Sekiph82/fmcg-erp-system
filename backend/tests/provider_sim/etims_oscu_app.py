"""Local stand-in for the KRA eTIMS OSCU API (synthetic, local only), written from the published OSCU flow.

Endpoints: /selectInitOsdcInfo, /saveItem, /saveTrnsSalesOsdc, /selectCodeList, /selectNoticeList. It checks the tin / bhfId /
cmcKey headers, that the sale totals add up, and rejects a repeated invoice number (resultCd 924 here; KRA's real code must be
confirmed in its sandbox). `app.state.down = True` answers HTTP 503 (offline test). All keys and numbers are invented."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

CMC_KEY = "SIM-CMC-KEY-NOT-REAL"


def create_etims_oscu_app() -> FastAPI:
    app = FastAPI(title="POVU eTIMS OSCU simulator (synthetic, local only)")
    app.state.down = False
    app.state.sales = {}
    app.state.items = {}
    app.state.calls = []

    def res(code, msg, data=None):
        return {"resultCd": code, "resultMsg": msg, "resultDt": "20261216120000", "data": data}

    def guard(request: Request, body: dict, need_key=True):
        app.state.calls.append(request.url.path)
        if app.state.down:
            return JSONResponse({"error": "maintenance"}, status_code=503)
        if request.headers.get("tin") != body.get("tin") or request.headers.get("bhfId") != body.get("bhfId"):
            return JSONResponse(res("901", "tin/bhfId header and body disagree"))
        if need_key and request.headers.get("cmcKey") != CMC_KEY:
            return JSONResponse(res("902", "invalid cmcKey"))
        return None

    @app.post("/selectInitOsdcInfo")
    async def init(request: Request):
        body = await request.json()
        if (bad := guard(request, body, need_key=False)):
            return bad
        if not body.get("dvcSrlNo"):
            return res("903", "device serial missing")
        return res("000", "Successful", {"taxprNm": "POVU Synthetic Ltd", "bhfNm": "Head Office", "sdcId": "SIM-SDC-0001",
                                         "mrcNo": "SIMMRC01", "dvcId": "SIMDVC01", "cmcKey": CMC_KEY})

    @app.post("/saveItem")
    async def save_item(request: Request):
        body = await request.json()
        if (bad := guard(request, body)):
            return bad
        if not (body.get("itemCd") and body.get("itemClsCd") and body.get("taxTyCd")):
            return res("910", "item code, class and tax type required")
        app.state.items[body["itemCd"]] = body
        return res("000", "Successful")

    @app.post("/saveTrnsSalesOsdc")
    async def sale(request: Request):
        body = await request.json()
        if (bad := guard(request, body)):
            return bad
        items = body.get("itemList") or []
        if not items:
            return res("910", "no items")
        if abs(sum(i["totAmt"] for i in items) - body["totAmt"]) > 0.02:
            return res("911", "total does not match item lines")
        if abs(sum(body.get(f"taxblAmt{t}", 0) for t in "ABCDE") - body["totTaxblAmt"]) > 0.02:
            return res("912", "taxable amounts do not match")
        if body["invcNo"] in app.state.sales:
            return res("924", "invoice number already sent")
        n = len(app.state.sales) + 1
        data = {"rcptNo": n, "intrlData": f"INTRL{n:08d}", "rcptSign": f"SIGN{n:08d}SIM", "totRcptNo": n,
                "vsdcRcptPbctDate": "20261216120001", "sdcId": "SIM-SDC-0001", "mrcNo": "SIMMRC01"}
        app.state.sales[body["invcNo"]] = body
        return res("000", "Successful", data)

    @app.post("/selectCodeList")
    async def codes(request: Request):
        body = await request.json()
        if (bad := guard(request, body)):
            return bad
        return res("000", "Successful", {"clsList": [{"cdCls": "04", "cdClsNm": "Taxation Type",
                                                      "dtlList": [{"cd": "B", "cdNm": "B-16.00%"}, {"cd": "A", "cdNm": "A-Exempt"}]}]})

    @app.post("/selectNoticeList")
    async def notices(request: Request):
        body = await request.json()
        if (bad := guard(request, body)):
            return bad
        return res("000", "Successful", {"noticeList": [{"noticeNo": 1, "title": "Synthetic notice"}]})

    return app
