from __future__ import annotations
from typing import List, Optional
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import has_permission
from app.core.config import settings
from app.core.deps import get_current_user

from app.db.session import get_db
from app.schemas.portal import (
    PortalAccountCreate, PortalAccountRead, PortalAccountUpdate,
    PortalUserInvite, PortalUserRead,
    PortalLoginRequest, PortalLoginResponse,
    PortalPasswordSetRequest,
    PortalClaimCreate, PortalClaimRead, PortalClaimReview,
    PortalDraftOrderCreate, PortalDraftOrderRead, PortalDraftOrderReview,
    PortalActivityRead,
    PortalAIRecRead, PortalAIRecAck,
)
import app.services.portal_service as svc

async def _staff_access(request: Request, current_user=Depends(get_current_user)):
    """Staff administration of customer/distributor portals: reading needs sales.view, changes need sales.edit.
    (Distributors themselves use /portal-self with their own sign-in.)"""
    needed = "sales.view" if request.method == "GET" else "sales.edit"
    if not has_permission(current_user, needed):
        raise HTTPException(403, f"Missing permission {needed}")
    return current_user


router = APIRouter(dependencies=[Depends(_staff_access)])


async def _manage_access(current_user=Depends(get_current_user)):
    if not has_permission(current_user, "partner_portal.manage_access"):
        raise HTTPException(403, "Missing permission partner_portal.manage_access")
    return current_user


def _with_link(user, token: str) -> dict:
    """Invitation/set-password link, returned once to the staff member who sends it to the customer."""
    out = PortalUserRead.model_validate(user).model_dump(mode="json")
    out["activation_link"] = f"{settings.PUBLIC_APP_URL.rstrip('/')}/portal/activate?token={token}"
    return out


# ── Portal Accounts (internal admin) ─────────────────────────────────────────

@router.get("/accounts", response_model=List[PortalAccountRead])
async def list_accounts(
    status: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
):
    return await svc.get_accounts(db, status=status, skip=skip, limit=limit)


@router.post("/accounts", response_model=PortalAccountRead, status_code=201)
async def create_account(data: PortalAccountCreate, db: AsyncSession = Depends(get_db)):
    return await svc.create_account(db, data)


@router.get("/accounts/{account_id}", response_model=PortalAccountRead)
async def get_account(account_id: str, db: AsyncSession = Depends(get_db)):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return acc


@router.patch("/accounts/{account_id}", response_model=PortalAccountRead)
async def update_account(account_id: str, data: PortalAccountUpdate, db: AsyncSession = Depends(get_db)):
    acc = await svc.update_account(db, account_id, data)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return acc


@router.post("/accounts/{account_id}/activate", response_model=PortalAccountRead)
async def activate_account(account_id: str, db: AsyncSession = Depends(get_db)):
    acc = await svc.activate_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return acc


@router.post("/accounts/{account_id}/suspend", response_model=PortalAccountRead)
async def suspend_account(account_id: str, db: AsyncSession = Depends(get_db)):
    acc = await svc.suspend_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return acc


# ── Portal Users ──────────────────────────────────────────────────────────────

@router.get("/accounts/{account_id}/users", response_model=List[PortalUserRead])
async def list_users(account_id: str, db: AsyncSession = Depends(get_db)):
    return await svc.get_users(db, account_id)


@router.post("/accounts/{account_id}/users/invite", status_code=201)
async def invite_user(account_id: str, data: PortalUserInvite, db: AsyncSession = Depends(get_db),
                      staff=Depends(_manage_access)):
    from sqlalchemy import func, select

    from app.models.portal import PortalUser

    if await svc.get_account(db, account_id) is None:
        raise HTTPException(404, "Portal account not found")
    if (await db.execute(select(PortalUser.id).where(func.lower(PortalUser.email) == data.email.strip().lower()))).first():
        raise HTTPException(409, "A portal user with this e-mail already exists.")
    data.invited_by = staff.username
    user = await svc.invite_user(db, account_id, data)
    return _with_link(user, user.raw_invitation_token)


# ── Shop sign-up requests from the app (M39.S02.T003) ─────────────────────────

@router.get("/signup-requests")
async def signup_requests(db: AsyncSession = Depends(get_db)):
    """Pending self sign-up requests, newest first."""
    import json

    from sqlalchemy import select

    from app.api.v1.endpoints.portal_self import SIGNUP_PREFIX
    from app.models.portal import PortalAccount, PortalAccountStatus

    rows = (await db.execute(select(PortalAccount).where(PortalAccount.portal_status == PortalAccountStatus.PENDING,
                                                         PortalAccount.notes.startswith(SIGNUP_PREFIX))
                             .order_by(PortalAccount.created_at.desc()).limit(200))).scalars().all()
    return [{"id": str(a.id), "account_code": a.account_code, "contact_name": a.primary_contact_name,
             "email": a.primary_contact_email, "phone": a.primary_contact_phone,
             "created_at": a.created_at.isoformat() if a.created_at else None,
             **json.loads(a.notes[len(SIGNUP_PREFIX):])} for a in rows]


@router.post("/signup-requests/{account_id}/approve", status_code=201)
async def approve_signup(account_id: str, customer_id: Optional[str] = None, db: AsyncSession = Depends(get_db),
                         staff=Depends(_manage_access)):
    """Approve a shop: link an existing customer (customer_id) or create one (retail, cash on delivery until finance
    sets credit terms), activate the account and invite the contact as its owner. Returns the set-password link."""
    import json
    import secrets
    import uuid as _uuid
    from decimal import Decimal

    from sqlalchemy import func, select

    from app.api.v1.endpoints.portal_self import SIGNUP_PREFIX
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalUser, PortalUserRole
    from app.models.sales import Customer, CustomerChannel
    from app.schemas.portal import PortalUserInvite

    try:
        acc_id, cust_id = _uuid.UUID(account_id), (_uuid.UUID(customer_id) if customer_id else None)
    except ValueError:
        raise HTTPException(422, "Invalid id.")
    acc = (await db.execute(select(PortalAccount).where(PortalAccount.id == acc_id).with_for_update())).scalar_one_or_none()
    if acc is None or acc.portal_status != PortalAccountStatus.PENDING or not (acc.notes or "").startswith(SIGNUP_PREFIX):
        raise HTTPException(404, "Sign-up request not found")
    req = json.loads(acc.notes[len(SIGNUP_PREFIX):])
    if (await db.execute(select(PortalUser.id).where(func.lower(PortalUser.email) == acc.primary_contact_email))).first():
        raise HTTPException(409, "A portal user with this e-mail already exists.")
    if customer_id:
        customer = await db.get(Customer, cust_id)
        if customer is None or not customer.is_active:
            raise HTTPException(422, "Customer not found or inactive.")
    else:
        customer = Customer(code=f"SHOP-{secrets.token_hex(3).upper()}", name=req["shop_name"], channel=CustomerChannel.RETAIL,
                            currency="KES", contact_person=acc.primary_contact_name, phone=acc.primary_contact_phone,
                            email=acc.primary_contact_email, address=req.get("address"), delivery_address=req.get("address"),
                            payment_terms_days=0, credit_limit=Decimal("0"),
                            gps_lat=Decimal(req["lat"]) if req.get("lat") else None,
                            gps_lng=Decimal(req["lng"]) if req.get("lng") else None)
        db.add(customer)
        await db.flush()
    acc.linked_customer_id, acc.portal_status = str(customer.id), PortalAccountStatus.ACTIVE
    acc.notes = f"Approved by {staff.username}. " + acc.notes  # keeps the original request; no longer listed as pending
    # one transaction: invite_user commits the customer, the account change and the owner together (or none of them)
    user = await svc.invite_user(db, str(acc.id), PortalUserInvite(full_name=acc.primary_contact_name, email=acc.primary_contact_email,
                                                                   phone=acc.primary_contact_phone, role_type=PortalUserRole.OWNER,
                                                                   invited_by=staff.username))
    return {"customer_id": str(customer.id), "customer_code": customer.code, **_with_link(user, user.raw_invitation_token)}


@router.post("/users/{user_id}/password-link")
async def password_link(user_id: str, db: AsyncSession = Depends(get_db), staff=Depends(_manage_access)):
    """New set-password link for a user who forgot their password (the old password keeps working until used)."""
    import uuid as _uuid

    from app.models.portal import PortalUser

    user = await db.get(PortalUser, _uuid.UUID(user_id))
    if user is None:
        raise HTTPException(404, "Portal user not found")
    if not user.is_active and user.invitation_token is None:  # deactivated (deactivation clears links)
        raise HTTPException(409, "This user is deactivated; invite a new user instead.")
    token = svc.new_invitation(user)
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), svc.PortalActivityType.OTHER,
                            notes=f"Set-password link issued by {staff.username}")
    await db.commit()
    await db.refresh(user)
    return _with_link(user, token)


class PhoneChange(BaseModel):
    phone: str = Field(min_length=9, max_length=20)


@router.post("/users/{user_id}/phone", response_model=PortalUserRead)
async def change_phone(user_id: str, body: PhoneChange, request: Request, db: AsyncSession = Depends(get_db),
                       staff=Depends(_manage_access)):
    """Change a partner's phone (their CONNECT sign-in number): fresh second factor, pending codes voided, CONNECT devices signed out,
    a number already on another active portal user refused (no shared/recycled-number takeover). The number is not written to the log."""
    import httpx
    import uuid as _uuid

    from sqlalchemy import select

    from app.models.portal import PortalUser, phone_e164
    from app.services import connect_directory
    from app.services.ecosystem_identity import require_step_up

    require_step_up(request, staff, "portal_user.change_phone")
    user = await db.get(PortalUser, _uuid.UUID(user_id))
    if user is None:
        raise HTTPException(404, "Portal user not found")
    e164 = phone_e164(body.phone)
    if not 11 <= len(e164) <= 15:
        raise HTTPException(422, "Enter the number with its country code, e.g. +254 7XX XXX XXX.")
    clash = (await db.execute(select(PortalUser.id).where(PortalUser.phone_e164 == e164, PortalUser.id != user.id,
                                                          PortalUser.is_active.is_(True)).limit(1))).first()
    if clash:
        raise HTTPException(409, "This number belongs to another active portal user.")
    user.phone = body.phone.strip()
    user.connect_otp_hash = user.connect_otp_expires_at = None
    user.connect_otp_attempts = 0
    if connect_directory.configured():
        try:
            await connect_directory.end_partner_sessions(user.id)
        except httpx.HTTPError:
            raise HTTPException(502, "POVU CONNECT could not sign this person out; the number was not changed. Try again.")
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), svc.PortalActivityType.OTHER,
                            notes=f"Phone number changed by {staff.username}; CONNECT sessions ended")
    await db.commit()
    await db.refresh(user)
    return user


@router.post("/users/{user_id}/deactivate", response_model=PortalUserRead, dependencies=[Depends(_manage_access)])
async def deactivate_user(user_id: str, db: AsyncSession = Depends(get_db)):
    user = await svc.deactivate_user(db, user_id)
    if not user:
        raise HTTPException(404, "Portal user not found")
    return user


# ── Portal Self-Service (scoped to account) ───────────────────────────────────

@router.get("/accounts/{account_id}/dashboard")
async def portal_dashboard(account_id: str, db: AsyncSession = Depends(get_db)):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    try:
        return await svc.get_portal_dashboard(db, acc)
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.get("/accounts/{account_id}/orders")
async def portal_orders(
    account_id: str,
    status: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return await svc.get_portal_orders(db, acc, status=status, skip=skip, limit=limit)


@router.get("/accounts/{account_id}/orders/{order_id}")
async def portal_order_detail(account_id: str, order_id: str, db: AsyncSession = Depends(get_db)):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    order = await svc.get_portal_order_detail(db, acc, order_id)
    if not order:
        raise HTTPException(404, "Order not found or not accessible")
    return order


@router.get("/accounts/{account_id}/shipments")
async def portal_shipments(
    account_id: str,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return await svc.get_portal_shipments(db, acc, skip=skip, limit=limit)


@router.get("/accounts/{account_id}/invoices")
async def portal_invoices(
    account_id: str,
    status: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return await svc.get_portal_invoices(db, acc, status=status, skip=skip, limit=limit)


@router.get("/accounts/{account_id}/payments")
async def portal_payments(
    account_id: str,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return await svc.get_portal_payments(db, acc, skip=skip, limit=limit)


@router.get("/accounts/{account_id}/statement")
async def portal_statement(
    account_id: str,
    from_date: Optional[date] = Query(None),
    to_date: Optional[date] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    return await svc.get_portal_statement(db, acc, from_date=from_date, to_date=to_date)


# ── Claims ─────────────────────────────────────────────────────────────────────

@router.get("/accounts/{account_id}/claims", response_model=List[PortalClaimRead])
async def list_claims(account_id: str, status: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    return await svc.get_claims(db, account_id, status=status)


@router.post("/accounts/{account_id}/claims", response_model=PortalClaimRead, status_code=201)
async def submit_claim(
    account_id: str,
    data: PortalClaimCreate,
    submitted_by: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    return await svc.create_claim(db, account_id, submitted_by or "portal_user", data)


@router.patch("/claims/{claim_id}/review", response_model=PortalClaimRead)
async def review_claim(claim_id: str, data: PortalClaimReview, db: AsyncSession = Depends(get_db)):
    claim = await svc.review_claim(db, claim_id, data)
    if not claim:
        raise HTTPException(404, "Claim not found")
    return claim


# ── Draft Orders ──────────────────────────────────────────────────────────────

@router.get("/accounts/{account_id}/draft-orders", response_model=List[PortalDraftOrderRead])
async def list_draft_orders(account_id: str, status: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    return await svc.get_draft_orders(db, account_id, status=status)


@router.post("/accounts/{account_id}/draft-orders", response_model=PortalDraftOrderRead, status_code=201)
async def create_draft_order(
    account_id: str,
    data: PortalDraftOrderCreate,
    submitted_by: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    return await svc.create_draft_order(db, account_id, submitted_by or "portal_user", data)


@router.post("/accounts/{account_id}/draft-orders/{draft_id}/submit", response_model=PortalDraftOrderRead)
async def submit_draft_order(account_id: str, draft_id: str, db: AsyncSession = Depends(get_db)):
    draft = await svc.submit_draft_order(db, draft_id)
    if not draft:
        raise HTTPException(404, "Draft order not found")
    return draft


@router.patch("/draft-orders/{draft_id}/review", response_model=PortalDraftOrderRead)
async def review_draft_order(draft_id: str, data: PortalDraftOrderReview, db: AsyncSession = Depends(get_db)):
    draft = await svc.review_draft_order(db, draft_id, data)
    if not draft:
        raise HTTPException(404, "Draft order not found")
    return draft


@router.post("/accounts/{account_id}/reorder/{source_order_id}", response_model=PortalDraftOrderRead)
async def reorder(
    account_id: str,
    source_order_id: str,
    submitted_by: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")
    draft = await svc.reorder_from_order(db, acc, submitted_by or "portal_user", source_order_id)
    if not draft:
        raise HTTPException(404, "Source order not found or not accessible")
    return draft


# ── Activity Logs ─────────────────────────────────────────────────────────────

@router.get("/accounts/{account_id}/activity", response_model=List[PortalActivityRead])
async def get_activity_logs(account_id: str, limit: int = 100, db: AsyncSession = Depends(get_db)):
    return await svc.get_activity_logs(db, account_id=account_id, limit=limit)


# ── Reports ───────────────────────────────────────────────────────────────────

@router.get("/reports/adoption")
async def adoption_report(db: AsyncSession = Depends(get_db)):
    return await svc.portal_adoption_report(db)


# ── AI Agents ─────────────────────────────────────────────────────────────────

@router.post("/ai/run-support-assistant")
async def run_support_assistant(db: AsyncSession = Depends(get_db)):
    recs = await svc.run_support_assistant(db)
    return {"generated": len(recs), "message": f"Support Assistant generated {len(recs)} recommendations"}


@router.post("/ai/run-friction-monitor")
async def run_friction_monitor(db: AsyncSession = Depends(get_db)):
    recs = await svc.run_friction_monitor(db)
    return {"generated": len(recs), "message": f"Friction Monitor generated {len(recs)} recommendations"}


@router.post("/ai/run-commercial-opportunity")
async def run_commercial_opportunity(db: AsyncSession = Depends(get_db)):
    recs = await svc.run_commercial_opportunity(db)
    return {"generated": len(recs), "message": f"Commercial Opportunity agent generated {len(recs)} recommendations"}


@router.get("/ai/recommendations", response_model=List[PortalAIRecRead])
async def get_ai_recommendations(
    agent_type: Optional[str] = None,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    return await svc.get_ai_recommendations(db, agent_type=agent_type, status=status)


@router.patch("/ai/recommendations/{rec_id}", response_model=PortalAIRecRead)
async def ack_recommendation(rec_id: str, data: PortalAIRecAck, db: AsyncSession = Depends(get_db)):
    rec = await svc.ack_ai_recommendation(db, rec_id, data)
    if not rec:
        raise HTTPException(404, "Recommendation not found")
    return rec


# ── Order Tracking (confirmed ERP sales orders for portal account) ─────────────

@router.get("/accounts/{account_id}/sales-orders")
async def portal_sales_orders(
    account_id: str,
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Return confirmed ERP sales orders linked to the portal account's customer."""
    from sqlalchemy import select
    from app.models.portal import PortalAccount
    from sqlalchemy import String
    from app.models.sales import SalesOrder, SOStatus

    acc = await svc.get_account(db, account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")

    if not acc.linked_customer_id:
        return []

    result = await db.execute(
        select(SalesOrder)
        .where(
            SalesOrder.customer_id.cast(String) == str(acc.linked_customer_id)
        )
        .order_by(SalesOrder.created_at.desc())
        .limit(limit)
    )
    orders = result.scalars().all()
    return [
        {
            "id": str(o.id),
            "order_no": o.order_no,
            "order_date": str(o.order_date) if o.order_date else None,
            "status": o.status,
            "payment_status": o.payment_status,
            "total_amount": float(o.total_amount) if hasattr(o, "total_amount") and o.total_amount else None,
            "currency": getattr(o, "currency", "KES"),
            "requested_delivery_date": str(o.requested_delivery_date) if o.requested_delivery_date else None,
            "created_at": o.created_at.isoformat() if o.created_at else "",
        }
        for o in orders
    ]


# ── Sell-Through Upload (distributor portal) ──────────────────────────────────

from pydantic import BaseModel as _BaseModel

class SellThroughUploadIn(_BaseModel):
    account_id: str
    period_start: str
    period_end: str
    total_units_sold: int
    total_value: Optional[float] = None
    notes: Optional[str] = None
    upload_reference: Optional[str] = None


@router.post("/sell-through-upload", status_code=201)
async def submit_sell_through(
    payload: SellThroughUploadIn,
    db: AsyncSession = Depends(get_db),
):
    """
    Distributor self-service sell-through data submission.
    Creates a portal sell-through upload record for internal review.
    """
    from app.models.portal import PortalAccount, PortalSellThroughUpload
    from datetime import date
    import uuid as _uuid2

    acc = await svc.get_account(db, payload.account_id)
    if not acc:
        raise HTTPException(404, "Portal account not found")

    upload = PortalSellThroughUpload(
        portal_account_id=acc.id,
        period_start=date.fromisoformat(payload.period_start),
        period_end=date.fromisoformat(payload.period_end),
        total_units_sold=payload.total_units_sold,
        total_value=payload.total_value,
        notes=payload.notes,
        upload_reference=payload.upload_reference,
    )
    db.add(upload)
    await db.commit()
    await db.refresh(upload)
    return {
        "upload_id": str(upload.id),
        "status": "PENDING",
        "period": f"{payload.period_start} to {payload.period_end}",
        "message": "Sell-through data received. Pending review.",
    }
