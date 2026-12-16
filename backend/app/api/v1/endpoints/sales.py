from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from app.core.callback_security import verify_mpesa_callback
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_

from app.core.deps import get_current_user, get_db, require_permission
from app.services import discount_approval_service as disc
from pydantic import BaseModel as _PydBaseModel, Field as _PydField
from app.core.access_control import (
    can_modify_scope,
    can_view_scope,
    forbidden_detail,
    has_any_permission,
    require_any_permission,
)
from app.models.sales import (
    Customer, SalesOrder, SOLine, Shipment, ShipmentLine,
    Invoice, InvoiceLine, Payment,
    SOStatus, ShipmentStatus, InvoiceStatus,
)
from app.schemas.sales import (
    CustomerCreate, CustomerUpdate, CustomerRead,
    SOCreate, SOUpdate, SORead, SODetailRead, SOLineRead,
    ShipmentCreate, ShipmentRead, ShipmentDetailRead, ShipmentLineRead,
    InvoiceRead, InvoiceDetailRead, PaymentCreate, PaymentRead,
    AllocateSORequest, DispatchShipmentRequest, InvoiceFromShipmentRequest,
    OutstandingInvoiceRow, SalesSummary,
    MpesaPaymentRequest, MpesaCallbackPayload, MpesaTransactionRead,
    CustomerStatement, CreditCheckResult, OrderMarginSummary,
)
from app.crud import sales as crud
from app.services import sales_service as svc
from app.services import mpesa_service as mpesa_svc
from app.services.commercial_access_service import (
    build_commercial_access_hint,
    ensure_commercial_action_allowed,
    inherit_commercial_scope,
)

router = APIRouter()

SALES_VIEW_PERMISSIONS = (
    "sales.view",
    "sales.view_all",
    "sales.view_own_scope",
    "crm.view_all",
    "crm.view_own_region",
)


def _sales_forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=403, detail=forbidden_detail(detail))


def _has_broad_sales_view(user) -> bool:
    return has_any_permission(user, ("sales.view", "sales.view_all", "crm.view_all"))


def _customer_region(customer: Customer | None) -> str | None:
    region = getattr(customer, "sales_region_id", None) or getattr(customer, "region", None)
    return str(region) if region else None


def _can_view_customer(user, customer: Customer | None) -> bool:
    if _has_broad_sales_view(user):
        return True
    region = _customer_region(customer)
    if region and (
        can_view_scope(user, "sales", "sales_region", region)
        or can_view_scope(user, "crm", "sales_region", region)
    ):
        return True
    return False


def _require_customer_view(user, customer: Customer | None) -> None:
    if not _can_view_customer(user, customer):
        raise _sales_forbidden("You can view sales records only inside your assigned customer or region scope.")


def _require_customer_action(user, customer: Customer | None, action: str = "edit") -> None:
    if has_any_permission(user, (f"sales.{action}_all", f"crm.{action}_all")):
        return
    region = _customer_region(customer)
    if region and (
        can_modify_scope(user, "sales", action, "sales_region", region)
        or can_modify_scope(user, "crm", action, "sales_region", region)
    ):
        return
    raise _sales_forbidden("You can view this customer but cannot modify it in this region scope.")


def _can_view_so(user, so: SalesOrder) -> bool:
    if _can_view_customer(user, getattr(so, "customer", None)):
        return True
    warehouse_id = getattr(so, "warehouse_id", None)
    return bool(warehouse_id and can_view_scope(user, "sales", "warehouse", warehouse_id))


def _require_so_view(user, so: SalesOrder) -> None:
    if not _can_view_so(user, so):
        raise _sales_forbidden("You can view sales orders only inside your assigned operational scope.")


def _require_so_action(user, so: SalesOrder, action: str = "edit") -> None:
    customer = getattr(so, "customer", None)
    region = _customer_region(customer)
    if region and can_modify_scope(user, "sales", action, "sales_region", region):
        return
    warehouse_id = getattr(so, "warehouse_id", None)
    if warehouse_id and can_modify_scope(user, "sales", action, "warehouse", warehouse_id):
        return
    if not region and not warehouse_id:
        # no region and no warehouse yet: nothing to scope by, so the record-level right decides (before, nobody could)
        from app.core.access_control import can_modify_record

        if can_modify_record(user, "sales", action, so):
            return
    raise _sales_forbidden("You can view this sales order but cannot modify it in this scope.")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_customer_read(customer: Customer, user=None, pol=None) -> CustomerRead:
    row = CustomerRead.model_validate(customer)
    if user is not None:
        row.access = build_commercial_access_hint(user, customer, "sales")
        if pol is not None:   # M45.S01.T017 sensitive fields
            from app.services import sensitive_service as sens
            sens.apply(row, "customer", pol, user)
    return row


def _build_so_read(so: SalesOrder, user=None) -> SORead:
    d = SORead.model_validate(so)
    if so.customer:
        d.customer_name = so.customer.name
    if so.warehouse:
        d.warehouse_name = so.warehouse.name
    if so.lines:
        d.line_count = len(so.lines)
        total = sum(
            (l.ordered_quantity * l.unit_price * (1 - l.discount_pct) * (1 + l.tax_rate))
            for l in so.lines
        )
        d.total_value = total.quantize(Decimal("0.01"))
    today = date.today()
    delta = (so.requested_delivery_date - today).days
    d.days_until_delivery = delta
    if user is not None:
        d.access = build_commercial_access_hint(user, so, "sales")
        d.access.can_discount_approve = disc.can_decide(user, so)
    return d


def _build_so_detail(so: SalesOrder, user=None) -> SODetailRead:
    d = SODetailRead.model_validate(so)
    if so.customer:
        d.customer_name = so.customer.name
    if so.warehouse:
        d.warehouse_name = so.warehouse.name
    if so.lines:
        d.line_count = len(so.lines)
        total = sum(
            (l.ordered_quantity * l.unit_price * (1 - l.discount_pct) * (1 + l.tax_rate))
            for l in so.lines
        )
        d.total_value = total.quantize(Decimal("0.01"))
        lines_out = []
        for l in so.lines:
            lr = SOLineRead.model_validate(l)
            if l.product:
                lr.product_name = l.product.name
                lr.product_sku = l.product.sku
            lines_out.append(lr)
        d.lines = lines_out
    today = date.today()
    delta = (so.requested_delivery_date - today).days
    d.days_until_delivery = delta
    if user is not None:
        d.access = build_commercial_access_hint(user, so, "sales")
        d.access.can_discount_approve = disc.can_decide(user, so)
    return d


def _build_shipment_read(s: Shipment) -> ShipmentRead:
    d = ShipmentRead.model_validate(s)
    if s.so:
        d.so_no = s.so.order_no
        if s.so.customer:
            d.customer_name = s.so.customer.name
    if s.warehouse:
        d.warehouse_name = s.warehouse.name
    if s.lines:
        d.line_count = len(s.lines)
        d.picked_count = sum(1 for l in s.lines if l.is_picked)
    return d


def _build_shipment_detail(s: Shipment) -> ShipmentDetailRead:
    d = ShipmentDetailRead.model_validate(s)
    if s.so:
        d.so_no = s.so.order_no
        if s.so.customer:
            d.customer_name = s.so.customer.name
    if s.warehouse:
        d.warehouse_name = s.warehouse.name
    if s.lines:
        d.line_count = len(s.lines)
        d.picked_count = sum(1 for l in s.lines if l.is_picked)
        lines_out = []
        for l in s.lines:
            lr = ShipmentLineRead.model_validate(l)
            if l.product:
                lr.product_name = l.product.name
                lr.product_sku = l.product.sku
            if l.lot:
                lr.lot_number = l.lot.lot_number
            lines_out.append(lr)
        d.lines = lines_out
    return d


def _build_invoice_read(inv: Invoice) -> InvoiceRead:
    d = InvoiceRead.model_validate(inv)
    if inv.customer:
        d.customer_name = inv.customer.name
    if inv.so:
        d.so_no = inv.so.order_no
    return d


def _build_invoice_detail(inv: Invoice) -> InvoiceDetailRead:
    d = InvoiceDetailRead.model_validate(inv)
    if inv.customer:
        d.customer_name = inv.customer.name
    if inv.so:
        d.so_no = inv.so.order_no
    if inv.lines:
        lines_out = []
        for l in inv.lines:
            from app.schemas.sales import InvoiceLineRead
            lr = InvoiceLineRead.model_validate(l)
            if l.product:
                lr.product_name = l.product.name
                lr.product_sku = l.product.sku
            lines_out.append(lr)
        d.lines = lines_out
    return d


# ── Customers ─────────────────────────────────────────────────────────────────

@router.get("/customers/", response_model=List[CustomerRead])
async def list_customers(
    active_only: bool = False,
    limit: int = Query(200, ge=1, le=1000),    # M52: the endpoint used to ignore paging (always 200 rows, 180 KB)
    skip: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_any_permission(SALES_VIEW_PERMISSIONS)),
):
    customers = await crud.list_customers(db, active_only=active_only, limit=limit, offset=skip)
    if not _has_broad_sales_view(current_user):
        customers = [customer for customer in customers if _can_view_customer(current_user, customer)]
    from app.services import sensitive_service as sens
    pol = await sens.policy(db)
    return [_build_customer_read(customer, current_user, pol) for customer in customers]


@router.post("/customers/", response_model=CustomerRead, status_code=201)
async def create_customer(
    body: CustomerCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    target = Customer(**body.model_dump())
    ensure_commercial_action_allowed(current_user, target, "create", "sales")
    c = await crud.create_customer(db, body.model_dump())
    await db.commit()
    await db.refresh(c)
    from app.services import sensitive_service as sens
    return _build_customer_read(c, current_user, await sens.policy(db))


@router.get("/customers/{customer_id}", response_model=CustomerRead)
async def get_customer(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_any_permission(SALES_VIEW_PERMISSIONS)),
):
    c = await crud.get_customer(db, customer_id)
    if not c:
        raise HTTPException(404, "Customer not found")
    _require_customer_view(current_user, c)
    from app.services import sensitive_service as sens
    return _build_customer_read(c, current_user, await sens.policy(db))


@router.patch("/customers/{customer_id}", response_model=CustomerRead)
async def update_customer(
    customer_id: uuid.UUID,
    body: CustomerUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    c = await crud.get_customer(db, customer_id)
    if not c:
        raise HTTPException(404, "Customer not found")
    ensure_commercial_action_allowed(current_user, c, "edit", "sales")
    updates = body.model_dump(exclude_unset=True)
    # M45.S01.T017: a masked value sent back by a form never overwrites the real one
    updates = {k: v for k, v in updates.items() if not (isinstance(v, str) and v.startswith("•••"))}
    if "region" in updates and updates["region"] != c.region:
        _require_customer_action(current_user, Customer(region=updates["region"]), "edit")
    for k, v in updates.items():
        setattr(c, k, v)
    await db.commit()
    await db.refresh(c)
    from app.services import sensitive_service as sens
    return _build_customer_read(c, current_user, await sens.policy(db))


# ── Sales Orders ──────────────────────────────────────────────────────────────

@router.get("/orders/", response_model=List[SORead])
async def list_orders(
    status: Optional[SOStatus] = None,
    customer_id: Optional[uuid.UUID] = None,
    # Marketing filters — campaign/promotion attribution visibility
    campaign_id: Optional[uuid.UUID] = Query(None, description="Filter by linked campaign"),
    promotion_id: Optional[uuid.UUID] = Query(None, description="Filter by linked promotion"),
    crm_segment_id: Optional[uuid.UUID] = Query(None, description="Filter by CRM segment"),
    source: Optional[str] = Query(None, description="Filter by order source (MANUAL/FIELD_SALES/ECOMMERCE/...)"),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_any_permission(SALES_VIEW_PERMISSIONS)),
):
    sos = await crud.list_sos(db, status=status, customer_id=customer_id)
    if not _has_broad_sales_view(current_user):
        sos = [so for so in sos if _can_view_so(current_user, so)]
    # Apply marketing filters in-memory (avoids altering crud layer)
    if campaign_id:
        sos = [s for s in sos if str(getattr(s, "campaign_id", None)) == str(campaign_id)]
    if promotion_id:
        sos = [s for s in sos if str(getattr(s, "promotion_id", None)) == str(promotion_id)]
    if crm_segment_id:
        sos = [s for s in sos if str(getattr(s, "crm_segment_id", None)) == str(crm_segment_id)]
    if source:
        sos = [s for s in sos if str(getattr(s, "source", "")).upper() == source.upper()]
    return [_build_so_read(so, current_user) for so in sos]


@router.post("/orders/", response_model=SODetailRead, status_code=201)
async def create_order(
    body: SOCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    customer = await crud.get_customer(db, body.customer_id)
    if not customer:
        raise HTTPException(404, "Customer not found")
    _require_customer_action(current_user, customer, "create")
    data = body.model_dump()
    for field_name in ("company_id", "branch_id", "sales_region_id", "sales_team_id", "customer_group_id"):
        if data.get(field_name) is None:
            data[field_name] = getattr(customer, field_name, None)
    data["lines"] = [l.model_dump() for l in body.lines]
    target = SalesOrder(**{k: v for k, v in data.items() if k != "lines"})
    inherit_commercial_scope(target, customer)
    ensure_commercial_action_allowed(current_user, target, "create", "sales")
    so = await crud.create_so(db, data, created_by_id=current_user.id)
    await db.commit()
    so = await crud.get_so(db, so.id)
    return _build_so_detail(so, current_user)


@router.get("/orders/{so_id}", response_model=SODetailRead)
async def get_order(
    so_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_any_permission(SALES_VIEW_PERMISSIONS)),
):
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_view(current_user, so)
    return _build_so_detail(so, current_user)


@router.patch("/orders/{so_id}", response_model=SODetailRead)
async def update_order(
    so_id: uuid.UUID,
    body: SOUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    ensure_commercial_action_allowed(current_user, so, "edit", "sales")
    if so.status not in (SOStatus.DRAFT,):
        raise HTTPException(422, "Only DRAFT orders can be updated")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(so, k, v)
    await db.commit()
    so = await crud.get_so(db, so_id)
    return _build_so_detail(so, current_user)


@router.post("/orders/{so_id}/confirm", response_model=SODetailRead)
async def confirm_order(
    so_id: uuid.UUID,
    kebs_override_reason: Optional[str] = Query(None, max_length=500),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    await _lock_so(db, so_id)
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_action(current_user, so, "edit")
    from app.services.kebs_compliance import enforce_or_override   # M60 INT-097: warn on a missing/expired KEBS permit
    await enforce_or_override(db, current_user, [l.product_id for l in so.lines], kebs_override_reason, "sales_order", str(so.id))
    so = await svc.confirm_so(db, so, current_user.id)
    await db.commit()
    so = await crud.get_so(db, so_id)
    return _build_so_detail(so)


class DiscountDecisionIn(_PydBaseModel):
    reason: Optional[str] = _PydField(default=None, max_length=1000)


async def _lock_so(db, so_id: uuid.UUID) -> None:
    """Row lock so a confirm and a discount decision cannot interleave (M41 review)."""
    await db.execute(select(SalesOrder.id).where(SalesOrder.id == so_id).with_for_update())


async def _decide_so_discount(so_id: uuid.UUID, approve: bool, body: DiscountDecisionIn, db, user) -> SODetailRead:
    await _lock_so(db, so_id)
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    if so.status != SOStatus.DRAFT:
        raise HTTPException(409, "Only a draft order's discount can be decided.")
    await disc.decide(db, so, user, approve, body.reason, f"/dashboard/sales/orders/{so.id}")
    await db.commit()
    return _build_so_detail(await crud.get_so(db, so_id), user)


@router.post("/orders/{so_id}/discount/approve", response_model=SODetailRead)
async def approve_order_discount(so_id: uuid.UUID, body: DiscountDecisionIn = DiscountDecisionIn(),
                                 db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """M41.S01.T001: approve a discount above the limit (sales approve right on this order; not your own order)."""
    so = await crud.get_so(db, so_id)
    if so:
        ensure_commercial_action_allowed(current_user, so, "view", "sales")
    return await _decide_so_discount(so_id, True, body, db, current_user)


@router.post("/orders/{so_id}/discount/reject", response_model=SODetailRead)
async def reject_order_discount(so_id: uuid.UUID, body: DiscountDecisionIn = DiscountDecisionIn(),
                                db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """Reject with a reason; the creator is told."""
    so = await crud.get_so(db, so_id)
    if so:
        ensure_commercial_action_allowed(current_user, so, "view", "sales")
    return await _decide_so_discount(so_id, False, body, db, current_user)


@router.post("/orders/{so_id}/allocate", response_model=SODetailRead)
async def allocate_order(
    so_id: uuid.UUID,
    body: AllocateSORequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_action(current_user, so, "edit")
    so = await svc.allocate_so(db, so, body.warehouse_id, current_user.id, allow_partial=body.allow_partial)
    await db.commit()
    so = await crud.get_so(db, so_id)
    return _build_so_detail(so)


@router.post("/orders/{so_id}/cancel", response_model=SODetailRead)
async def cancel_order(
    so_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_action(current_user, so, "edit")
    so = await svc.cancel_so(db, so)
    await db.commit()
    so = await crud.get_so(db, so_id)
    return _build_so_detail(so)


# ── Shipments ─────────────────────────────────────────────────────────────────

@router.get("/shipments/", response_model=List[ShipmentRead])
async def list_shipments(
    status: Optional[ShipmentStatus] = None,
    so_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    ships = await crud.list_shipments(db, status=status, so_id=so_id)
    return [_build_shipment_read(s) for s in ships]


@router.post("/shipments/", response_model=ShipmentDetailRead, status_code=201)
async def create_shipment(
    body: ShipmentCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # Validate SO is in a shippable state
    so = await crud.get_so(db, body.so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    if so.status not in (SOStatus.CONFIRMED, SOStatus.ALLOCATED, SOStatus.PICKING):
        raise HTTPException(422, f"SO must be CONFIRMED/ALLOCATED/PICKING, is {so.status.value}")
    data = body.model_dump()
    data["lines"] = [l.model_dump() for l in body.lines]
    await svc.check_shipment_lines(db, so, data["lines"])
    s = await crud.create_shipment(db, data, created_by_id=current_user.id)
    await db.commit()
    s = await crud.get_shipment(db, s.id)
    return _build_shipment_detail(s)


@router.get("/shipments/{shipment_id}", response_model=ShipmentDetailRead)
async def get_shipment(
    shipment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    s = await crud.get_shipment(db, shipment_id)
    if not s:
        raise HTTPException(404, "Shipment not found")
    return _build_shipment_detail(s)


@router.post("/shipments/{shipment_id}/start-picking", response_model=ShipmentDetailRead)
async def start_picking(
    shipment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    s = await crud.get_shipment(db, shipment_id)
    if not s:
        raise HTTPException(404, "Shipment not found")
    s = await svc.start_picking(db, s)
    await db.commit()
    s = await crud.get_shipment(db, shipment_id)
    return _build_shipment_detail(s)


@router.post("/shipments/{shipment_id}/lines/{line_id}/pick", response_model=ShipmentLineRead)
async def pick_line(
    shipment_id: uuid.UUID,
    line_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    line = await crud.get_shipment_line(db, line_id)
    if not line or line.shipment_id != shipment_id:
        raise HTTPException(404, "Shipment line not found")
    line = await svc.pick_line(db, line, current_user.id)
    await db.commit()
    line = await crud.get_shipment_line(db, line_id)
    lr = ShipmentLineRead.model_validate(line)
    if line.product:
        lr.product_name = line.product.name
        lr.product_sku = line.product.sku
    if line.lot:
        lr.lot_number = line.lot.lot_number
    return lr


@router.post("/shipments/{shipment_id}/dispatch", response_model=ShipmentDetailRead)
async def dispatch_shipment(
    shipment_id: uuid.UUID,
    body: DispatchShipmentRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    s = await crud.get_shipment(db, shipment_id)
    if not s:
        raise HTTPException(404, "Shipment not found")

    # Payment guard: block dispatch for prepaid customers with outstanding payment
    so = await crud.get_so(db, s.so_id)
    if so and so.customer:
        mpesa_svc.assert_payment_cleared_for_dispatch(so, so.customer.is_prepaid)

    s = await svc.dispatch_shipment(db, s, body.dispatched_date, current_user.id)
    await db.commit()
    s = await crud.get_shipment(db, shipment_id)
    return _build_shipment_detail(s)


# ── Invoices ──────────────────────────────────────────────────────────────────

@router.get("/invoices/", response_model=List[InvoiceRead])
async def list_invoices(
    status: Optional[InvoiceStatus] = None,
    customer_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_any_permission(("sales.view", "sales.view_all", "sales.view_own_scope", "finance.view", "finance.view_all"))),
):
    invs = await crud.list_invoices(db, status=status, customer_id=customer_id)
    if not _has_broad_sales_view(current_user) and not has_any_permission(current_user, ("finance.view", "finance.view_all")):
        invs = [inv for inv in invs if _can_view_customer(current_user, await db.get(Customer, inv.customer_id))]
    return [_build_invoice_read(inv) for inv in invs]


@router.post("/shipments/{shipment_id}/invoice", response_model=InvoiceDetailRead, status_code=201)
async def create_invoice_from_shipment(
    shipment_id: uuid.UUID,
    body: InvoiceFromShipmentRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    s = await crud.get_shipment(db, shipment_id)
    if not s:
        raise HTTPException(404, "Shipment not found")
    inv = await svc.invoice_from_shipment(
        db, s,
        invoice_no=body.invoice_no,
        invoice_date=body.invoice_date,
        due_date=body.due_date,
        user_id=current_user.id,
        notes=body.notes,
    )
    await db.commit()
    inv = await crud.get_invoice(db, inv.id)
    return _build_invoice_detail(inv)


@router.get("/invoices/{invoice_id}", response_model=InvoiceDetailRead)
async def get_invoice(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_any_permission(("sales.view", "sales.view_all", "sales.view_own_scope", "finance.view", "finance.view_all"))),
):
    inv = await crud.get_invoice(db, invoice_id)
    if not inv or (not _has_broad_sales_view(current_user) and not has_any_permission(current_user, ("finance.view", "finance.view_all"))
                   and not _can_view_customer(current_user, await db.get(Customer, inv.customer_id))):
        raise HTTPException(404, "Invoice not found")
    return _build_invoice_detail(inv)


@router.post("/invoices/{invoice_id}/payments", response_model=PaymentRead, status_code=201)
async def record_payment(
    invoice_id: uuid.UUID,
    body: PaymentCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    inv = await crud.get_invoice(db, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found")
    payment = await svc.record_payment(
        db, inv,
        amount=body.amount,
        payment_date=body.payment_date,
        reference=body.reference,
        notes=body.notes,
        user_id=current_user.id,
        method=body.method,
    )
    await db.commit()
    await db.refresh(payment)
    return payment


# ── M-Pesa ────────────────────────────────────────────────────────────────────

@router.post("/orders/{so_id}/mpesa/initiate", response_model=MpesaTransactionRead, status_code=201)
async def initiate_mpesa_payment(
    so_id: uuid.UUID,
    body: MpesaPaymentRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    tx = await mpesa_svc.initiate_payment(db, so, body.phone_number, body.amount, current_user.id)
    await db.commit()
    await db.refresh(tx)
    return tx


@router.post("/mpesa/callback", response_model=dict, dependencies=[Depends(verify_mpesa_callback)])
async def mpesa_callback(
    body: MpesaCallbackPayload,
    db: AsyncSession = Depends(get_db),
):
    """
    Receives payment confirmation from Safaricom Daraja.
    This endpoint must be publicly reachable (no auth header required by Safaricom).
    """
    tx = await mpesa_svc.handle_callback(
        db,
        checkout_request_id=body.checkout_request_id,
        result_code=body.result_code,
        result_description=body.result_description,
        mpesa_receipt_number=body.mpesa_receipt_number,
        amount=body.amount,
    )

    # If payment succeeded, recalculate full/partial status using SO total
    if tx.status.value == "completed":
        so = await crud.get_so(db, tx.so_id)
        if so and so.lines:
            so_total = sum(
                l.ordered_quantity * l.unit_price * (1 - l.discount_pct) * (1 + l.tax_rate)
                for l in so.lines
            )
            from decimal import Decimal as D
            await mpesa_svc.recalculate_payment_status(db, so, D(str(so_total)))

    await db.commit()
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


class MpesaReversalIn(_PydBaseModel):
    amount: Optional[Decimal] = _PydField(None, gt=0)
    reason: str = _PydField(..., min_length=3, max_length=255)


@router.post("/mpesa/transactions/{tx_id}/reversal", status_code=201, dependencies=[Depends(require_permission("finance", "approve"))])
async def reverse_mpesa_payment(tx_id: uuid.UUID, body: MpesaReversalIn, db: AsyncSession = Depends(get_db), current_user=Depends(get_current_user)):
    """M52 R-E22: refund a completed M-Pesa payment through the Daraja Reversal API; the result arrives on the reversal-result callback."""
    from app.services import mpesa_reversal_service
    rev = await mpesa_reversal_service.request_reversal(db, tx_id, body.amount, body.reason, current_user.id)
    await db.commit()
    return {"id": str(rev.id), "status": rev.status, "amount": str(rev.amount), "message": rev.result_desc}


@router.get("/orders/{so_id}/mpesa/transactions", response_model=List[MpesaTransactionRead])
async def list_mpesa_transactions(
    so_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    txns = await crud.get_mpesa_transactions(db, so_id)
    return txns


# ── Reports & Dashboard ───────────────────────────────────────────────────────

@router.post("/invoices/sync-overdue", response_model=dict)
async def sync_overdue(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    count = await svc.sync_overdue_invoices(db)
    await db.commit()
    return {"updated": count}


@router.get("/reports/outstanding", response_model=List[OutstandingInvoiceRow])
async def outstanding_invoices(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    invs = await crud.list_invoices(
        db,
        status=None,
        customer_id=None,
    )
    rows = []
    from datetime import date as date_cls
    today = date_cls.today()
    for inv in invs:
        if inv.status in (InvoiceStatus.PAID, InvoiceStatus.CANCELLED):
            continue
        outstanding = max(inv.total_amount - inv.paid_amount, Decimal("0"))
        delta = (today - inv.due_date).days
        days_overdue = delta if delta > 0 else None
        rows.append(OutstandingInvoiceRow(
            invoice_id=inv.id,
            invoice_no=inv.invoice_no,
            customer_name=inv.customer.name if inv.customer else "",
            invoice_date=inv.invoice_date,
            due_date=inv.due_date,
            total_amount=inv.total_amount,
            paid_amount=inv.paid_amount,
            outstanding_balance=outstanding,
            days_overdue=days_overdue,
            status=inv.status,
        ))
    rows.sort(key=lambda r: (r.days_overdue is None, -(r.days_overdue or 0)))
    return rows


@router.get("/reports/summary", response_model=SalesSummary)
async def sales_summary(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # M52: set-based (was: load 100 orders with lines/products and 100 invoices with payments and add them up in Python, so the
    # totals only covered the newest 100 rows). Now counts/sums are over every row; user-independent, so cached per company for a few seconds.
    from app.core.response_cache import cached
    return await cached("sales.reports.summary", lambda: _sales_summary(db))


async def _sales_summary(db: AsyncSession) -> SalesSummary:
    total_orders, confirmed_orders = (await db.execute(select(
        func.count(SalesOrder.id),
        func.count(SalesOrder.id).filter(SalesOrder.status.notin_([SOStatus.DRAFT, SOStatus.CANCELLED])),
    ))).one()
    total_order_value = (await db.execute(
        select(func.coalesce(func.sum(SOLine.ordered_quantity * SOLine.unit_price * (1 - SOLine.discount_pct) * (1 + SOLine.tax_rate)), 0))
        .join(SalesOrder, SalesOrder.id == SOLine.so_id).where(SalesOrder.status != SOStatus.CANCELLED)
    )).scalar_one() or Decimal("0")
    total_invoiced, total_collected, overdue_count = (await db.execute(
        select(func.coalesce(func.sum(Invoice.total_amount), 0), func.coalesce(func.sum(Invoice.paid_amount), 0),
               func.count(Invoice.id).filter(Invoice.status == InvoiceStatus.OVERDUE))
        .where(Invoice.status != InvoiceStatus.CANCELLED)
    )).one()
    outstanding = max(total_invoiced - total_collected, Decimal("0"))

    return SalesSummary(
        total_orders=total_orders,
        confirmed_orders=confirmed_orders,
        total_order_value=Decimal(str(total_order_value)).quantize(Decimal("0.01")),
        total_invoiced=Decimal(str(total_invoiced)).quantize(Decimal("0.01")),
        total_collected=Decimal(str(total_collected)).quantize(Decimal("0.01")),
        outstanding_balance=Decimal(str(outstanding)).quantize(Decimal("0.01")),
        overdue_invoices=overdue_count,
    )


# ── Marketing-aware sales analytics ───────────────────────────────────────────

from typing import Dict, Any
from sqlalchemy import func as sqlfunc


@router.get("/analytics/by-source", response_model=list)
async def sales_by_source(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Order count and value by OrderSource — surfaces ecommerce vs field-sales vs manual.
    Attribution-ready: shows which channel drives most revenue.
    """
    rows = await db.execute(
        select(
            SalesOrder.source,
            sqlfunc.count(SalesOrder.id).label("order_count"),
        )
        .group_by(SalesOrder.source)
        .order_by(sqlfunc.count(SalesOrder.id).desc())
    )
    return [
        {
            "source": r.source.value if hasattr(r.source, "value") else str(r.source),
            "order_count": r.order_count,
        }
        for r in rows.all()
    ]


@router.get("/analytics/by-segment", response_model=list)
async def sales_by_segment(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Order count grouped by customer segment tag — supports CRM segment performance tracking.
    """
    from app.models.sales import Customer
    rows = await db.execute(
        select(
            Customer.segment,
            Customer.channel,
            sqlfunc.count(SalesOrder.id).label("order_count"),
        )
        .join(Customer, SalesOrder.customer_id == Customer.id)
        .where(Customer.segment.isnot(None))
        .group_by(Customer.segment, Customer.channel)
        .order_by(sqlfunc.count(SalesOrder.id).desc())
    )
    return [
        {
            "segment": r.segment,
            "channel": r.channel.value if hasattr(r.channel, "value") else str(r.channel),
            "order_count": r.order_count,
        }
        for r in rows.all()
    ]


@router.get("/analytics/by-campaign", response_model=list)
async def sales_by_campaign(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Order count and campaign attribution visibility.
    Links SalesOrder.campaign_id back to campaign names from the marketing module.
    """
    from app.models.marketing import Campaign
    rows = await db.execute(
        select(
            SalesOrder.campaign_id,
            Campaign.campaign_name,
            Campaign.campaign_type,
            sqlfunc.count(SalesOrder.id).label("order_count"),
        )
        .join(Campaign, SalesOrder.campaign_id == Campaign.id, isouter=True)
        .where(SalesOrder.campaign_id.isnot(None))
        .group_by(SalesOrder.campaign_id, Campaign.campaign_name, Campaign.campaign_type)
        .order_by(sqlfunc.count(SalesOrder.id).desc())
    )
    return [
        {
            "campaign_id": str(r.campaign_id),
            "campaign_name": r.campaign_name,
            "campaign_type": r.campaign_type.value if hasattr(r.campaign_type, "value") else str(r.campaign_type),
            "order_count": r.order_count,
        }
        for r in rows.all()
    ]


# ── Customer Statement & Credit ───────────────────────────────────────────────

@router.get("/customers/{customer_id}/statement", response_model=CustomerStatement)
async def customer_statement(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    result = await svc.get_customer_statement(db, customer_id)
    if not result:
        raise HTTPException(404, "Customer not found")
    return result


@router.get("/customers/{customer_id}/credit-check", response_model=CreditCheckResult)
async def credit_check(
    customer_id: uuid.UUID,
    order_value: Decimal = Query(..., description="Proposed order value to check against credit limit"),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    result = await svc.get_credit_check(db, customer_id, order_value)
    if not result:
        raise HTTPException(404, "Customer not found")
    return result


# ── Available to promise ──────────────────────────────────────────────────────

@router.get("/atp")
async def available_to_promise(
    product_id: uuid.UUID,
    quantity: Decimal = Query(..., gt=0),
    warehouse_id: Optional[uuid.UUID] = None,
    horizon_days: int = Query(60, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Free stock now, open orders ahead in the queue, planned production / purchase supply, and the first date the
    quantity can be promised."""
    from app.services import atp_service

    return await atp_service.promise(db, product_id, quantity, warehouse_id, horizon_days)


@router.get("/orders/{so_id}/atp")
async def order_available_to_promise(
    so_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Per open line of the order: what is reserved, what is still open (backorder) and when it can be promised."""
    from app.services import atp_service

    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_action(current_user, so, "view")
    lines = []
    for line in sorted(so.lines, key=lambda x: x.line_no):
        open_qty = max(line.ordered_quantity - max(line.allocated_quantity, line.shipped_quantity), Decimal("0"))
        p = None
        if open_qty > 0:
            p = await atp_service.promise(db, line.product_id, open_qty, so.warehouse_id, exclude_so_id=so.id,
                                          confirmed_before=so.confirmed_at)
        lines.append({"line_no": line.line_no, "product_id": str(line.product_id),
                      "ordered": float(line.ordered_quantity), "reserved": float(line.allocated_quantity),
                      "shipped": float(line.shipped_quantity), "backorder": float(open_qty),
                      "promise_date": p["promise_date"] if p else None, "note": p["note"] if p else "Reserved in full.",
                      "production_planned": float(line.production_planned_qty or 0),
                      "production_note": line.production_plan_note})
    return {"so_id": str(so.id), "order_no": so.order_no, "status": so.status.value, "lines": lines}


@router.post("/orders/{so_id}/plan-backorder")
async def plan_order_backorder(
    so_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Retry handing the order's backorder to production (after materials arrived, a recipe was approved, ...)."""
    from app.services import backorder_production_service

    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_action(current_user, so, "edit")
    if so.status not in (SOStatus.CONFIRMED, SOStatus.ALLOCATED):
        raise HTTPException(422, "Only a confirmed order can hand its backorder to production.")
    results = await backorder_production_service.plan_backorders(db, so, current_user.id)
    await db.commit()
    return {"so_id": str(so.id), "lines": results}


# ── Order Margin ──────────────────────────────────────────────────────────────

@router.get("/orders/{so_id}/margin", response_model=OrderMarginSummary)
async def order_margin(
    so_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    result = await svc.get_order_margin(db, so_id)
    if not result:
        raise HTTPException(404, "Sales order not found")
    return result


@router.get("/reports/margin-summary", response_model=list)
async def margin_summary_report(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy.orm import selectinload as _sil
    result = await db.execute(
        select(SalesOrder)
        .options(_sil(SalesOrder.lines), _sil(SalesOrder.customer))
        .where(SalesOrder.status.notin_([SOStatus.CANCELLED, SOStatus.DRAFT]))
        .order_by(SalesOrder.order_date.desc())
        .limit(limit)
    )
    orders = result.scalars().all()
    rows = []
    for so in orders:
        total_rev = sum(
            l.ordered_quantity * l.unit_price * (1 - l.discount_pct)
            for l in (so.lines or [])
        ) or Decimal("0")
        lines_with_cost = [l for l in (so.lines or []) if l.cost_price is not None]
        total_cost = sum(l.ordered_quantity * l.cost_price for l in lines_with_cost) if lines_with_cost else None
        gross_margin_pct = (
            ((total_rev - total_cost) / total_rev * 100).quantize(Decimal("0.01"))
            if total_cost is not None and total_rev > 0
            else None
        )
        rows.append({
            "so_id": str(so.id),
            "order_no": so.order_no,
            "customer_name": so.customer.name if so.customer else None,
            "order_date": so.order_date.isoformat() if so.order_date else None,
            "total_revenue": float(total_rev.quantize(Decimal("0.01"))),
            "total_cost": float(total_cost.quantize(Decimal("0.01"))) if total_cost is not None else None,
            "gross_margin_pct": float(gross_margin_pct) if gross_margin_pct is not None else None,
            "lines_with_cost": len(lines_with_cost),
        })
    return rows


from pydantic import BaseModel as _BaseModel, EmailStr as _EmailStr


class MarketplacePaidIn(_BaseModel):
    buyer_email: Optional[_EmailStr] = None
    buyer_name: str = "customer"


@router.post("/orders/{so_id}/marketplace-paid")
async def marketplace_order_paid(
    so_id: uuid.UUID,
    body: MarketplacePaidIn,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Payment received for a marketplace (online) order: invoice now, e-mail the buyer, paper copy for the parcel."""
    from app.models.sales import OrderSource
    from app.services.invoice_delivery_service import invoice_paid_marketplace_order

    so = await crud.get_so(db, so_id)
    if not so:
        raise HTTPException(404, "Sales order not found")
    _require_so_action(current_user, so, "edit")
    if so.source != OrderSource.ECOMMERCE:
        raise HTTPException(422, "Only online marketplace orders are invoiced on payment; shop orders are invoiced on delivery.")
    from sqlalchemy import select as _select

    from app.models.sales import Invoice

    had_invoice = (await db.execute(_select(Invoice.id).where(Invoice.so_id == so.id).limit(1))).first() is not None
    try:
        inv = await invoice_paid_marketplace_order(db, so.id, body.buyer_email, body.buyer_name[:200], current_user.id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if inv is None:
        raise HTTPException(422, "The invoice could not be created (check the sales posting rule).")
    await db.commit()
    return {"invoice_id": str(inv.id), "invoice_no": inv.invoice_no, "already_invoiced": had_invoice,
            "emailed": bool(body.buyer_email) and not had_invoice, "print_for_parcel": True}
