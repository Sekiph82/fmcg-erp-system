"""Distributor / customer self-service portal (M38.S01.T002).

Signed in with the portal realm cookie (``app.core.external_auth``), never a staff session. Every query is scoped to
the signed-in user's own portal account and its linked customer. Prices are always resolved on the server (price
lists for the customer/distributor, else the product's selling price); a placed order becomes a DRAFT sales order
(source DISTRIBUTOR) that sales staff confirm — the credit-limit check runs at that confirmation.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit as rl
from app.core import external_auth as ext
from app.core.config import settings
from app.db.session import get_db
from app.models.portal import PortalActivityType, PortalUser, PortalUserRole, phone_e164
from app.schemas.portal import PortalClaimCreate
from app.services import dealer_network, portal_service as svc

public = APIRouter()   # sign-in endpoints (no session yet)
router = APIRouter()   # everything else: signed-in portal user only

ORDERING_ROLES = {PortalUserRole.OWNER, PortalUserRole.BUYER}
CLAIM_ROLES = {PortalUserRole.OWNER, PortalUserRole.BUYER, PortalUserRole.LOGISTICS}


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class ActivateIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


class OrderLineIn(BaseModel):
    product_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=Decimal("1000000"))


class OrderIn(BaseModel):
    client_ref: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")  # idempotency key from the browser
    requested_delivery_date: date
    notes: Optional[str] = Field(default=None, max_length=1000)
    lines: List[OrderLineIn] = Field(min_length=1, max_length=200)
    payment_method: Optional[str] = Field(default=None, pattern=r"^(cash|mpesa|credit)$")  # must be one the account allows


def payment_options(customer) -> dict:
    """How this customer may pay, from its commercial terms (no separate setting): prepaid accounts pay by M-Pesa
    before delivery; accounts without credit days pay on delivery (cash or M-Pesa); credit accounts may also buy on
    their terms. The first option is the default."""
    if customer.is_prepaid:
        allowed = ["mpesa"]
    elif not customer.payment_terms_days or (customer.credit_limit is not None and customer.credit_limit <= 0):
        allowed = ["cash", "mpesa"]
    else:
        allowed = ["credit", "mpesa", "cash"]
    return {"allowed": allowed, "default": allowed[0], "prepaid": bool(customer.is_prepaid),
            "terms_days": customer.payment_terms_days if "credit" in allowed else 0,
            "credit_limit": float(customer.credit_limit) if "credit" in allowed and customer.credit_limit is not None else None}


async def _customer(db: AsyncSession, user: PortalUser):
    from app.models.sales import Customer

    cid = user.account.linked_customer_id
    try:
        customer = await db.get(Customer, uuid.UUID(cid)) if cid else None
    except ValueError:
        customer = None
    if customer is None or not customer.is_active:
        raise HTTPException(409, "Your account is not linked to an active customer yet. Please contact your sales representative.")
    return customer


def _distributor_id(user: PortalUser):
    try:
        return uuid.UUID(user.account.linked_distributor_id) if user.account.linked_distributor_id else None
    except ValueError:
        return None


async def _dealer_context(db: AsyncSession, user: PortalUser, customer) -> dict:
    """M60.G10: is this account a dealer (dealer screens in CONNECT), or a retailer served by one (who supplies it)."""
    from app.models.distribution import Distributor, DistributorStatus
    from app.services import dealer_network as dn

    dist = _distributor_id(user)
    d = await db.get(Distributor, dist) if dist else None
    if d is not None and d.status == DistributorStatus.ACTIVE:
        return {"is_dealer": True, "dealer_name": d.name, "supplied_by": None}
    serving = await dn.assigned_dealer(db, customer.id) if customer is not None and customer.is_active else None
    return {"is_dealer": False, "dealer_name": None, "supplied_by": {"name": serving.name, "phone": serving.phone} if serving else None}


def _me(user: PortalUser, customer=None) -> dict:
    a = user.account
    return {"id": str(user.id), "full_name": user.full_name, "email": user.email, "role": user.role_type.value,
            "can_order": user.role_type in ORDERING_ROLES,
            "can_pay": user.role_type in ORDERING_ROLES | {PortalUserRole.FINANCE}, "account_code": a.account_code,
            "account_type": a.account_type.value, "can_view_prices": bool(a.can_view_prices),
            "customer_name": customer.name if customer else None, "currency": customer.currency if customer else a.default_currency}


async def _price(db: AsyncSession, product, customer, distributor_id, quantity: Decimal, cache: Optional[dict] = None):
    from app.services.customer_pricing import unit_price

    return await unit_price(db, product, customer, distributor_id, quantity, cache=cache)


# ── sign-in ───────────────────────────────────────────────────────────────────

@public.post("/auth/login")
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    from sqlalchemy.orm import selectinload

    from app.models.portal import PortalAccountStatus

    key = await ext.login_guard("portal", body.email, request)
    user = (await db.execute(select(PortalUser).options(selectinload(PortalUser.account))
                             .where(func.lower(PortalUser.email) == body.email.strip().lower()))).scalar_one_or_none()
    usable = user is not None and user.is_active and user.account.portal_status == PortalAccountStatus.ACTIVE
    if not usable or not await ext.password_login(db, response, "portal", user, body.password, key):
        if not usable:
            ext.dummy_password_check(body.password)
            await ext.record_login_failure(key)
        raise HTTPException(401, "E-mail or password is incorrect, or the account is not active.")
    user.last_login_at = datetime.utcnow()
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.LOGIN)
    await db.commit()
    return _me(user)


@public.post("/auth/activate")
async def activate(body: ActivateIn, db: AsyncSession = Depends(get_db)):
    user = await svc.activate_user_with_password(db, body.token, body.new_password)
    if not user:
        raise HTTPException(400, "This link is invalid or has expired. Ask your sales representative for a new one.")
    return {"detail": "Password set. You can sign in now.", "email": user.email}


class SignupIn(BaseModel):
    shop_name: str = Field(min_length=2, max_length=150)
    contact_name: str = Field(min_length=2, max_length=150)
    phone: str = Field(min_length=9, max_length=20, pattern=r"^\+?[0-9 ]+$")
    email: str = Field(min_length=5, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    address: str = Field(min_length=3, max_length=300)
    lat: Optional[Decimal] = Field(default=None, ge=-90, le=90)
    lng: Optional[Decimal] = Field(default=None, ge=-180, le=180)


SIGNUP_PREFIX = "SIGNUP:"  # ponytail: the request rides in PortalAccount.notes as JSON; a column when requests need search


@public.post("/auth/signup-request", status_code=202)
async def signup_request(body: SignupIn, request: Request, db: AsyncSession = Depends(get_db)):
    """A shop asks for an ordering account from the app. Sales staff review it (Customer Portal → requests), create or
    link the customer and send the set-password link. Same answer whether or not the e-mail is known."""
    import json

    from app.core.login_limiter import check_login_allowed, record_login_failure
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType

    key = f"portal-signup:{rl.client_ip(request)}"
    await check_login_allowed(key)
    await record_login_failure(key)  # every request counts: at most a few per address per window
    email = body.email.strip().lower()
    known = (await db.execute(select(PortalUser.id).where(func.lower(PortalUser.email) == email))).first() or (
        await db.execute(select(PortalAccount.id).where(func.lower(PortalAccount.primary_contact_email) == email,
                                                        PortalAccount.portal_status == PortalAccountStatus.PENDING))).first()
    if not known:
        db.add(PortalAccount(
            account_code=f"REQ-{secrets.token_hex(4).upper()}", account_type=PortalAccountType.RETAILER,
            portal_status=PortalAccountStatus.PENDING, primary_contact_name=body.contact_name.strip(),
            primary_contact_email=email, primary_contact_phone=body.phone.strip(), can_view_prices=True,
            notes=SIGNUP_PREFIX + json.dumps({"shop_name": body.shop_name.strip(), "address": body.address.strip(),
                                              "lat": str(body.lat) if body.lat is not None else None,
                                              "lng": str(body.lng) if body.lng is not None else None})))
        await db.commit()
        from app.services.notifications_service import notify_permission_holders
        try:
            await notify_permission_holders(db, "partner_portal.manage_access", f"Shop sign-up: {body.shop_name.strip()}",
                                            f"{body.contact_name.strip()} asked for an ordering account (Customer Portal → requests).",
                                            module="sales")
        except Exception:  # the request is saved; staff also see it in the list
            pass
    return {"detail": "Thank you. Our sales team will check your request and send you a link to set your password."}


@public.post("/auth/logout")
async def logout(request: Request, response: Response):
    await ext.sign_out(request, response, "portal")
    return {"detail": "Signed out"}


# ── POVU CONNECT phone sign-in (M53.S01.T003) ─────────────────────────────────
# A partner (active portal user of an active account) types the phone number staff have on record; a 6-digit code goes to that number
# only (number change = staff change the portal user). The same answer whether or not the number is known (no enumeration); 5 requests or
# wrong codes per number and address lock it for a while; 5 wrong codes kill the code; a code works once, for 5 minutes. A right code
# returns a 2-minute Synapse JWT login (sub = p-<portal user id>), which the CONNECT app exchanges at Synapse (org.matrix.login.jwt).
OTP_TTL, OTP_TRIES = 300, 5
SENT = {"detail": "If this number belongs to an active partner account, we sent it a code."}


def connect_localpart(user_id) -> str:
    return f"p-{uuid.UUID(str(user_id)).hex}"


def _otp_mac(user_id, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"connect-otp:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


class PhoneIn(BaseModel):
    phone: str = Field(min_length=9, max_length=20, pattern=r"^\+?[0-9 ()-]+$")


class PhoneCodeIn(PhoneIn):
    code: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")


async def _partner_by_phone(db: AsyncSession, e164: str) -> Optional[PortalUser]:
    from app.models.portal import PortalAccount, PortalAccountStatus
    rows = (await db.execute(select(PortalUser).join(PortalAccount, PortalAccount.id == PortalUser.portal_account_id)
                             .where(PortalUser.phone_e164 == e164, PortalUser.is_active.is_(True),
                                    PortalAccount.portal_status == PortalAccountStatus.ACTIVE))).scalars().all()
    return rows[0] if len(rows) == 1 else None   # two people on one number: nobody (the code would reach both)


async def _send_code(to: str, code: str) -> None:
    """After the response: SMS latency or failure must not tell a caller whether the number is registered."""
    import logging
    from app.services.sms_sender import send_otp_sms
    try:
        await send_otp_sms(to, code)
    except Exception:
        logging.getLogger(__name__).exception("CONNECT sign-in code SMS failed")


@public.post("/connect/otp/start", status_code=202)
async def connect_otp_start(body: PhoneIn, request: Request, background: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    return await otp_start(db, body, request, background, _partner_by_phone)


async def otp_start(db: AsyncSession, body: PhoneIn, request: Request, background: BackgroundTasks, lookup):
    """Shared by partners (portal users) and supplier contacts (M54.S02.T001): lookup(db, e164) -> the one person or None."""
    from app.core.login_limiter import check_login_allowed, record_login_failure

    if not settings.CONNECT_JWT_SECRET:
        raise HTTPException(503, "Phone sign-in is not set up yet.")
    e164 = phone_e164(body.phone)
    key = await ext.login_guard("connect-otp", e164, request)
    number = f"connect-otp-number:{e164}"   # per number from any address: caps codes (and so guesses and SMS) per number;
    await check_login_allowed(number)       # counted for unknown numbers too, so a 429 says nothing about registration
    await record_login_failure(key)         # every request counts: a few codes per number and address per window
    await record_login_failure(number)
    user = await lookup(db, e164)
    if user is not None:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        user.connect_otp_hash, user.connect_otp_attempts = _otp_mac(user.id, code), 0
        user.connect_otp_expires_at = datetime.now(timezone.utc) + timedelta(seconds=OTP_TTL)
        await db.commit()
        background.add_task(_send_code, "+" + e164, code)
    return SENT


@public.post("/connect/otp/verify")
async def connect_otp_verify(body: PhoneCodeIn, request: Request, db: AsyncSession = Depends(get_db)):
    async def logged(user):
        await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.LOGIN, notes="POVU CONNECT phone sign-in")
    return await otp_verify(db, body, request, _partner_by_phone, connect_localpart, logged)


async def otp_verify(db: AsyncSession, body: PhoneCodeIn, request: Request, lookup, localpart, on_login) -> dict:
    import jwt

    from app.core.login_limiter import clear_login_failures, record_login_failure

    if not settings.CONNECT_JWT_SECRET:
        raise HTTPException(503, "Phone sign-in is not set up yet.")
    e164 = phone_e164(body.phone)
    key = await ext.login_guard("connect-otp", e164, request)
    user = await lookup(db, e164)
    now = datetime.now(timezone.utc)
    live = (user is not None and user.connect_otp_hash and user.connect_otp_expires_at and user.connect_otp_expires_at > now
            and user.connect_otp_attempts < OTP_TRIES)
    if not live or not hmac.compare_digest(user.connect_otp_hash, _otp_mac(user.id, body.code)):
        if live:
            user.connect_otp_attempts += 1
            await db.commit()
        await record_login_failure(key)
        raise HTTPException(401, "The code is wrong or has expired. Ask for a new code.")
    user.connect_otp_hash = user.connect_otp_expires_at = None   # used once
    user.last_login_at = datetime.utcnow()   # naive: portal_users.last_login_at is timestamp without time zone
    await on_login(user)
    await db.commit()
    clear_login_failures(key)
    token = jwt.encode({"sub": localpart(user.id), "iss": settings.CONNECT_JWT_ISSUER, "aud": settings.CONNECT_JWT_AUDIENCE,
                        "iat": now, "exp": now + timedelta(seconds=120), "jti": str(uuid.uuid4())},
                       settings.CONNECT_JWT_SECRET, algorithm="HS256")
    return {"login_token": token, "display_name": user.full_name}


# ── signed-in ─────────────────────────────────────────────────────────────────

@router.get("/me")
async def me(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.sales import Customer

    cid = user.account.linked_customer_id
    try:
        customer = await db.get(Customer, uuid.UUID(cid)) if cid else None
    except ValueError:
        customer = None
    return {**_me(user, customer), "linked": customer is not None and customer.is_active, **await _dealer_context(db, user, customer)}


class WebIdentityIn(BaseModel):
    visitor: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9-]+$")


@router.post("/web-identity")
async def verify_web_identity(body: WebIdentityIn, user: PortalUser = Depends(ext.get_portal_user),
                              db: AsyncSession = Depends(get_db)):
    """M47 review: a signed-in portal user is verified for their OWN e-mail, so the website may recognise this browser
    (form shortening, web-event workflows). Needs the visitor's marketing consent; never another address."""
    from app.services import web_analytics_service as wa
    linked = await wa.identify(db, body.visitor, user.email, verified=True)
    await db.commit()
    return {"linked": linked, "verified": linked}


@router.post("/password")
async def change_password(body: PasswordIn, response: Response, user: PortalUser = Depends(ext.get_portal_user),
                          db: AsyncSession = Depends(get_db)):
    from app.core.security import hash_password

    key = f"portal-pw:{user.id}"
    await ext.check_login_allowed(key)  # current-password guesses are rate-limited like sign-in
    if not ext.check_password(body.current_password, user.password_hash)[0]:
        await ext.record_login_failure(key)
        raise HTTPException(400, "Current password is incorrect.")
    if ext.check_password(body.new_password, user.password_hash)[0]:
        raise HTTPException(422, "Choose a password different from the current one.")
    from app.core.password_policy import PasswordPolicyError, validate_password   # same rules as staff /users/me/change-password
    try:
        validate_password(body.new_password, username=user.email)
    except PasswordPolicyError as e:
        raise HTTPException(422, {"error": "password_policy_violation", "violations": e.violations})
    user.password_hash = hash_password(body.new_password)
    await db.commit()
    ext.issue(response, "portal", user.id, user.password_hash)  # other sessions end; this one continues
    return {"detail": "Password changed"}


@router.get("/dashboard")
async def dashboard(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    await _customer(db, user)
    return await svc.get_portal_dashboard(db, user.account)


CATALOG_SCAN = 5000   # active products looked at per catalogue call (priced first, then paged)


@router.get("/catalog")
async def catalog(search: Optional[str] = Query(None, max_length=100), page: int = Query(1, ge=1, le=500),
                  user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.master import Product

    customer = await _customer(db, user)
    dist = _distributor_id(user)
    serving = None if dist else await dealer_network.assigned_dealer(db, customer.id)
    if serving is not None:   # M60.G10: a retailer sees its dealer's own price list and stock, not the company's
        items, more = await dealer_network.dealer_catalog(db, serving, search, page)
        show = bool(user.account.can_view_prices)
        return {"currency": customer.currency, "page": page, "has_more": more, "supplied_by": serving.name,
                "items": [{**{k: v for k, v in i.items() if k != "price"}, "unit_price": float(i["price"]) if show else None} for i in items]}
    q = select(Product).where(Product.is_active.is_(True))
    if search:
        like = f"%{search.strip()}%"
        q = q.where(or_(Product.name.ilike(like), Product.sku.ilike(like)))
    from app.services import atp_service

    # page over the orderable products: a product without a price is skipped BEFORE paging, so unpriced products that sort
    # first can no longer fill page 1 and show the customer an empty catalogue
    priced, cache = [], {}
    for p in (await db.execute(q.order_by(Product.name).limit(CATALOG_SCAN))).scalars():
        price = await _price(db, p, customer, dist, Decimal("1"), cache=cache)
        if price is not None:
            priced.append((p, price))
    rows = priced[(page - 1) * 50:page * 50]
    # coarse availability only (no stock figures): in stock now, or on backorder with the next planned supply date
    avail = await atp_service.availability_flags(db, [p.id for p, _ in rows])
    items = []
    from app.services import claims_service      # M60 (C3): the shop shows approved claims only
    guard = await claims_service.guard_sets(db, [p.id for p, _ in rows])
    by_product = await claims_service.approved_by_product(db, [p.id for p, _ in rows])
    for p, price in rows:
        a = avail.get(str(p.id), {"status": "on_backorder", "next_supply_date": None})
        items.append({"product_id": str(p.id), "sku": p.sku, "name": p.name, "uom": p.uom.value,
                      "description": claims_service.public_text(p.description or "", guard) or None,
                      "claims": by_product.get(p.id, []),
                      "units_per_carton": p.units_per_carton,
                      "unit_price": float(price) if user.account.can_view_prices else None,
                      "availability": a["status"], "next_supply_date": a["next_supply_date"]})
    if page == 1 and not search:   # M47.S01.T008: a catalogue visit is a product-usage signal for customer health
        await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.OTHER, "catalog_view")
        await db.commit()
    return {"currency": customer.currency, "page": page, "items": items, "has_more": len(priced) > page * 50}


VAN_LIVE_MINUTES = 15   # a van that has not reported for this long is off the map


@router.get("/vans/live")
async def live_vans(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """Where the street-sales vans are now. Van code and position only: never the driver's name or phone."""
    from app.models.van_sales import Van, VanStatus

    await _customer(db, user)
    since = datetime.now(timezone.utc) - timedelta(minutes=VAN_LIVE_MINUTES)
    rows = (await db.execute(select(Van).where(Van.status.in_((VanStatus.ACTIVE.value, VanStatus.ON_ROUTE.value)),
                                               Van.last_seen_at >= since, Van.last_lat.is_not(None))
                             .order_by(Van.van_code))).scalars().all()
    return {"refresh_seconds": 30, "vans": [{"van_code": v.van_code, "lat": float(v.last_lat), "lng": float(v.last_lng),
                                             "last_seen_at": v.last_seen_at.isoformat()} for v in rows]}


async def _priced(db: AsyncSession, body: OrderIn, customer, dist):
    """Server prices of an order's lines (list price for the account, before promotions) and the payment method; 422 when not orderable."""
    from app.models.master import Product
    if len({l.product_id for l in body.lines}) != len(body.lines):
        raise HTTPException(422, "Each product may appear only once in an order.")
    priced = []
    for line in body.lines:
        product = await db.get(Product, line.product_id)
        if product is None or not product.is_active:
            raise HTTPException(422, "A product in the order is not available.")
        price = await _price(db, product, customer, dist, line.quantity)
        if price is None:
            raise HTTPException(422, f"{product.name} has no price for your account.")
        priced.append((product, line.quantity, price))
    opts = payment_options(customer)
    method = body.payment_method or opts["default"]
    if method not in opts["allowed"]:
        raise HTTPException(422, "This payment method is not available for your account.")
    return priced, method


@router.post("/orders/quote")
async def quote_order(body: OrderIn, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """M54.S01.T002 review step: the ERP's own prices for the cart, nothing saved. Promotions are applied when the order is placed."""
    if user.role_type not in ORDERING_ROLES:
        raise HTTPException(403, "Your portal role cannot place orders.")
    customer = await _customer(db, user)
    dist = _distributor_id(user)
    serving = None if dist else await dealer_network.assigned_dealer(db, customer.id)
    if serving is not None:
        priced = await dealer_network.price_lines(db, serving, body.lines)
        method = "mpesa"   # dealers are paid through M-Pesa (owner decision 2026-12-16)
    else:
        priced, method = await _priced(db, body, customer, dist)
    show = bool(user.account.can_view_prices)
    lines = [{"product_id": str(p.id), "sku": p.sku, "name": p.name, "quantity": float(q), "uom": p.uom.value,
              "unit_price": float(price) if show else None, "line_total": float(q * price) if show else None} for p, q, price in priced]
    return {"currency": customer.currency, "payment_method": method, "lines": lines,
            "total": float(sum((q * price for _, q, price in priced), Decimal("0"))) if show else None}


@router.post("/orders", status_code=201)
async def place_order(body: OrderIn, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.sales import OrderSource, PaymentMethod, SalesOrder, SOLine, SOStatus
    from app.services.commercial_access_service import inherit_commercial_scope

    if user.role_type not in ORDERING_ROLES:
        raise HTTPException(403, "Your portal role cannot place orders.")
    customer = await _customer(db, user)
    if body.requested_delivery_date < date.today():
        raise HTTPException(422, "The delivery date cannot be in the past.")
    dist = _distributor_id(user)
    serving = None if dist else await dealer_network.assigned_dealer(db, customer.id)
    if serving is not None:   # M60.G10: the retailer's dealer fulfils it; it is the dealer's sale, not a company sales order
        priced = await dealer_network.price_lines(db, serving, body.lines)
        order, dup = await dealer_network.place_order(
            db, serving, customer, priced, client_ref=body.client_ref, delivery_date=body.requested_delivery_date, payment_method="mpesa",
            notes=body.notes, placed_by=f"{user.full_name} ({'POVU CONNECT' if getattr(user, 'via_connect', False) else 'Portal'})")
        await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.SUBMIT_ORDER, "dealer_order", str(order.id))
        await db.commit()
        show = bool(user.account.can_view_prices)
        return {"id": str(order.id), "order_no": order.order_no, "status": order.status, "currency": order.currency,
                "total": float(order.total) if show else None, "promotions": [], "duplicate": dup, "supplied_by": serving.name}
    offline_id = f"portal:{user.account.id}:{body.client_ref}"
    existing = (await db.execute(select(SalesOrder).where(SalesOrder.offline_id == offline_id))).scalar_one_or_none()
    if existing is not None:  # same submission again (double click, retry): the first order, never a second
        return {"id": str(existing.id), "order_no": existing.order_no, "status": existing.status.value, "duplicate": True}
    priced, method = await _priced(db, body, customer, dist)
    if dist is not None and method == "credit":   # M60.G10: a dealer's own credit purchase is checked against its limit when it orders
        from app.models.distribution import Distributor
        d = await db.get(Distributor, dist)
        if d is not None:
            await dealer_network.check_dealer_credit(db, d, sum((q * pr for _, q, pr in priced), Decimal("0")))
    so = SalesOrder(order_no=f"WEB-{date.today():%y%m%d}-{secrets.token_hex(5).upper()}", customer_id=customer.id,
                    order_date=date.today(), requested_delivery_date=body.requested_delivery_date,
                    status=SOStatus.DRAFT, currency=customer.currency, payment_method=PaymentMethod(method),
                    source=OrderSource.DISTRIBUTOR, distributor_id=dist, offline_id=offline_id,
                    offline_synced_at=datetime.now(timezone.utc),
                    notes=f"{'POVU CONNECT' if getattr(user, 'via_connect', False) else 'Portal'} order by {user.full_name} ({user.email})" + (f": {body.notes}" if body.notes else ""))
    inherit_commercial_scope(so, customer)
    db.add(so)
    try:
        await db.flush()
    except IntegrityError:  # a concurrent identical submission won
        await db.rollback()
        existing = (await db.execute(select(SalesOrder).where(SalesOrder.offline_id == offline_id))).scalar_one_or_none()
        if existing is None:
            raise HTTPException(409, "The order could not be saved; please submit it again.")
        return {"id": str(existing.id), "order_no": existing.order_no, "status": existing.status.value, "duplicate": True}
    so_lines = [SOLine(so_id=so.id, line_no=n, product_id=product.id, ordered_quantity=qty, unit=product.uom.value,
                       unit_price=price, cost_price=product.standard_cost, discount_pct=Decimal("0"))
                for n, (product, qty, price) in enumerate(priced, start=1)]
    db.add_all(so_lines)
    await db.flush()
    from app.services.shop_promotions import apply_to_order  # same list price for all; the shop's promotions on top

    promotions = await apply_to_order(db, so, customer)
    order_total = sum((l.ordered_quantity * l.unit_price * (1 - l.discount_pct) for l in so_lines), Decimal("0"))  # before commit expires the lines
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.SUBMIT_ORDER,
                            "sales_order", str(so.id))
    await db.commit()
    from app.services.notifications_service import notify_new_order
    await notify_new_order(db, so, customer.name, "portal")
    total = order_total
    return {"id": str(so.id), "order_no": so.order_no, "status": so.status.value, "currency": so.currency,
            "total": float(total) if user.account.can_view_prices else None,
            "promotions": promotions if user.account.can_view_prices else [], "duplicate": False}


@router.post("/assistant")
async def connect_assistant_room(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """M54.S01.T003: the person's POVU Assistant chat in POVU CONNECT (created with a welcome on first use)."""
    from app.services import connect_assistant, connect_directory as cd
    if not cd.configured():
        raise HTTPException(503, "POVU CONNECT is not set up yet.")
    return {"room_id": await connect_assistant.ensure_room(db, user)}


@router.get("/promotions")
async def my_promotions(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """The shop's own promotion table (prices stay the same list price for every shop)."""
    from app.services.shop_promotions import customer_promotions

    return await customer_promotions(db, await _customer(db, user))


@router.get("/payment-options")
async def get_payment_options(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    customer = await _customer(db, user)
    serving = await dealer_network.assigned_dealer(db, customer.id) if _distributor_id(user) is None else None
    if serving is not None:   # paid to the dealer's own M-Pesa number; no cash for dealer orders (owner decision 2026-12-16)
        from app.services import dealer_mpesa
        return {"allowed": ["mpesa"], "default": "mpesa", "prepaid": False, "terms_days": 0, "credit_limit": None, "pay_to": serving.name,
                "dealer_mpesa_ready": dealer_mpesa.ready(await dealer_mpesa.get_account(db, serving.id))}
    return payment_options(customer)


class PayIn(BaseModel):
    phone: Optional[str] = Field(default=None, max_length=30)   # the M-Pesa phone to prompt; blank = the shop's registered phone
    amount: Optional[int] = Field(default=None, ge=1, le=10_000_000)


async def _dealer_order_for_payment(db: AsyncSession, customer, order_id: uuid.UUID):
    from app.models.dealer_network import DealerOrder
    return (await db.execute(select(DealerOrder).where(DealerOrder.id == order_id, DealerOrder.customer_id == customer.id))).scalar_one_or_none()


async def _pay_dealer_order(db: AsyncSession, user: PortalUser, customer, order, body: Optional[PayIn]):
    from app.core.login_limiter import check_login_allowed, record_login_failure
    from app.models.distribution import Distributor
    from app.services import dealer_mpesa

    dist = await db.get(Distributor, order.distributor_id)
    await check_login_allowed(f"portal-pay:{user.id}")
    await record_login_failure(f"portal-pay:{user.id}")
    phone = (body.phone if body and body.phone else None) or customer.phone
    if not phone:
        raise HTTPException(422, "No phone number is registered for your account; please contact your sales representative.")
    pay = await dealer_mpesa.request_payment(db, dist, order, phone, body.amount if body else None, f"{user.full_name} ({user.email})")
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.SUBMIT_ORDER, "dealer_mpesa_payment", str(pay.id))
    await db.commit()
    return {"status": pay.status, "amount": float(pay.amount_requested), "phone_hint": "…" + pay.phone[-3:], "payment_id": str(pay.id),
            "pay_to": dist.name, "reference": pay.bill_ref}


@router.post("/orders/{order_id}/pay-mpesa", status_code=201)
async def pay_mpesa(order_id: uuid.UUID, body: Optional[PayIn] = None, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """Send an M-Pesa payment request (STK push) for the order's open amount to the account's registered phone."""
    from app.models.sales import Invoice, InvoiceStatus, PaymentMethod, SalesOrder, SOLine
    from app.services import mpesa_service

    if user.role_type not in ORDERING_ROLES | {PortalUserRole.FINANCE}:
        raise HTTPException(403, "Your portal role cannot make payments.")
    customer = await _customer(db, user)
    dealer_order = await _dealer_order_for_payment(db, customer, order_id)
    if dealer_order is not None:   # M60.G10b: an order of the retailer's dealer is paid into the dealer's own M-Pesa number
        return await _pay_dealer_order(db, user, customer, dealer_order, body)
    so = (await db.execute(select(SalesOrder).where(SalesOrder.id == order_id, SalesOrder.customer_id == customer.id)
                           .with_for_update())).scalar_one_or_none()
    if so is None:
        raise HTTPException(404, "Order not found")
    if so.status.value == "CANCELLED":
        raise HTTPException(422, "This order was cancelled.")
    if not customer.phone:
        raise HTTPException(422, "No phone number is registered for your account; please contact your sales representative.")
    from datetime import timedelta

    from app.core.login_limiter import check_login_allowed, record_login_failure
    from app.models.sales import MpesaTransaction, MpesaTxStatus

    await check_login_allowed(f"portal-pay:{user.id}")   # a few payment requests per user per window
    await record_login_failure(f"portal-pay:{user.id}")
    recent = (await db.execute(select(MpesaTransaction.id).where(
        MpesaTransaction.so_id == so.id, MpesaTransaction.status == MpesaTxStatus.PENDING,
        MpesaTransaction.created_at > datetime.now(timezone.utc) - timedelta(minutes=2)))).first()
    if recent:
        raise HTTPException(409, "A payment request was just sent to your phone; check it or try again in two minutes.")
    inv = (await db.execute(select(func.count(Invoice.id), func.coalesce(func.sum(Invoice.total_amount - Invoice.paid_amount), 0))
                            .where(Invoice.so_id == so.id,
                                   Invoice.status.notin_((InvoiceStatus.CANCELLED, InvoiceStatus.DRAFT))))).one()
    if inv[0]:   # invoiced: what is still open on the invoices (0 when they are paid)
        due = Decimal(inv[1])
    else:        # not invoiced yet (pay before delivery): the order value less M-Pesa already received
        value = Decimal((await db.execute(select(func.coalesce(func.sum(
            SOLine.ordered_quantity * SOLine.unit_price * (1 - SOLine.discount_pct) * (1 + SOLine.tax_rate)), 0))
            .where(SOLine.so_id == so.id))).scalar())
        received = Decimal((await db.execute(select(func.coalesce(func.sum(MpesaTransaction.amount), 0)).where(
            MpesaTransaction.so_id == so.id, MpesaTransaction.status == MpesaTxStatus.COMPLETED))).scalar())
        due = value - received
    due = due.quantize(Decimal("1"))
    if due <= 0:
        raise HTTPException(422, "Nothing is due on this order.")
    if so.payment_method.value != "mpesa":
        if "mpesa" not in payment_options(customer)["allowed"]:
            raise HTTPException(422, "M-Pesa is not available for your account.")
        so.payment_method = PaymentMethod.MPESA  # the shop chose to pay this order by M-Pesa
    tx = await mpesa_service.initiate_payment(db, so, customer.phone, due, None)
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.SUBMIT_ORDER,
                            "mpesa_payment", str(tx.id))
    await db.commit()
    return {"status": getattr(tx.status, "value", tx.status), "amount": float(due),
            "phone_hint": "…" + customer.phone[-3:]}


@router.get("/orders")
async def orders(status: Optional[str] = Query(None, max_length=20), page: int = Query(1, ge=1, le=500),
                 user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    customer = await _customer(db, user)
    rows = await svc.get_portal_orders(db, user.account, status=status, skip=(page - 1) * 50, limit=50)
    if _distributor_id(user) is None:   # M60.G10: orders routed to the dealer are listed with the company's own
        from app.models.dealer_network import DealerOrder
        dq = select(DealerOrder).where(DealerOrder.customer_id == customer.id)
        if status:
            dq = dq.where(DealerOrder.status == status.upper())
        mine = (await db.execute(dq.order_by(DealerOrder.order_date.desc(), DealerOrder.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars().all()
        if mine:
            rows = sorted([*rows, *[dealer_network.order_out(o, with_lines=False) for o in mine]],
                          key=lambda r: str(r["order_date"]), reverse=True)[:50]
    if not user.account.can_view_prices:
        for r in rows:
            r["total"] = None
    return rows


DEALER_STAGE = {"PENDING": "received", "ACCEPTED": "confirmed", "DELIVERED": "delivered", "REJECTED": "cancelled", "CANCELLED": "cancelled"}


async def _dealer_order_payments(db: AsyncSession, order_id: uuid.UUID) -> list[dict]:
    """The M-Pesa pushes and receipts of a dealer order, newest first (a pending one means: check your phone)."""
    from app.models.dealer_mpesa import DealerMpesaPayment
    from app.services import dealer_mpesa
    rows = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.order_id == order_id)
                             .order_by(DealerMpesaPayment.created_at.desc()).limit(20))).scalars().all()
    return [dealer_mpesa.payment_out(p) for p in rows]


async def _dealer_order_detail(db: AsyncSession, customer, order_id: uuid.UUID, show_prices: bool) -> Optional[dict]:
    """An order the retailer's dealer handles, shaped like a company order so CONNECT shows it the same way (no invoice, no van)."""
    from app.models.dealer_network import DealerOrder
    from app.models.distribution import Distributor

    o = (await db.execute(select(DealerOrder).where(DealerOrder.id == order_id, DealerOrder.customer_id == customer.id))).scalar_one_or_none()
    if o is None:
        return None
    await db.refresh(o, ["lines"])
    out = dealer_network.order_out(o, await dealer_network.product_names(db, [l.product_id for l in o.lines]), show_prices=show_prices)
    out["supplied_by"] = (await db.get(Distributor, o.distributor_id)).name
    out["tracking"] = {"stage": DEALER_STAGE[o.status], "stages": ["received", "confirmed", "delivered"], "eta_date": o.requested_delivery_date.isoformat(),
                       "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None, "eta": None, "stops_before": None}
    out["invoices"] = []
    out["payments"] = await _dealer_order_payments(db, o.id)
    return out


@router.get("/orders/{order_id}")
async def order_detail(order_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user),
                       db: AsyncSession = Depends(get_db)):
    from app.models.master import Product

    customer = await _customer(db, user)
    order = await svc.get_portal_order_detail(db, user.account, str(order_id))
    if not order:
        dealer_order = await _dealer_order_detail(db, customer, order_id, bool(user.account.can_view_prices))
        if dealer_order:
            return dealer_order
        raise HTTPException(404, "Order not found")
    from app.models.sales import SalesOrder
    from app.services.delivery_eta import order_tracking
    order["tracking"] = await order_tracking(db, await db.get(SalesOrder, order_id))  # scoped above: the caller's own order
    ids = [uuid.UUID(l["product_id"]) for l in order["lines"]]
    names = {str(p.id): (p.name, p.sku) for p in (await db.execute(select(Product).where(Product.id.in_(ids)))).scalars()} if ids else {}
    for l in order["lines"]:
        l["product_name"], l["sku"] = names.get(l["product_id"], ("?", "?"))
        if not user.account.can_view_prices:
            l["unit_price"] = None
    if not user.account.can_view_prices:
        order["total"] = None
        for i in order["invoices"]:
            i["total_amount"] = None
    return order


@router.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """M54.S02.T001: the partner withdraws their own order while staff have not confirmed it yet (DRAFT); after that it is the sales
    team's call (stock may be reserved), so 409 tells them to ask. Same ERP cancel as staff use."""
    from app.models.sales import SalesOrder, SOStatus
    from app.services.sales_service import cancel_so

    if user.role_type not in ORDERING_ROLES:
        raise HTTPException(403, "Your portal role cannot change orders.")
    customer = await _customer(db, user)
    if not await svc.get_portal_order_detail(db, user.account, str(order_id)):
        o = await dealer_network.cancel_by_retailer(db, customer.id, order_id)   # 404 when it is not this retailer's dealer order
        await db.commit()
        return {"id": str(o.id), "order_no": o.order_no, "status": o.status}
    so = (await db.execute(select(SalesOrder).where(SalesOrder.id == order_id).with_for_update()
                           .execution_options(populate_existing=True))).scalar_one()   # staff may be confirming it right now
    if so.status == SOStatus.CANCELLED:
        return {"id": str(so.id), "order_no": so.order_no, "status": so.status.value}   # retry: already done
    if so.status != SOStatus.DRAFT:
        raise HTTPException(409, "This order is already confirmed. Please ask your sales contact to change or cancel it.")
    so = await cancel_so(db, so)
    so.notes = ((so.notes or "") + f"\nCancelled by {user.full_name} ({user.email}) in {'POVU CONNECT' if getattr(user, 'via_connect', False) else 'the portal'}.")
    await svc._log_activity(db, str(user.id), str(user.portal_account_id), PortalActivityType.OTHER, "sales_order", str(so.id), "order_cancelled")
    await db.commit()
    return {"id": str(so.id), "order_no": so.order_no, "status": so.status.value}


@router.get("/invoices")
async def invoices(page: int = Query(1, ge=1, le=500), user: PortalUser = Depends(ext.get_portal_user),
                   db: AsyncSession = Depends(get_db)):
    await _customer(db, user)
    return await svc.get_portal_invoices(db, user.account, skip=(page - 1) * 50, limit=50)


@router.post("/invoices/{invoice_id}/pay-link")
async def invoice_pay_link(invoice_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """Billing portal (M45.S01.T014): a fresh payment link for one of the customer's own open invoices."""
    from app.core.config import settings
    from app.models.sales import Invoice
    from app.services import payment_link_service as pls
    customer = await _customer(db, user)
    inv = await db.get(Invoice, invoice_id)
    if inv is None or inv.customer_id != customer.id:
        raise HTTPException(404, "Invoice not found")
    try:
        link, token = await pls.create(db, inv.id, None, 7, True)
    except pls.LinkError as e:
        raise HTTPException(e.status, str(e))
    await db.commit()
    return {"url": f"{settings.PUBLIC_APP_URL.rstrip('/')}/pay/{token}", "expires_at": link.expires_at.isoformat()}


@router.get("/statement")
async def statement(from_date: Optional[date] = None, to_date: Optional[date] = None,
                    user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    await _customer(db, user)
    return await svc.get_portal_statement(db, user.account, from_date=from_date, to_date=to_date)


@router.get("/field-receipts")
async def field_receipts(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """Payments the customer handed to our field staff (last 90 days), with the receipt code the rep's phone showed them.
    A code the customer was given that is missing here a day later is a payment to report (owner 2026-12-13)."""
    from app.api.v1.endpoints.field_app import receipt_code
    from app.models.field_ops import CashCollection
    from app.models.sales import Invoice
    customer = await _customer(db, user)
    rows = (await db.execute(select(CashCollection, Invoice.invoice_no).outerjoin(Invoice, Invoice.id == CashCollection.invoice_id)
                             .where(CashCollection.customer_id == customer.id,
                                    CashCollection.collection_date >= date.today() - timedelta(days=90))
                             .order_by(CashCollection.collection_date.desc(), CashCollection.created_at.desc()).limit(200))).all()
    return [{"date": str(c.collection_date), "receipt_code": receipt_code(c.client_ref), "collection_no": c.collection_no,
             "invoice_no": inv_no, "method": c.method, "amount": float(c.amount), "currency": c.currency,
             # a cancelled one stays visible: the customer must see when a payment they handed over was taken back out
             "status": "CONFIRMED" if c.status in ("CONFIRMED", "RECONCILED") else c.status if c.status in ("BOUNCED", "CANCELLED")
             else "RECEIVED"}
            for c, inv_no in rows]


@router.get("/shipments")
async def shipments(page: int = Query(1, ge=1, le=500), user: PortalUser = Depends(ext.get_portal_user),
                    db: AsyncSession = Depends(get_db)):
    await _customer(db, user)
    return await svc.get_portal_shipments(db, user.account, skip=(page - 1) * 50, limit=50)


@router.get("/claims")
async def claims(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    rows = await svc.get_claims(db, str(user.portal_account_id))
    return [{"id": str(c.id), "claim_no": c.claim_no, "claim_type": c.claim_type.value, "status": c.status.value,
             "reason": c.reason, "linked_order_id": c.linked_order_id, "resolution_notes": c.resolution_notes,
             "created_at": c.created_at.isoformat() if c.created_at else None} for c in rows]


@router.post("/claims", status_code=201)
async def submit_claim(body: PortalClaimCreate, user: PortalUser = Depends(ext.get_portal_user),
                       db: AsyncSession = Depends(get_db)):
    if user.role_type not in CLAIM_ROLES:
        raise HTTPException(403, "Your portal role cannot submit claims.")
    if body.linked_order_id:  # only the account's own orders can be referenced
        try:
            ok = await svc.get_portal_order_detail(db, user.account, str(uuid.UUID(body.linked_order_id)))
        except ValueError:
            ok = None
        if not ok:
            raise HTTPException(422, "The order is not one of your orders.")
    c = await svc.create_claim(db, str(user.portal_account_id), str(user.id), body)
    return {"id": str(c.id), "claim_no": c.claim_no, "status": c.status.value}


# ── support tickets (helpdesk) ────────────────────────────────────────────────

class TicketIn(BaseModel):
    category: str = Field(pattern=r"^(QUALITY|DELIVERY|BILLING|PRODUCT|OTHER)$")
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=4000)


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


async def _my_ticket(db: AsyncSession, user: PortalUser, ticket_id: uuid.UUID):
    from sqlalchemy.orm import selectinload

    from app.models.helpdesk import HelpdeskTicket

    customer = await _customer(db, user)
    t = (await db.execute(select(HelpdeskTicket).options(selectinload(HelpdeskTicket.comments))
                          .where(HelpdeskTicket.id == ticket_id, HelpdeskTicket.customer_id == customer.id))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Ticket not found")
    return t


def _ticket_out(t, with_thread: bool = False) -> dict:
    out = {"id": str(t.id), "ticket_no": t.ticket_no, "category": t.category.value, "status": t.status.value,
           "subject": t.subject, "created_at": t.created_at.isoformat() if t.created_at else None,
           "resolution_notes": t.resolution_notes, "rating": t.customer_satisfaction}
    if with_thread:  # internal staff notes are never shown to the customer
        out["description"] = t.description if t.source.value == "PORTAL" else None  # staff-entered text stays internal
        out["thread"] = [{"body": c.body, "from_us": c.created_by_id is not None,
                          "at": c.created_at.isoformat() if c.created_at else None} for c in t.comments if not c.is_internal]
    return out


@router.get("/tickets")
async def tickets(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.helpdesk import HelpdeskTicket

    customer = await _customer(db, user)
    rows = (await db.execute(select(HelpdeskTicket).where(HelpdeskTicket.customer_id == customer.id)
                             .order_by(HelpdeskTicket.created_at.desc()).limit(100))).scalars().all()
    return [_ticket_out(t) for t in rows]


@router.get("/tickets/{ticket_id}")
async def ticket(ticket_id: uuid.UUID, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.helpdesk import TicketAttachment
    from app.services import ticket_attachment_service as files

    t = await _my_ticket(db, user, ticket_id)
    out = _ticket_out(t, with_thread=True)
    rows = (await db.execute(select(TicketAttachment).where(
        TicketAttachment.ticket_id == t.id, TicketAttachment.customer_visible.is_(True))
        .order_by(TicketAttachment.created_at))).scalars().all()
    out["attachments"] = [{k: v for k, v in files.out(a).items() if k != "customer_visible"} for a in rows]
    return out


@router.post("/tickets/{ticket_id}/attachments", status_code=201)
async def add_ticket_file(ticket_id: uuid.UUID, file: UploadFile = File(...),
                          user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    """Attach a photo or document (PDF, PNG, JPG, TXT, CSV, DOCX, XLSX; max 10 MB, 10 per ticket); scanned for malware."""
    from app.models.helpdesk import TicketStatus
    from app.services import ticket_attachment_service as files

    t = await _my_ticket(db, user, ticket_id)
    if t.status == TicketStatus.CLOSED:
        raise HTTPException(409, "This ticket is closed; open a new one.")
    att = await files.add(db, t.id, file, from_customer=True, portal_user_id=user.id)
    await db.commit()
    return files.out(att)


@router.get("/tickets/{ticket_id}/attachments/{attachment_id}")
async def get_ticket_file(ticket_id: uuid.UUID, attachment_id: uuid.UUID,
                          user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.helpdesk import TicketAttachment
    from app.services import ticket_attachment_service as files

    t = await _my_ticket(db, user, ticket_id)  # the customer's own ticket only
    a = (await db.execute(select(TicketAttachment).where(
        TicketAttachment.id == attachment_id, TicketAttachment.ticket_id == t.id,
        TicketAttachment.customer_visible.is_(True)))).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, "File not found")
    return files.download(a)


@router.post("/tickets", status_code=201)
async def open_ticket(body: TicketIn, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from datetime import timedelta

    from sqlalchemy import func

    from app.models.helpdesk import SLA_DEFAULTS, HelpdeskTicket, TicketCategory, TicketPriority, TicketSource, TicketStatus

    customer = await _customer(db, user)
    recent = (await db.execute(select(func.count()).select_from(HelpdeskTicket).where(
        HelpdeskTicket.customer_id == customer.id, HelpdeskTicket.source == TicketSource.PORTAL,
        HelpdeskTicket.created_at >= datetime.now(timezone.utc) - timedelta(days=1)))).scalar_one()
    if recent >= 20:
        raise HTTPException(429, "Too many tickets today; please add to an existing ticket.")
    t = HelpdeskTicket(ticket_no=f"TKT-{date.today():%Y%m%d}-P{secrets.token_hex(3).upper()}", customer_id=customer.id,
                       category=TicketCategory(body.category), priority=TicketPriority.MEDIUM, status=TicketStatus.OPEN,
                       source=TicketSource.PORTAL, subject=body.subject,
                       description=f"{body.description}\n\n— {user.full_name} ({user.email}) via partner portal",
                       sla_hours=SLA_DEFAULTS[TicketPriority.MEDIUM])
    db.add(t)
    from app.services import service_desk_service as sd   # M45.S01.T019 routing + conditional SLA
    await sd.on_created(db, t)
    await db.commit()
    return {"id": str(t.id), "ticket_no": t.ticket_no, "status": t.status.value}


@router.post("/tickets/{ticket_id}/reply", status_code=201)
async def reply(ticket_id: uuid.UUID, body: ReplyIn, user: PortalUser = Depends(ext.get_portal_user),
                db: AsyncSession = Depends(get_db)):
    from app.models.helpdesk import TicketComment, TicketStatus

    t = await _my_ticket(db, user, ticket_id)
    if t.status == TicketStatus.CLOSED:
        raise HTTPException(409, "This ticket is closed; open a new one.")
    # created_by_id stays empty: a customer message (staff replies carry the staff user)
    db.add(TicketComment(ticket_id=t.id, body=f"{body.body}\n\n— {user.full_name}", is_internal=False))
    if t.status == TicketStatus.RESOLVED:
        t.status = TicketStatus.IN_PROGRESS  # the customer says it is not solved yet
    await db.commit()
    return {"status": t.status.value}


class RateIn(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: Optional[str] = Field(default=None, max_length=2000)


@router.post("/tickets/{ticket_id}/rate")
async def rate_ticket(ticket_id: uuid.UUID, body: RateIn, user: PortalUser = Depends(ext.get_portal_user),
                      db: AsyncSession = Depends(get_db)):
    """Ticket → resolution → the customer's rating (1–5), once, after we resolved it (M40.S02.T001)."""
    from app.models.helpdesk import TicketComment, TicketStatus

    t = await _my_ticket(db, user, ticket_id)
    if t.status not in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        raise HTTPException(409, "You can rate a ticket once it is resolved.")
    if t.customer_satisfaction is not None:
        raise HTTPException(409, "You already rated this ticket.")
    t.customer_satisfaction = body.score
    if body.comment and body.comment.strip():
        db.add(TicketComment(ticket_id=t.id, body=f"Rating {body.score}/5: {body.comment.strip()}\n\n— {user.full_name}",
                             is_internal=False))
    await db.commit()
    return {"rating": t.customer_satisfaction}


# ── feedback (NPS) and loyalty (M40.S01.T001) ────────────────────────────────

class FeedbackIn(BaseModel):
    survey_id: uuid.UUID
    so_id: Optional[uuid.UUID] = None
    score: int = Field(ge=0, le=10)
    comment: Optional[str] = Field(default=None, max_length=2000)


@router.get("/feedback")
async def feedback_open(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.services import customer_feedback_service as fb
    customer = await _customer(db, user)
    return await fb.open_surveys(db, customer.id)


@router.post("/feedback", status_code=201)
async def feedback_answer(body: FeedbackIn, user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.services import customer_feedback_service as fb
    customer = await _customer(db, user)
    try:
        await fb.answer(db, customer.id, body.survey_id, body.so_id, body.score, body.comment, "portal")
    except fb.FeedbackError as e:
        raise HTTPException(e.status, e.detail)
    await db.commit()
    return {"detail": "Thank you for your feedback."}


@router.get("/loyalty")
async def loyalty(user: PortalUser = Depends(ext.get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.services import customer_feedback_service as fb
    customer = await _customer(db, user)
    return await fb.loyalty_summary(db, customer.id)
