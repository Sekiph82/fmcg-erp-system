"""Jumia Seller Center API simulator (M60), synthetic, local only, built from the documented request-signing scheme:
  GET/POST /?Action=...&Format=JSON&Timestamp=...&UserID=...&Version=1.0&Signature=hex(HMAC-SHA256(api key, sorted percent-encoded query))
  A wrong / missing signature or unknown UserID answers ErrorResponse E007 "Login failed. Signature mismatching".
  GetOrders (CreatedAfter, UpdatedAfter, Limit, Offset), GetOrderItems (OrderId), SetStatusToPackedByMarketplace and SetStatusToReadyToShip
  (OrderItemIds=[1,2], DeliveryType, ShippingProvider, TrackingNumber), ProductUpdate (XML POST body).
Controls (not Jumia): POST /_sim/orders {order, items[]} upserts, POST /_sim/cancel {OrderId, OrderItemId?} cancels items,
GET /_sim/state.
"""
from __future__ import annotations

import hashlib
import html
import hmac
import re
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

SIM_USER, SIM_KEY = "seller@povu-sim.test", "jumia-sim-api-key"
BASE = "http://jumia-sim.test"


def _err(code: str, msg: str, action: str = "") -> JSONResponse:
    return JSONResponse({"ErrorResponse": {"Head": {"RequestAction": action, "ErrorType": "Sender", "ErrorCode": code, "ErrorMessage": msg}}})


def _ok(body: dict, action: str) -> dict:
    return {"SuccessResponse": {"Head": {"RequestAction": action, "ResponseType": "Orders"}, "Body": body}}


def create_jumia_app() -> FastAPI:
    app = FastAPI()
    st = app.state.sim = {"orders": {}, "items": {}, "stock": {}, "calls": []}

    @app.api_route("/", methods=["GET", "POST"])
    async def api(request: Request):
        q = dict(request.query_params)
        action = q.get("Action", "")
        sig = q.pop("Signature", "")
        want = hmac.new(SIM_KEY.encode(), "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(q.items())).encode(),
                        hashlib.sha256).hexdigest()
        if q.get("UserID") != SIM_USER or not hmac.compare_digest(sig, want):
            return _err("7", "E007: Login failed. Signature mismatching", action)
        st["calls"].append((action, q))
        if action == "GetOrders":
            rows = sorted(st["orders"].values(), key=lambda o: (o["CreatedAt"], o["OrderId"]))
            if q.get("CreatedAfter"):
                rows = [o for o in rows if o["CreatedAt"] > q["CreatedAfter"].replace("T", " ").replace("+00:00", "")]
            if q.get("UpdatedAfter"):
                rows = [o for o in rows if o["UpdatedAt"] >= q["UpdatedAfter"].replace("T", " ").replace("+00:00", "")]
            off, lim = int(q.get("Offset", 0)), int(q.get("Limit", 100))
            page = rows[off: off + lim]
            # the real API collapses a single element to an object
            return _ok({"Orders": {"Order": page[0] if len(page) == 1 else page}}, action)
        if action == "GetOrderItems":
            oid = int(q.get("OrderId", 0))
            if oid not in st["orders"]:
                return _err("30", "E030: Order not found", action)
            return _ok({"OrderItems": {"OrderItem": st["items"].get(oid, [])}}, action)
        if action in ("SetStatusToPackedByMarketplace", "SetStatusToReadyToShip"):
            ids = [int(x) for x in re.findall(r"\d+", q.get("OrderItemIds", ""))]
            if not ids or not q.get("ShippingProvider") or (action.endswith("ReadyToShip") and not q.get("TrackingNumber")):
                return _err("1", "E001: Missing parameter", action)
            new = "packed" if "Packed" in action else "ready_to_ship"
            hit = 0
            for items in st["items"].values():
                for it in items:
                    if it["OrderItemId"] in ids:
                        it["Status"], hit = new, hit + 1
                        it["TrackingCode"] = q.get("TrackingNumber", it.get("TrackingCode"))
            return _ok({}, action) if hit else _err("1", "E001: Order item not found", action)
        if action == "ProductUpdate":
            xml = (await request.body()).decode()
            for m in re.finditer(r"<Product>(.*?)</Product>", xml, re.S):
                sku = html.unescape(re.search(r"<SellerSku>(.*?)</SellerSku>", m.group(1)).group(1))
                qty = int(re.search(r"<Quantity>(\d+)</Quantity>", m.group(1)).group(1))
                price = re.search(r"<Price>([\d.]+)</Price>", m.group(1))
                st["stock"][sku] = {"quantity": qty, "price": float(price.group(1)) if price else None}
            return _ok({}, action)
        return _err("2", f"E002: Invalid Action {action}", action)

    @app.post("/_sim/orders")
    async def sim_order(request: Request):
        b = await request.json()
        o = b["order"]
        o["UpdatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        st["orders"][o["OrderId"]] = o
        st["items"][o["OrderId"]] = b["items"]
        return {"ok": True}

    @app.post("/_sim/cancel")
    async def sim_cancel(request: Request):
        b = await request.json()
        for it in st["items"][b["OrderId"]]:
            if b.get("OrderItemId") in (None, it["OrderItemId"]):
                it["Status"] = "canceled"
        st["orders"][b["OrderId"]]["UpdatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return {"ok": True}

    @app.get("/_sim/state")
    async def sim_state():
        return {"stock": st["stock"], "items": {str(k): v for k, v in st["items"].items()}}

    return app
