"""M60 generic web-shop / marketplace order import and stock push, shared by the WooCommerce and Jumia connectors.

A connector turns its platform's orders into `NormOrder` (net prices, tax rate as a fraction) and calls `import_orders`; the rest is the
same contract the Shopify connector keeps: each platform order is imported once (unique platform + external id), becomes a DRAFT
sales order in the configured warehouse only when every line's SKU matches an ERP product (else the mapping is FAILED with the
reason and no order exists), registered buyers become native ONLINE customers linked by platform customer id (never matched by
e-mail), guest buyers use the configured web-store customer, and a paid order is invoiced and mailed through the marketplace
invoice flow. Stock push sets the platform's quantity to the warehouse's unblocked, in-date, non-quarantined available stock.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import sales as sales_crud
from app.models.integrations import CrmCustomerMapping, EcommerceOrderMapping, EcommerceProductMapping, SyncStatus
from app.models.inventory import Lot, Stock, StockType
from app.models.marketing import AcquisitionSource, CRMProfile
from app.models.master import Product
from app.models.sales import Customer, CustomerChannel, OrderSource, PaymentMethod


class ConnectorError(RuntimeError):
    pass


@dataclass
class NormLine:
    sku: str
    title: str
    quantity: Decimal
    unit_net: Decimal                 # price per unit before tax, after line discounts
    tax_rate: Decimal = Decimal("0")  # fraction, e.g. 0.16
    ref: str = ""


@dataclass
class NormOrder:
    external_id: str
    label: str                        # human order number
    created: datetime
    currency: str
    paid: bool
    lines: list[NormLine]
    buyer_id: Optional[str] = None    # platform customer id; None = guest
    buyer: dict = field(default_factory=dict)   # first_name,last_name,email,phone,address,city,country
    status_text: str = ""
    raw: Any = None


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class InventoryResult:
    synced: int = 0
    unmatched: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


def money(value: Any) -> Decimal:
    return Decimal(str(value or "0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _text(value: Any, size: int) -> Optional[str]:
    value = str(value or "").strip()
    return value[:size] or None


def parse_ts(value: Any) -> datetime:
    try:
        v = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _uuid(value: str, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ConnectorError(f"{name} must be a UUID.") from exc


async def _resolve_customer(db: AsyncSession, platform: str, prefix: str, order: NormOrder, fallback: Customer) -> Customer:
    if not order.buyer_id:
        return fallback
    buyer_id = str(order.buyer_id)[:200]
    mapping = (await db.execute(select(CrmCustomerMapping).where(
        CrmCustomerMapping.crm_provider == platform, CrmCustomerMapping.external_crm_id == buyer_id))).scalar_one_or_none()
    day = order.created.date()
    if mapping is not None:
        customer = await db.get(Customer, mapping.customer_id)
        if customer is None or not customer.is_active:
            raise ConnectorError(f"ERP customer linked to {platform.title()} customer {buyer_id} is inactive.")
        mapping.last_sync_at = datetime.now(timezone.utc)
        profile = (await db.execute(select(CRMProfile).where(CRMProfile.customer_id == customer.id))).scalar_one_or_none()
        if profile is not None:
            profile.last_touch_source = platform.lower()
            profile.last_contact_date = max(profile.last_contact_date or day, day)
        return customer
    b = order.buyer
    name = " ".join(filter(None, [_text(b.get("first_name"), 100), _text(b.get("last_name"), 100)])) \
        or _text(b.get("email"), 255) or f"{platform.title()} customer {buyer_id}"
    customer = Customer(
        code=f"{prefix}-C-{buyer_id}"[:50], name=name[:255], contact_person=name[:255], email=_text(b.get("email"), 255),
        phone=_text(b.get("phone"), 50), address=_text(b.get("address"), 2000), city=_text(b.get("city"), 100),
        country=_text(b.get("country"), 100), channel=CustomerChannel.ONLINE,
        currency=(order.currency or fallback.currency or "KES")[:10], payment_terms_days=0, is_prepaid=True,
        company_id=fallback.company_id, branch_id=fallback.branch_id, sales_region_id=fallback.sales_region_id,
        sales_team_id=fallback.sales_team_id, customer_group_id=fallback.customer_group_id,
        notes=f"Created from {platform.title()} customer {buyer_id}")
    db.add(customer)
    await db.flush()
    db.add_all([
        CrmCustomerMapping(customer_id=customer.id, crm_provider=platform, external_crm_id=buyer_id, sync_status=SyncStatus.SYNCED,
                           sync_direction="PULL", last_sync_at=datetime.now(timezone.utc)),
        CRMProfile(customer_id=customer.id, acquisition_source=AcquisitionSource.DIRECT, acquisition_channel=platform,
                   first_touch_source=platform.lower(), last_touch_source=platform.lower(), last_contact_date=day,
                   preferred_contact_method="email" if customer.email else None)])
    await db.flush()
    return customer


async def _import_one(db: AsyncSession, platform: str, prefix: str, order: NormOrder, mapping: EcommerceOrderMapping,
                      customer: Customer, warehouse_id: str, actor_id: uuid.UUID) -> Optional[str]:
    mapping.external_order_no = order.label[:200]
    mapping.raw_payload = json.dumps(order.raw, default=str)[:20000] if order.raw is not None else None
    mapping.last_sync_at = datetime.now(timezone.utc)
    open_lines = [l for l in order.lines if l.quantity > 0]
    skus = [l.sku for l in open_lines if l.sku]
    products = {p.sku: p for p in (await db.execute(select(Product).where(Product.sku.in_(skus)))).scalars()} if skus else {}
    missing = sorted({l.sku or f"<no SKU: {l.title}>" for l in open_lines if not l.sku or l.sku not in products})
    if missing or not open_lines:
        error = f"Unknown SKU(s): {', '.join(missing)[:900]}" if missing else "Order has no open line items."
        mapping.sync_status, mapping.error_message = SyncStatus.FAILED, error
        db.add(mapping)
        await db.flush()
        return error
    customer = await _resolve_customer(db, platform, prefix, order, customer)
    so_lines = []
    for l in open_lines:
        product = products[l.sku]
        so_lines.append({"line_no": len(so_lines) + 1, "product_id": product.id, "ordered_quantity": l.quantity,
                         "unit": getattr(product.uom, "value", str(product.uom)),
                         "unit_price": max(l.unit_net, Decimal("0")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
                         "tax_rate": l.tax_rate.quantize(Decimal("0.0001")), "discount_pct": Decimal("0"),
                         "notes": f"{platform.title()} line {l.ref}"[:200]})
    day = order.created.date()
    so = await sales_crud.create_so(db, {
        "order_no": f"{prefix}-{order.label.lstrip('#')}"[:50], "customer_id": customer.id, "order_date": day,
        "requested_delivery_date": day, "warehouse_id": uuid.UUID(warehouse_id),
        "currency": (order.currency or customer.currency or "KES")[:3], "source": OrderSource.ECOMMERCE,
        "payment_method": PaymentMethod.BANK_TRANSFER if order.paid else PaymentMethod.CREDIT,
        "company_id": customer.company_id, "branch_id": customer.branch_id,
        "notes": f"Imported from {platform.title()} order {order.label} ({order.status_text or 'unknown'}); shipping and order-level charges are not included",
        "lines": so_lines}, created_by_id=actor_id)
    mapping.so_id, mapping.sync_status, mapping.error_message = so.id, SyncStatus.SYNCED, None
    db.add(mapping)
    await db.flush()
    if order.paid:
        from app.services.invoice_delivery_service import invoice_paid_marketplace_order
        b = order.buyer
        await invoice_paid_marketplace_order(db, so.id, b.get("email"),
                                             " ".join(filter(None, [b.get("first_name"), b.get("last_name")])) or "customer", actor_id)
    return None


async def _record_failure(db: AsyncSession, platform: str, order: NormOrder, error: str) -> None:
    async with db.begin_nested():
        mapping = (await db.execute(select(EcommerceOrderMapping).where(
            EcommerceOrderMapping.source_platform == platform,
            EcommerceOrderMapping.external_order_id == order.external_id))).scalar_one_or_none()
        if mapping is None:
            mapping = EcommerceOrderMapping(source_platform=platform, external_order_id=order.external_id)
            db.add(mapping)
        elif mapping.sync_status == SyncStatus.SYNCED:
            return
        mapping.external_order_no, mapping.sync_status, mapping.error_message = order.label[:200], SyncStatus.FAILED, error
        mapping.so_id, mapping.last_sync_at = None, datetime.now(timezone.utc)


async def import_orders(db: AsyncSession, platform: str, prefix: str, orders: list[NormOrder], customer_id: str, warehouse_id: str,
                        actor_id: uuid.UUID, limit: int = 250) -> ImportResult:
    """`orders` holds only importable orders (cancelled/unpaid ones are the connector's skip decision, counted by it)."""
    if not customer_id or not warehouse_id:
        raise ConnectorError(f"Set the {platform.title()} web-store customer and warehouse before importing.")
    customer = await db.get(Customer, _uuid(customer_id, "Customer id"))
    _uuid(warehouse_id, "Warehouse id")
    if customer is None:
        raise ConnectorError(f"The {platform.title()} web-store customer does not match an ERP customer.")
    result = ImportResult()
    orders = sorted(orders, key=lambda o: (o.created, o.external_id))
    existing = {m.external_order_id: m for m in (await db.execute(select(EcommerceOrderMapping).where(
        EcommerceOrderMapping.source_platform == platform,
        EcommerceOrderMapping.external_order_id.in_([o.external_id for o in orders])))).scalars()}
    new_budget = retry_budget = max(1, min(limit, 1000))
    for order in orders:
        mapping = existing.get(order.external_id)
        if mapping is not None and mapping.sync_status == SyncStatus.SYNCED:
            result.skipped += 1
            continue
        if mapping is None:
            if new_budget == 0:
                continue
            new_budget -= 1
        else:
            if retry_budget == 0:
                continue
            retry_budget -= 1
        target = mapping or EcommerceOrderMapping(source_platform=platform, external_order_id=order.external_id)
        try:
            async with db.begin_nested():
                outcome = await _import_one(db, platform, prefix, order, target, customer, warehouse_id, actor_id)
        except IntegrityError:
            outcome = f"Already imported, or order number {prefix}-{order.label.lstrip('#')} is in use"
            await _record_failure(db, platform, order, outcome)
        except Exception as exc:   # noqa: BLE001 - one malformed order must not discard the batch
            outcome = f"Could not import: {exc.__class__.__name__}: {exc}"[:500]
            await _record_failure(db, platform, order, outcome)
        if outcome is None:
            result.imported += 1
        else:
            result.failed += 1
            result.errors.append(f"{order.label}: {outcome}")
    return result


async def available_by_product(db: AsyncSession, warehouse_id: uuid.UUID) -> dict:
    sellable = case((Stock.quantity_available > 0, Stock.quantity_available), else_=0)
    return dict((await db.execute(
        select(Stock.product_id, func.coalesce(func.sum(sellable), 0))
        .outerjoin(Lot, Lot.id == Stock.lot_id)
        .where(Stock.warehouse_id == warehouse_id, Stock.stock_type == StockType.PRODUCT, Stock.is_blocked.is_(False),
               or_(Lot.id.is_(None), Lot.is_quarantine.is_(False)),
               or_(Lot.expiry_date.is_(None), Lot.expiry_date >= date.today()))
        .group_by(Stock.product_id))).all())


async def push_stock(db: AsyncSession, platform: str, items: list[dict], warehouse_id: str,
                     push: Callable[[dict, int], Awaitable[None]], error_type: type = Exception) -> InventoryResult:
    """items: platform stock keepers {id, sku, ...}; `push(item, qty)` sets the platform quantity. Maps are recorded per item."""
    result = InventoryResult()
    items = [i for i in items if (i.get("sku") or "").strip()]
    by_sku = {p.sku: p for p in (await db.execute(select(Product).where(
        Product.sku.in_([i["sku"].strip() for i in items])))).scalars()} if items else {}
    available = await available_by_product(db, _uuid(warehouse_id, "Warehouse id"))
    existing = {m.external_product_id: m for m in (await db.execute(select(EcommerceProductMapping).where(
        EcommerceProductMapping.source_platform == platform))).scalars()}
    for item in items:
        sku = item["sku"].strip()
        product = by_sku.get(sku)
        if product is None:
            result.unmatched += 1
            continue
        qty = int(Decimal(str(available.get(product.id, 0))))
        mapping = existing.get(str(item["id"])) or EcommerceProductMapping(source_platform=platform, external_product_id=str(item["id"]))
        mapping.external_sku, mapping.product_id, mapping.last_sync_at = sku, product.id, datetime.now(timezone.utc)
        try:
            await push(item, qty)
            mapping.sync_status = SyncStatus.SYNCED
            result.synced += 1
        except error_type as exc:
            mapping.sync_status = SyncStatus.FAILED
            result.failed += 1
            result.errors.append(f"{sku}: {exc}"[:300])
        db.add(mapping)
    await db.flush()
    return result
