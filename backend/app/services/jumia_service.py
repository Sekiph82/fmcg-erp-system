"""M60 Jumia Seller Center connector (Seller API, Kenya or any country: the base URL is configuration).

Request signing (Seller Center API, the documented scheme shared by the Rocket Internet seller centers):
  every call is GET/POST {base}/?Action=<Action>&Format=JSON&Timestamp=<ISO 8601>&UserID=<seller e-mail>&Version=1.0&Signature=<sig>
  Signature = hex(HMAC-SHA256(API key, "&".join(f"{k}={rawurlencode(v)}" for parameters sorted by name, Signature excluded)))
  Answers: {"SuccessResponse": {"Head": {...}, "Body": {...}}} or {"ErrorResponse": {"Head": {"ErrorCode", "ErrorMessage", ...}}}.
  GetOrders (CreatedAfter | UpdatedAfter, Status, Limit, Offset) -> Body.Orders.Order[]  {OrderId, OrderNumber, CreatedAt, UpdatedAt,
       PaymentMethod, Statuses, CustomerFirstName, CustomerLastName, AddressShipping{...}}
  GetOrderItems (OrderId) -> Body.OrderItems.OrderItem[]  one entry per unit {OrderItemId, Sku/ShopSku, Name, PaidPrice, TaxAmount,
       Currency, Status}
  SetStatusToPackedByMarketplace / SetStatusToReadyToShip (OrderItemIds=[..], DeliveryType, ShippingProvider, TrackingNumber)
  ProductUpdate (POST, XML body <Request><Product><SellerSku/><Quantity/><Price/></Product></Request>)
UNCERTAINTY (no sandbox access when written): the exact action names / field spellings are held in ACTIONS and the ITEM_* maps so a
live difference is a one-line change, and the whole thing is verified only against tests/provider_sim/jumia_app.py, built from the
documentation above. Run the first live import on a small date range.
Same ERP behaviour as the other web shops (ecommerce_import / ecommerce_reconcile). Orders with only canceled/failed/returned items
are not imported; after import they are reconciled (cancel when still open, else an exception task).
"""
from __future__ import annotations

import hashlib
import hmac
import xml.sax.saxutils as xml
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.provider_http import _is_local_host, provider_client
from app.services import ecommerce_import as imp
from app.services.ecommerce_import import ConnectorError, NormLine, NormOrder
from app.services.ecommerce_reconcile import PlatformOrder

PLATFORM = "JUMIA"
PREFIX = "JUM"
PAGE = 100
MAX_PAGES = 40
ACTIONS = {"orders": "GetOrders", "items": "GetOrderItems", "packed": "SetStatusToPackedByMarketplace",
           "ready": "SetStatusToReadyToShip", "product_update": "ProductUpdate"}
DEAD_ITEM = {"canceled", "cancelled", "failed", "returned", "delivery failed", "closed", "return_shipped_by_customer"}
COD_METHODS = {"cashondelivery", "payondelivery", "cod", "pod", "cash_on_delivery"}


class JumiaError(ConnectorError):
    pass


def jumia_configured() -> bool:
    return bool(settings.JUMIA_BASE_URL and settings.JUMIA_USER_ID and settings.JUMIA_API_KEY)


def sign(params: dict[str, str], api_key: str) -> str:
    """Hex HMAC-SHA256 over the name-sorted, percent-encoded query string (Signature itself excluded)."""
    query = "&".join(f"{quote(str(k), safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in sorted(params.items()) if k != "Signature")
    return hmac.new(api_key.encode(), query.encode(), hashlib.sha256).hexdigest()


def _listify(v: Any) -> list:
    return [] if v in (None, "") else v if isinstance(v, list) else [v]


class JumiaClient:
    def __init__(self, base_url: str, user_id: str, api_key: str, transport: Optional[httpx.AsyncBaseTransport] = None):
        parts = urlsplit((base_url or "").strip())
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.query:
            raise JumiaError("JUMIA_BASE_URL must be the Seller Center API address for your country.")
        if parts.scheme != "https" and not _is_local_host(parts.hostname):
            raise JumiaError("Jumia requests are only sent over HTTPS.")
        self._base = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}/"
        self._user, self._key = user_id, api_key
        self._client = provider_client(timeout=httpx.Timeout(25.0), transport=transport)

    @classmethod
    def from_settings(cls, transport: Optional[httpx.AsyncBaseTransport] = None) -> "JumiaClient":
        if not jumia_configured():
            raise JumiaError("Jumia is not configured (API address, UserID and API key).")
        return cls(settings.JUMIA_BASE_URL, settings.JUMIA_USER_ID, settings.JUMIA_API_KEY, transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, action: str, extra: Optional[dict[str, Any]] = None, body: Optional[str] = None) -> dict:
        params = {"Action": action, "Format": "JSON", "Timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                  "UserID": self._user, "Version": "1.0", **{k: str(v) for k, v in (extra or {}).items()}}
        params["Signature"] = sign(params, self._key)
        try:
            r = await (self._client.post(self._base, params=params, content=body, headers={"Content-Type": "application/xml"})
                       if body is not None else self._client.get(self._base, params=params))
        except httpx.HTTPError as exc:
            raise JumiaError(f"Jumia request failed: {exc.__class__.__name__}") from exc
        try:
            data = r.json()
        except ValueError as exc:
            raise JumiaError(f"Jumia answered HTTP {r.status_code} with something that is not JSON.") from exc
        if "ErrorResponse" in data:
            head = data["ErrorResponse"].get("Head") or {}
            raise JumiaError(f"Jumia {action}: {str(head.get('ErrorMessage') or head.get('ErrorCode') or 'error')[:200]}")
        if r.status_code >= 400 or "SuccessResponse" not in data:
            raise JumiaError(f"Jumia {action} returned HTTP {r.status_code}.")
        return data["SuccessResponse"].get("Body") or {}

    async def orders(self, created_after: Optional[datetime] = None, updated_after: Optional[datetime] = None) -> list[dict]:
        out: list[dict] = []
        for page in range(MAX_PAGES):
            extra: dict[str, Any] = {"Limit": PAGE, "Offset": page * PAGE, "SortBy": "created_at", "SortDirection": "ASC"}
            if created_after is not None:
                extra["CreatedAfter"] = created_after.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
            if updated_after is not None:
                extra["UpdatedAfter"] = updated_after.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
            chunk = _listify(((await self._call(ACTIONS["orders"], extra)).get("Orders") or {}).get("Order"))
            out.extend(chunk)
            if len(chunk) < PAGE:
                return out
        raise JumiaError(f"More than {MAX_PAGES * PAGE} orders; narrow the date range.")

    async def order_items(self, order_id: str) -> list[dict]:
        body = await self._call(ACTIONS["items"], {"OrderId": order_id})
        return _listify((body.get("OrderItems") or {}).get("OrderItem"))

    async def with_items(self, orders: list[dict]) -> list[dict]:
        return [{**o, "_items": await self.order_items(str(o["OrderId"]))} for o in orders]

    async def ready_to_ship(self, item_ids: list[str], tracking_number: str, shipping_provider: str, delivery_type: str = "dropshipping") -> None:
        ids = "[" + ",".join(str(int(i)) for i in item_ids) + "]"
        await self._call(ACTIONS["packed"], {"OrderItemIds": ids, "DeliveryType": delivery_type, "ShippingProvider": shipping_provider})
        await self._call(ACTIONS["ready"], {"OrderItemIds": ids, "DeliveryType": delivery_type, "ShippingProvider": shipping_provider,
                                           "TrackingNumber": tracking_number})

    async def update_products(self, rows: list[dict]) -> None:
        """rows: {sku, quantity, price?}; one ProductUpdate request carries them all."""
        parts = []
        for r in rows:
            price = f"<Price>{Decimal(str(r['price'])):.2f}</Price>" if r.get("price") is not None else ""
            parts.append(f"<Product><SellerSku>{xml.escape(str(r['sku']))}</SellerSku><Quantity>{int(r['quantity'])}</Quantity>{price}</Product>")
        await self._call(ACTIONS["product_update"], body='<?xml version="1.0" encoding="UTF-8" ?><Request>' + "".join(parts) + "</Request>")


def _sku(item: dict) -> str:
    return str(item.get("Sku") or item.get("SellerSku") or item.get("ShopSku") or "").strip()


def _alive(items: list[dict]) -> list[dict]:
    return [i for i in items if str(i.get("Status") or "").lower() not in DEAD_ITEM]


def to_norm(order: dict) -> NormOrder:
    groups: dict[str, NormLine] = {}
    for it in _alive(order.get("_items") or []):
        paid, tax = Decimal(str(it.get("PaidPrice") or it.get("ItemPrice") or 0)), Decimal(str(it.get("TaxAmount") or 0))
        net = paid - tax
        sku = _sku(it)
        key = f"{sku}|{net}|{tax}"
        if key in groups:
            groups[key].quantity += 1
        else:
            groups[key] = NormLine(sku=sku, title=str(it.get("Name") or ""), quantity=Decimal(1), unit_net=net,
                                   tax_rate=(tax / net).quantize(Decimal("0.0001")) if net > 0 else Decimal("0"), ref=str(it.get("OrderItemId") or ""))
    first = (order.get("_items") or [{}])[0]
    ship = order.get("AddressShipping") or {}
    return NormOrder(
        external_id=str(order.get("OrderId")), label=str(order.get("OrderNumber") or order.get("OrderId")),
        created=imp.parse_ts(str(order.get("CreatedAt") or "").replace(" ", "T")), currency=str(first.get("Currency") or "KES"),
        paid=str(order.get("PaymentMethod") or "").replace(" ", "").lower() not in COD_METHODS, lines=list(groups.values()), buyer_id=None,
        buyer={"first_name": order.get("CustomerFirstName"), "last_name": order.get("CustomerLastName"), "phone": ship.get("Phone"),
               "address": ship.get("Address1"), "city": ship.get("City"), "country": ship.get("Country")},
        status_text=str(order.get("Statuses", {}).get("Status") if isinstance(order.get("Statuses"), dict) else order.get("Statuses") or ""), raw=order)


def to_platform_order(order: dict) -> PlatformOrder:
    items = order.get("_items") or []
    live = _alive(items)
    lines: dict[str, Decimal] = {}
    for it in live:
        lines[_sku(it)] = lines.get(_sku(it), Decimal("0")) + 1
    return PlatformOrder(external_id=str(order.get("OrderId")), cancelled=bool(items) and not live, lines={k: v for k, v in lines.items() if k},
                         label=str(order.get("OrderNumber") or order.get("OrderId")))


async def import_orders(db: AsyncSession, client: JumiaClient, since: Optional[datetime], actor_id, limit: int = 250) -> imp.ImportResult:
    raw = await client.orders(created_after=since)
    full = await client.with_items(raw)
    importable = [to_norm(o) for o in full if _alive(o["_items"])]
    result = await imp.import_orders(db, PLATFORM, PREFIX, importable, settings.JUMIA_CUSTOMER_ID, settings.JUMIA_WAREHOUSE_ID, actor_id, limit)
    result.skipped += len(full) - len(importable)
    return result


async def sync_inventory(db: AsyncSession, client: JumiaClient) -> imp.InventoryResult:
    """Jumia has no product listing in this flow: every ERP product with a SKU in the warehouse is pushed by SellerSku in one request."""
    from sqlalchemy import select
    from app.models.master import Product
    if not settings.JUMIA_WAREHOUSE_ID:
        raise JumiaError("Set the Jumia warehouse before syncing inventory.")
    import uuid
    stock = await imp.available_by_product(db, uuid.UUID(settings.JUMIA_WAREHOUSE_ID))
    products = (await db.execute(select(Product).where(Product.id.in_(list(stock))))).scalars().all() if stock else []
    from app.models.integrations import EcommerceProductMapping, SyncStatus
    from datetime import datetime as _dt
    known = {m.external_product_id: m for m in (await db.execute(select(EcommerceProductMapping).where(
        EcommerceProductMapping.source_platform == PLATFORM))).scalars()}
    result = imp.InventoryResult()
    for i in range(0, len(products), 50):
        batch = products[i:i + 50]
        rows = []
        for p in batch:
            row = {"sku": p.sku, "quantity": int(Decimal(str(stock[p.id])))}
            if settings.JUMIA_PUSH_PRICE and p.selling_price is not None:
                row["price"] = p.selling_price
            rows.append(row)
        try:
            await client.update_products(rows)
            ok, status = len(rows), SyncStatus.SYNCED
            result.synced += ok
        except JumiaError as exc:
            status = SyncStatus.FAILED
            result.failed += len(rows)
            result.errors.append(str(exc)[:300])
        for p in batch:
            m = known.get(p.sku) or EcommerceProductMapping(source_platform=PLATFORM, external_product_id=p.sku)
            m.external_sku, m.product_id, m.sync_status, m.last_sync_at = p.sku, p.id, status, _dt.now(timezone.utc)
            db.add(m)
    await db.flush()
    return result


async def mark_ready_to_ship(db: AsyncSession, client: JumiaClient, external_order_id: str, tracking_number: str, shipping_provider: str) -> int:
    """ERP -> Jumia status update: the order's live items become packed + ready to ship. Returns the number of items updated."""
    items = _alive(await client.order_items(external_order_id))
    if not items:
        raise JumiaError("Jumia order has no open items to ship.")
    await client.ready_to_ship([str(i["OrderItemId"]) for i in items], tracking_number, shipping_provider)
    return len(items)


async def reconcile_orders(db: AsyncSession, orders: list[dict]):
    from app.services import ecommerce_reconcile as rec
    return await rec.reconcile_many(db, PLATFORM, [(o.get("OrderNumber") or o.get("OrderId"), to_platform_order(o)) for o in orders])


async def reconcile_recent(db: AsyncSession, client: JumiaClient, since: datetime):
    return await reconcile_orders(db, await client.with_items(await client.orders(updated_after=since)))
