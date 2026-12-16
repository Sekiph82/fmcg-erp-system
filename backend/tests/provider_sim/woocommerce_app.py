"""WooCommerce REST API v3 simulator (M60), synthetic, local only. Contract per https://woocommerce.github.io/woocommerce-rest-api-docs/ :
  HTTP Basic auth (consumer key / secret); 401 {"code": "woocommerce_rest_cannot_view"} otherwise.
  GET /wp-json/wc/v3/orders?per_page&page&status&orderby&order&after&modified_after -> [order] + X-WP-Total / X-WP-TotalPages
  GET /wp-json/wc/v3/orders/{id}
  GET /wp-json/wc/v3/products?per_page&page ; GET /products/{id}/variations ; PUT /products/{id} and /products/{pid}/variations/{vid}
       {"manage_stock": true, "stock_quantity": n}
Controls (not WooCommerce): POST /_sim/orders {order...} upserts an order (date_modified_gmt is set to now), POST /_sim/products {product,
variations?}, GET /_sim/state. POST /_sim/fail {"path": "/orders", "status": 503, "times": 1} makes a path answer an error.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

SIM_KEY, SIM_SECRET = "ck_povu_sim", "cs_povu_sim"
BASE = "http://woo-sim.test"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def create_woocommerce_app() -> FastAPI:
    app = FastAPI()
    st = app.state.sim = {"orders": {}, "products": {}, "variations": {}, "calls": [], "fail": {}}

    def _auth(authorization: Optional[str]):
        want = base64.b64encode(f"{SIM_KEY}:{SIM_SECRET}".encode()).decode()
        if authorization != f"Basic {want}":
            return JSONResponse({"code": "woocommerce_rest_cannot_view", "message": "Sorry, you cannot list resources.",
                                 "data": {"status": 401}}, status_code=401)
        return None

    def _failing(path: str):
        f = st["fail"].get(path)
        if f and f["times"] > 0:
            f["times"] -= 1
            return JSONResponse({"code": "sim_error"}, status_code=f["status"])
        return None

    def _page(items: list, per_page: int, page: int):
        total_pages = max(1, -(-len(items) // per_page))
        return JSONResponse(items[(page - 1) * per_page: page * per_page],
                            headers={"X-WP-Total": str(len(items)), "X-WP-TotalPages": str(total_pages)})

    @app.get("/wp-json/wc/v3/orders")
    async def orders(request: Request, authorization: Optional[str] = Header(None), per_page: int = 10, page: int = 1,
                     status: str = "any", after: str = "", modified_after: str = ""):
        if (bad := _auth(authorization)) or (bad := _failing("/orders")):
            return bad
        st["calls"].append(("GET", "/orders", dict(request.query_params)))
        rows = sorted(st["orders"].values(), key=lambda o: o["id"])
        if status != "any":
            rows = [o for o in rows if o["status"] == status]
        if after:
            rows = [o for o in rows if o["date_created_gmt"] > after]
        if modified_after:
            rows = [o for o in rows if o["date_modified_gmt"] >= modified_after]
        return _page(rows, per_page, page)

    @app.get("/wp-json/wc/v3/orders/{oid}")
    async def order(oid: int, authorization: Optional[str] = Header(None)):
        if (bad := _auth(authorization)):
            return bad
        o = st["orders"].get(oid)
        return o if o else JSONResponse({"code": "woocommerce_rest_shop_order_invalid_id", "message": "Invalid ID.", "data": {"status": 404}}, status_code=404)

    @app.get("/wp-json/wc/v3/products")
    async def products(authorization: Optional[str] = Header(None), per_page: int = 10, page: int = 1):
        if (bad := _auth(authorization)):
            return bad
        return _page(sorted(st["products"].values(), key=lambda p: p["id"]), per_page, page)

    @app.get("/wp-json/wc/v3/products/{pid}/variations")
    async def variations(pid: int, authorization: Optional[str] = Header(None), per_page: int = 10, page: int = 1):
        if (bad := _auth(authorization)):
            return bad
        return _page([v for v in st["variations"].values() if v["parent_id"] == pid], per_page, page)

    @app.put("/wp-json/wc/v3/products/{pid}")
    async def put_product(pid: int, request: Request, authorization: Optional[str] = Header(None)):
        if (bad := _auth(authorization)) or (bad := _failing("/products")):
            return bad
        p, b = st["products"].get(pid), await request.json()
        if p is None:
            return JSONResponse({"code": "woocommerce_rest_product_invalid_id", "message": "Invalid ID.", "data": {"status": 404}}, status_code=404)
        p.update({k: b[k] for k in ("manage_stock", "stock_quantity") if k in b})
        st["calls"].append(("PUT", f"/products/{pid}", b))
        return p

    @app.put("/wp-json/wc/v3/products/{pid}/variations/{vid}")
    async def put_variation(pid: int, vid: int, request: Request, authorization: Optional[str] = Header(None)):
        if (bad := _auth(authorization)):
            return bad
        v, b = st["variations"].get(vid), await request.json()
        if v is None or v["parent_id"] != pid:
            return JSONResponse({"code": "woocommerce_rest_product_variation_invalid_id", "message": "Invalid ID.", "data": {"status": 404}}, status_code=404)
        v.update({k: b[k] for k in ("manage_stock", "stock_quantity") if k in b})
        st["calls"].append(("PUT", f"/products/{pid}/variations/{vid}", b))
        return v

    @app.post("/_sim/orders")
    async def sim_order(request: Request):
        o = await request.json()
        o["date_modified_gmt"] = _now()
        st["orders"][o["id"]] = o
        return {"ok": True}

    @app.post("/_sim/products")
    async def sim_product(request: Request):
        b = await request.json()
        for v in b.pop("variations", []):
            st["variations"][v["id"]] = {"parent_id": b["id"], "manage_stock": False, "stock_quantity": None, **v}
        st["products"][b["id"]] = {"type": "simple", "manage_stock": False, "stock_quantity": None, **b}
        return {"ok": True}

    @app.post("/_sim/fail")
    async def sim_fail(request: Request):
        b = await request.json()
        st["fail"][b["path"]] = {"status": b["status"], "times": b.get("times", 1)}
        return {"ok": True}

    @app.get("/_sim/state")
    async def sim_state():
        return {"products": st["products"], "variations": st["variations"], "orders": list(st["orders"])}

    return app
