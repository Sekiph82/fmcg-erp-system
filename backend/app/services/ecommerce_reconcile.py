"""M60 INT-080: reconcile web-shop orders after import (cancelled / edited / refunded on the platform), for every store connector.

A platform order that changes after it became an ERP sales order is never ignored:
  * cancelled (or fully refunded) and the ERP order is still open (DRAFT / CONFIRMED / ALLOCATED) with no invoice and no shipment
    -> the ERP order is cancelled through the existing domain service (sales_service.cancel_so: reservations released);
  * cancelled / refunded / edited but already invoiced, shipped or past allocation -> nothing is rewritten; an EXCEPTION is raised:
    a pinned chatter activity on the sales order, the mapping carries the reason, and the people who approve sales orders are
    notified (the credit-note / return path is theirs). One exception per distinct platform state (signature), so periodic
    reconcile passes never repeat it.
Callers commit, then send `Outcome.notify` (notifications commit on their own).
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.integrations import EcommerceOrderMapping
from app.models.sales import Invoice, InvoiceStatus, SalesOrder, Shipment, SOLine, SOStatus

log = logging.getLogger(__name__)
OPEN_STATES = (SOStatus.DRAFT, SOStatus.CONFIRMED, SOStatus.ALLOCATED)
MARK = "RECONCILE"


@dataclass
class PlatformOrder:
    """What a connector tells the reconciler about one order's current platform state."""
    external_id: str
    cancelled: bool = False
    fully_refunded: bool = False
    partially_refunded: bool = False
    lines: dict[str, Decimal] = field(default_factory=dict)   # SKU -> quantity still standing on the platform order
    label: str = ""                                           # human order number
    status_text: str = ""

    def signature(self) -> str:
        raw = json.dumps([self.cancelled, self.fully_refunded, self.partially_refunded,
                          sorted((k, str(v)) for k, v in self.lines.items())])
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class Outcome:
    action: str = "NOOP"      # NOOP | CANCELLED | EXCEPTION | UNKNOWN_ORDER | NOT_IMPORTED | ALREADY_HANDLED
    detail: str = ""
    notify: list[tuple[str, str, str]] = field(default_factory=list)   # (title, message, sales order id)


async def _blockers(db: AsyncSession, so: SalesOrder) -> list[str]:
    out = []
    if so.status not in OPEN_STATES:
        out.append(f"order is {so.status.value}")
    inv = (await db.execute(select(Invoice.invoice_no).where(
        Invoice.so_id == so.id, Invoice.status != InvoiceStatus.CANCELLED))).scalars().all()
    if inv:
        out.append("invoiced (" + ", ".join(inv[:3]) + ")")
    if (await db.execute(select(Shipment.id).where(Shipment.so_id == so.id).limit(1))).first():
        out.append("has a shipment")
    return out


async def _so_quantities(db: AsyncSession, so: SalesOrder) -> dict[str, Decimal]:
    rows = (await db.execute(select(SOLine).options(selectinload(SOLine.product)).where(SOLine.so_id == so.id))).scalars().all()
    out: dict[str, Decimal] = {}
    for l in rows:
        sku = l.product.sku if l.product else str(l.product_id)
        out[sku] = out.get(sku, Decimal("0")) + Decimal(l.ordered_quantity)
    return out


def _diff(erp: dict[str, Decimal], platform: dict[str, Decimal]) -> list[str]:
    out = []
    for sku in sorted(set(erp) | set(platform)):
        a, b = erp.get(sku, Decimal("0")), Decimal(platform.get(sku, 0))
        if a != b:
            out.append(f"{sku}: ERP {a.normalize():f}, platform {b.normalize():f}")
    return out


async def _raise_exception(db: AsyncSession, mapping: EcommerceOrderMapping, so: SalesOrder, platform: str,
                           order: PlatformOrder, headline: str, detail: str, sig: str, outcome: Outcome) -> None:
    from app.models.chatter import Activity, ActivityType, ReferenceType, Visibility
    text = f"{headline}: {detail}"
    mapping.error_message = f"{MARK}[{sig}] {text}"[:2000]
    mapping.last_sync_at = datetime.now(timezone.utc)
    db.add(Activity(reference_type=ReferenceType.SALES_ORDER.value, reference_id=str(so.id),
                    activity_type=ActivityType.SYSTEM_EVENT.value, title=f"{platform.title()} order {order.label or order.external_id}: needs review"[:300],
                    message=text + " Nothing was changed in the ERP; decide on a credit note, return or amendment.",
                    created_by="system", visibility=Visibility.GLOBAL.value, is_pinned=True))
    outcome.action, outcome.detail = "EXCEPTION", text
    outcome.notify.append((f"{platform.title()} order {so.order_no} needs review", text, str(so.id)))


async def reconcile_order(db: AsyncSession, platform: str, order: PlatformOrder, actor_id: Optional[uuid.UUID] = None) -> Outcome:
    """Bring one imported order in line with its current platform state. Idempotent; never raises for business reasons."""
    from app.services import sales_service

    outcome = Outcome()
    mapping = (await db.execute(select(EcommerceOrderMapping).where(
        EcommerceOrderMapping.source_platform == platform,
        EcommerceOrderMapping.external_order_id == order.external_id).with_for_update())).scalar_one_or_none()
    if mapping is None:
        outcome.action = "UNKNOWN_ORDER"   # never imported: the importer already skips cancelled platform orders
        return outcome
    if mapping.so_id is None:
        outcome.action = "NOT_IMPORTED"
        return outcome
    so = (await db.execute(select(SalesOrder).where(SalesOrder.id == mapping.so_id).with_for_update())).scalar_one_or_none()
    if so is None:
        outcome.action = "NOT_IMPORTED"
        return outcome
    sig = order.signature()
    if so.status == SOStatus.CANCELLED:
        outcome.action = "ALREADY_HANDLED"
        return outcome
    if (mapping.error_message or "").startswith(f"{MARK}[{sig}]"):
        outcome.action = "ALREADY_HANDLED"
        return outcome

    ended = order.cancelled or order.fully_refunded
    blockers = await _blockers(db, so)
    if ended:
        what = "cancelled" if order.cancelled else "fully refunded"
        if not blockers:
            await sales_service.cancel_so(db, so)
            so.notes = ((so.notes or "") + f"\n{what.title()} on {platform.title()} ({order.label or order.external_id}); cancelled by reconcile.").strip()
            mapping.error_message = None
            mapping.last_sync_at = datetime.now(timezone.utc)
            outcome.action, outcome.detail = "CANCELLED", f"{platform.title()} order {what}; ERP order {so.order_no} cancelled"
            return outcome
        await _raise_exception(db, mapping, so, platform, order, f"Order {what} on {platform.title()} but ERP order {so.order_no} is {'; '.join(blockers)}",
                               "a credit note or return is needed", sig, outcome)
        return outcome

    changes = _diff(await _so_quantities(db, so), order.lines)
    if changes:
        await _raise_exception(db, mapping, so, platform, order, f"Order edited or partly refunded on {platform.title()} after import",
                               "; ".join(changes)[:600] + ("; ERP order is " + "; ".join(blockers) if blockers else ""), sig, outcome)
    elif order.partially_refunded and any(b.startswith("invoiced") for b in blockers):
        await _raise_exception(db, mapping, so, platform, order, f"Part of the payment was refunded on {platform.title()}",
                               "ERP order is " + "; ".join(blockers) + "; a credit note may be needed", sig, outcome)
    return outcome


async def send_notifications(db: AsyncSession, outcomes: list[Outcome]) -> None:
    """After the commit: tell the people who approve sales orders. A lost notice never undoes the reconcile (the activity is the record)."""
    from app.services.notifications_service import notify_permission_holders
    for o in outcomes:
        for title, message, so_id in o.notify:
            try:
                await notify_permission_holders(db, "sales.approve", title, message, reference_type="sales_order", reference_id=so_id, module="sales")
            except Exception:   # noqa: BLE001
                log.exception("reconcile notification failed for %s", so_id)
                await db.rollback()


@dataclass
class ReconcileResult:
    checked: int = 0
    cancelled: int = 0
    exceptions: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


async def reconcile_many(db: AsyncSession, platform: str, orders: list[tuple[object, PlatformOrder]]) -> ReconcileResult:
    """Reconcile fetched orders [(label, PlatformOrder)]; commits per order (one bad order never stops the pass), then notifies."""
    result = ReconcileResult()
    done: list[Outcome] = []
    for label, order in orders:
        try:
            outcome = await reconcile_order(db, platform, order)
            await db.commit()
        except Exception as exc:   # noqa: BLE001
            await db.rollback()
            result.failed += 1
            result.errors.append(f"{label}: {exc.__class__.__name__}: {exc}"[:300])
            continue
        result.checked += 1
        result.cancelled += outcome.action == "CANCELLED"
        result.exceptions += outcome.action == "EXCEPTION"
        done.append(outcome)
    await send_notifications(db, done)
    return result
