"""M60 WooCommerce connector (WooCommerce REST API v3).

Official contract (https://woocommerce.github.io/woocommerce-rest-api-docs/):
  Base {site}/wp-json/wc/v3, HTTP Basic auth with the consumer key / secret OVER HTTPS (plain http only for a local simulator).
  GET  /orders?per_page=100&page=N&status=any&orderby=id&order=asc[&modified_after=ISO]  -> [order]; X-WP-TotalPages header
       order: id, number, status (pending|processing|on-hold|completed|cancelled|refunded|failed|trash), currency, date_created_gmt,
       date_paid_gmt, customer_id (0 = guest), billing{first_name,last_name,email,phone,address_1,city,country}, refunds[{id,total}],
       line_items[{id,name,sku,quantity,total (ex tax, after discount),total_tax}]
  GET  /orders/{id}
  GET  /products?per_page=100&page=N -> [{id,sku,type,manage_stock,stock_quantity}]; GET /products/{id}/variations for type=variable
  PUT  /products/{id} and /products/{id}/variations/{vid}  {"manage_stock": true, "stock_quantity": n}
  Webhooks (created in WooCommerce > Settings > Advanced > Webhooks, secret = WOOCOMMERCE_WEBHOOK_SECRET): POST of the order JSON with
       X-WC-Webhook-Signature = base64(HMAC-SHA256(secret, raw body)), X-WC-Webhook-Topic (order.created|updated|deleted|restored).
Same ERP behaviour as Shopify (ecommerce_import): each order imported once, SKU-matched or recorded FAILED, guests -> web-store customer,
paid orders invoiced. Pending / failed orders (not paid, may be abandoned) are not imported until they move on; cancelled, failed,
trash and refunded orders after import are reconciled by ecommerce_reconcile (cancel when still open, else an exception task).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.provider_http import _is_local_host, provider_client
from app.services import ecommerce_import as imp
from app.services.ecommerce_import import ConnectorError, NormLine, NormOrder
from app.services.ecommerce_reconcile import PlatformOrder

PLATFORM = "WOOCOMMERCE"
PREFIX = "WOO"
PAGE = 100
MAX_PAGES = 40
IMPORTABLE = {"processing", "on-hold", "completed"}     # paid or awaiting a bank transfer; pending/failed are not orders yet
CANCELLED = {"cancelled", "failed", "trash"}


class WooError(ConnectorError):
    pass


def woocommerce_configured() -> bool:
    return bool(settings.WOOCOMMERCE_SITE_URL and settings.WOOCOMMERCE_CONSUMER_KEY and settings.WOOCOMMERCE_CONSUMER_SECRET)


class WooClient:
    def __init__(self, site_url: str, key: str, secret: str, transport: Optional[httpx.AsyncBaseTransport] = None):
        parts = urlsplit((site_url or "").strip())
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.query:
            raise WooError("WOOCOMMERCE_SITE_URL must be the shop address, e.g. https://shop.example.com.")
        if parts.scheme != "https" and not _is_local_host(parts.hostname):
            raise WooError("WooCommerce keys are only sent over HTTPS.")
        self._base = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}/wp-json/wc/v3"
        self._client = provider_client(headers={"Accept": "application/json"}, auth=(key, secret), timeout=httpx.Timeout(25.0),
                                       transport=transport)

    @classmethod
    def from_settings(cls, transport: Optional[httpx.AsyncBaseTransport] = None) -> "WooClient":
        if not woocommerce_configured():
            raise WooError("WooCommerce is not configured (site address, consumer key and secret).")
        return cls(settings.WOOCOMMERCE_SITE_URL, settings.WOOCOMMERCE_CONSUMER_KEY, settings.WOOCOMMERCE_CONSUMER_SECRET, transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        for attempt in range(3):
            try:
                r = await self._client.request(method, f"{self._base}{path}", **kw)
            except httpx.HTTPError as exc:
                raise WooError(f"WooCommerce request failed: {exc.__class__.__name__}") from exc
            if r.status_code in (429, 502, 503) and attempt < 2 and method == "GET":
                await asyncio.sleep(min(float(r.headers.get("Retry-After") or 1), 10.0))
                continue
            if r.status_code in (401, 403):
                raise WooError("WooCommerce refused the consumer key / secret.")
            if r.status_code >= 400:
                raise WooError(f"WooCommerce {method} {path.split('?')[0]} returned {r.status_code}: {r.text[:200]}")
            return r
        raise WooError("WooCommerce kept throttling the request.")

    async def _paged(self, path: str, params: dict[str, Any]) -> list[dict]:
        items: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            r = await self._request("GET", path, params={**params, "per_page": PAGE, "page": page})
            try:
                chunk = r.json()
            except ValueError as exc:
                raise WooError("WooCommerce returned a non-JSON page.") from exc
            if not isinstance(chunk, list):
                raise WooError("WooCommerce returned an unexpected answer (is the REST API enabled?).")
            items.extend(chunk)
            try:
                total = int(r.headers.get("X-WP-TotalPages") or 0)
            except ValueError:
                total = 0
            if len(chunk) < PAGE or (total and page >= total):
                return items
        raise WooError(f"More than {MAX_PAGES * PAGE} records; narrow the date range.")

    async def orders(self, after: Optional[datetime] = None, modified_after: Optional[datetime] = None) -> list[dict]:
        params: dict[str, Any] = {"status": "any", "orderby": "id", "order": "asc"}
        if after is not None:
            params["after"] = after.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        if modified_after is not None:
            params["modified_after"] = modified_after.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        return await self._paged("/orders", params)

    async def order(self, order_id: str) -> dict:
        r = await self._request("GET", f"/orders/{int(order_id)}")
        try:
            return r.json()
        except ValueError as exc:
            raise WooError("WooCommerce returned a non-JSON order.") from exc

    async def stock_keepers(self) -> list[dict]:
        """Every product / variation that can hold stock: {id, parent_id, sku, manage_stock, stock}."""
        out = []
        for p in await self._paged("/products", {}):
            if p.get("type") == "variable":
                for v in await self._paged(f"/products/{int(p['id'])}/variations", {}):
                    out.append({"id": v["id"], "parent_id": p["id"], "sku": v.get("sku") or "",
                                "manage_stock": bool(v.get("manage_stock")), "stock": v.get("stock_quantity")})
            else:
                out.append({"id": p["id"], "parent_id": None, "sku": p.get("sku") or "",
                            "manage_stock": bool(p.get("manage_stock")), "stock": p.get("stock_quantity")})
        return out

    async def set_stock(self, item: dict, quantity: int) -> None:
        path = f"/products/{int(item['parent_id'])}/variations/{int(item['id'])}" if item.get("parent_id") else f"/products/{int(item['id'])}"
        await self._request("PUT", path, json={"manage_stock": True, "stock_quantity": int(quantity)})


def verify_webhook(raw_body: bytes, header: Optional[str], secret: str) -> bool:
    """X-WC-Webhook-Signature = base64(HMAC-SHA256(secret, raw body)); an unset secret rejects everything."""
    if not secret or not header:
        return False
    digest = base64.b64encode(hmac.new(secret.encode(), raw_body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(digest, header.strip())


def _dec(v: Any) -> Decimal:
    return Decimal(str(v or "0"))


def to_norm(order: dict) -> NormOrder:
    lines = []
    for li in order.get("line_items") or []:
        qty = _dec(li.get("quantity"))
        net, tax = _dec(li.get("total")), _dec(li.get("total_tax"))
        rate = (tax / net).quantize(Decimal("0.0001")) if net > 0 else Decimal("0")
        lines.append(NormLine(sku=(li.get("sku") or "").strip(), title=str(li.get("name") or ""), quantity=qty,
                              unit_net=(net / qty) if qty > 0 else Decimal("0"), tax_rate=rate, ref=str(li.get("id") or "")))
    b = order.get("billing") or {}
    cid = order.get("customer_id")
    stamp = str(order.get("date_created_gmt") or "")
    created = imp.parse_ts(stamp if stamp.endswith("Z") or "+" in stamp[10:] else f"{stamp}+00:00")
    return NormOrder(
        external_id=str(order.get("id")), label=str(order.get("number") or order.get("id")), created=created,
        currency=str(order.get("currency") or "KES"), paid=bool(order.get("date_paid_gmt")) or order.get("status") in ("processing", "completed"),
        lines=lines, buyer_id=str(cid) if cid else None,
        buyer={"first_name": b.get("first_name"), "last_name": b.get("last_name"), "email": b.get("email"), "phone": b.get("phone"),
               "address": ", ".join(filter(None, [b.get("address_1"), b.get("address_2")])), "city": b.get("city"), "country": b.get("country")},
        status_text=str(order.get("status") or ""), raw=order)


def to_platform_order(order: dict) -> PlatformOrder:
    status = str(order.get("status") or "").lower()
    lines: dict[str, Decimal] = {}
    for li in order.get("line_items") or []:
        sku, qty = (li.get("sku") or "").strip(), _dec(li.get("quantity"))
        if sku and qty > 0:
            lines[sku] = lines.get(sku, Decimal("0")) + qty
    return PlatformOrder(external_id=str(order.get("id")), cancelled=status in CANCELLED, fully_refunded=status == "refunded",
                         partially_refunded=bool(order.get("refunds")) and status != "refunded", lines=lines,
                         label=str(order.get("number") or order.get("id")), status_text=status)


async def import_orders(db: AsyncSession, client: WooClient, since: Optional[datetime], actor_id, limit: int = 250) -> imp.ImportResult:
    raw = await client.orders(after=since)
    importable = [to_norm(o) for o in raw if str(o.get("status")).lower() in IMPORTABLE]
    result = await imp.import_orders(db, PLATFORM, PREFIX, importable, settings.WOOCOMMERCE_CUSTOMER_ID, settings.WOOCOMMERCE_WAREHOUSE_ID,
                                     actor_id, limit)
    result.skipped += len(raw) - len(importable)   # pending / failed / cancelled / refunded: not (yet) orders to fulfil
    return result


async def sync_inventory(db: AsyncSession, client: WooClient) -> imp.InventoryResult:
    if not settings.WOOCOMMERCE_WAREHOUSE_ID:
        raise WooError("Set the WooCommerce warehouse before syncing inventory.")
    return await imp.push_stock(db, PLATFORM, await client.stock_keepers(), settings.WOOCOMMERCE_WAREHOUSE_ID, client.set_stock, WooError)


async def reconcile_orders(db: AsyncSession, orders: list[dict]):
    from app.services import ecommerce_reconcile as rec
    return await rec.reconcile_many(db, PLATFORM, [(o.get("name") or o.get("number") or o.get("id"), to_platform_order(o)) for o in orders])


async def reconcile_recent(db: AsyncSession, client: WooClient, since: datetime):
    return await reconcile_orders(db, await client.orders(modified_after=since))
