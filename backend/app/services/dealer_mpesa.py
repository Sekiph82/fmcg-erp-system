"""M60.G10b dealer M-Pesa (owner decision 2026-12-16): the dealer is paid through its own M-Pesa number, not cash on delivery.

* A dealer (distributor or sub-dealer) has one receiving account: Buy Goods till or Paybill, its own Daraja credentials (encrypted with
  the provider-credentials key, never returned, never logged) and a secret callback address.
* A retailer's order is paid by an STK push to the dealer's shortcode (sent by the retailer in CONNECT or requested by the dealer), or
  by the retailer paying the till / Paybill by hand with the order's pay code (C2B). Both end in one receipt ledger,
  dealer_mpesa_payments, idempotent on the M-Pesa receipt number.
* A payment for another amount is applied as it came: less is PARTIAL, more is OVERPAID (the excess waits in the review queue). A receipt
  nobody can be found for is UNMATCHED and also waits in the review queue.
* The dealer pays the company by Paybill with its dealer code as the account; the company's C2B confirmation is matched to that dealer
  and booked as a pending cash collection on its oldest open invoices (finance confirms, as for every M-Pesa collection).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.provider_http import provider_client
from app.models.dealer_mpesa import DealerMpesaAccount, DealerMpesaPayment
from app.models.dealer_network import DealerOrder, DealerRetailerAssignment
from app.models.distribution import Distributor
from app.services import dealer_network as dn

log = logging.getLogger(__name__)
ZERO = Decimal("0")
TOL = Decimal("0.005")
PAYABLE = ("PENDING", "ACCEPTED", "DELIVERED")           # a receipt may be booked on these (money moved); a push is sent for the last two
PUSHABLE = ("ACCEPTED", "DELIVERED")
SECRET_FIELDS = ("consumer_key", "consumer_secret", "passkey")
STK_RESULT = {1032: "CANCELLED", 1037: "TIMEOUT"}
ACK = {"ResultCode": 0, "ResultDesc": "Accepted"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def norm_ref(value) -> str:
    """What a payer typed as the account, compared loosely: no spaces, dashes or case."""
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def phone254(raw: str) -> str:
    d = re.sub(r"\D", "", raw or "")
    if re.fullmatch(r"0[17]\d{8}", d):
        d = "254" + d[1:]
    elif re.fullmatch(r"[17]\d{8}", d):
        d = "254" + d
    return d


def valid_phone(p: str) -> bool:
    return bool(re.fullmatch(r"254[17]\d{8}", p))


# ── the account (own number, encrypted credentials) ──────────────────────────

def _seal(values: dict) -> str:
    from app.services.provider_credentials import _cipher
    return _cipher().encrypt(json.dumps(values).encode()).decode()


def _creds(acct: DealerMpesaAccount) -> dict:
    from app.services.provider_credentials import _cipher
    if not acct.credentials_enc:
        return {}
    try:
        return json.loads(_cipher().decrypt(acct.credentials_enc.encode()).decode())
    except (InvalidToken, ValueError):
        log.error("dealer M-Pesa credentials of account %s cannot be decrypted (SECRET_KEY changed?)", acct.id)
        return {}


def ready(acct: Optional[DealerMpesaAccount]) -> bool:
    if acct is None or not acct.is_active:
        return False
    c = _creds(acct)
    return all(c.get(f) for f in SECRET_FIELDS)


async def get_account(db: AsyncSession, dist_id: uuid.UUID) -> Optional[DealerMpesaAccount]:
    return (await db.execute(select(DealerMpesaAccount).where(DealerMpesaAccount.distributor_id == dist_id))).scalar_one_or_none()


async def account_by_token(db: AsyncSession, token: str) -> Optional[DealerMpesaAccount]:
    if not token or len(token) > 200:
        return None
    return (await db.execute(select(DealerMpesaAccount).where(DealerMpesaAccount.callback_token_hash == _hash(token)))).scalar_one_or_none()


def _public_base() -> str:
    return settings.PUBLIC_API_URL.rstrip("/") + "/api/v1/dealer-self/mpesa"


def account_out(acct: Optional[DealerMpesaAccount], dist: Optional[Distributor] = None) -> dict:
    """Never the secrets: only whether each one is set. The callback addresses carry the account's token, so only a dealer manager / staff sees them."""
    company = {"shortcode": settings.MPESA_SHORTCODE or None, "account": dist.code if dist else None}
    if acct is None:
        return {"configured": False, "ready": False, "company_paybill": company}
    c = _creds(acct)
    token = c.get("callback_token")
    base = _public_base()
    return {"configured": True, "ready": ready(acct), "kind": acct.kind, "shortcode": acct.shortcode, "till_number": acct.till_number,
            "account_rule": acct.account_rule, "environment": acct.environment, "is_active": acct.is_active,
            "credentials": {f: bool(c.get(f)) for f in SECRET_FIELDS},
            "c2b_registered_at": acct.c2b_registered_at.isoformat() if acct.c2b_registered_at else None,
            "urls": {"stk_callback": f"{base}/stk-callback/{token}", "c2b_validation": f"{base}/c2b/{token}/validation",
                     "c2b_confirmation": f"{base}/c2b/{token}/confirmation"} if token else None,
            "company_paybill": company}


async def save_account(db: AsyncSession, dist: Distributor, *, kind: str, shortcode: str, till_number: Optional[str], account_rule: str,
                       environment: str, consumer_key: Optional[str], consumer_secret: Optional[str], passkey: Optional[str],
                       is_active: bool, rotate_token: bool = False) -> DealerMpesaAccount:
    """Create or change the dealer's receiving account. A blank secret keeps the stored one; a new token invalidates the old callback addresses."""
    if kind not in ("till", "paybill") or account_rule not in ("order_code", "retailer_code") or environment not in ("sandbox", "production"):
        raise HTTPException(422, "Check the account type, the account rule and the environment.")
    shortcode = (shortcode or "").strip()
    till_number = (till_number or "").strip() or None
    if not re.fullmatch(r"\d{5,8}", shortcode) or (till_number and not re.fullmatch(r"\d{5,8}", till_number)):
        raise HTTPException(422, "The Paybill, till or store number must be 5 to 8 digits.")
    if shortcode == (settings.MPESA_SHORTCODE or "").strip():
        raise HTTPException(409, "That number is the company's own Paybill; a dealer needs its own number.")
    clash = (await db.execute(select(DealerMpesaAccount.id).where(DealerMpesaAccount.shortcode == shortcode, DealerMpesaAccount.distributor_id != dist.id))).first()
    if clash:
        raise HTTPException(409, "Another dealer already uses this M-Pesa number.")
    for v in (consumer_key, consumer_secret, passkey):
        if v and (len(v) > 500 or "\n" in v or "\r" in v):
            raise HTTPException(422, "A credential value is not valid.")
    acct = await get_account(db, dist.id)
    c = _creds(acct) if acct is not None else {}
    for f, v in (("consumer_key", consumer_key), ("consumer_secret", consumer_secret), ("passkey", passkey)):
        if v and v.strip():
            c[f] = v.strip()
    if acct is None or rotate_token or not c.get("callback_token"):
        c["callback_token"] = secrets.token_urlsafe(32)
    if acct is None:
        acct = DealerMpesaAccount(distributor_id=dist.id, callback_token_hash=_hash(c["callback_token"]))
        db.add(acct)
    acct.callback_token_hash = _hash(c["callback_token"])
    acct.kind, acct.shortcode, acct.till_number, acct.account_rule = kind, shortcode, till_number, account_rule
    if acct.environment != environment or rotate_token:
        acct.c2b_registered_at = None
    acct.environment, acct.is_active = environment, is_active
    acct.credentials_enc = _seal(c)
    await db.flush()
    return acct


# ── Daraja, with the dealer's own credentials ────────────────────────────────

def _base_url(env: str) -> str:
    if settings.MPESA_BASE_URL_OVERRIDE:
        return settings.MPESA_BASE_URL_OVERRIDE.rstrip("/")
    return "https://api.safaricom.co.ke" if env == "production" else "https://sandbox.safaricom.co.ke"


async def _bearer(acct: DealerMpesaAccount, c: dict) -> str:
    basic = base64.b64encode(f"{c['consumer_key']}:{c['consumer_secret']}".encode()).decode()
    try:
        async with provider_client(timeout=15.0) as client:
            resp = await client.get(f"{_base_url(acct.environment)}/oauth/v1/generate?grant_type=client_credentials",
                                    headers={"Authorization": f"Basic {basic}"})
        resp.raise_for_status()
        return resp.json()["access_token"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("dealer M-Pesa token request failed for account %s: %s", acct.id, type(exc).__name__)
        raise HTTPException(502, "M-Pesa could not be reached; no payment request was sent.")


def _password(acct: DealerMpesaAccount, c: dict) -> tuple[str, str]:
    ts = _now().strftime("%Y%m%d%H%M%S")
    return base64.b64encode(f"{acct.shortcode}{c['passkey']}{ts}".encode()).decode(), ts


async def _post(acct: DealerMpesaAccount, c: dict, path: str, payload: dict, timeout: float = 30.0) -> httpx.Response:
    token = await _bearer(acct, c)
    async with provider_client(timeout=timeout) as client:
        return await client.post(f"{_base_url(acct.environment)}{path}", json=payload, headers={"Authorization": f"Bearer {token}"})


async def register_c2b_urls(db: AsyncSession, dist: Distributor) -> dict:
    """Tell Daraja where to send this dealer's C2B validation and confirmation (done once per number, and again after the token is rotated)."""
    acct = await get_account(db, dist.id)
    if not ready(acct):
        raise HTTPException(409, "Set up the dealer's M-Pesa number and credentials first.")
    c = _creds(acct)
    base = _public_base()
    body = {"ShortCode": acct.shortcode, "ResponseType": "Completed", "ConfirmationURL": f"{base}/c2b/{c['callback_token']}/confirmation",
            "ValidationURL": f"{base}/c2b/{c['callback_token']}/validation"}
    try:
        resp = await _post(acct, c, "/mpesa/c2b/v2/registerurl", body, 20.0)
    except httpx.HTTPError:
        raise HTTPException(502, "M-Pesa could not be reached; no payment request was sent.")
    if resp.status_code >= 400 or str(resp.json().get("ResponseCode", "0")) not in ("0", "00000000"):
        raise HTTPException(502, "M-Pesa did not accept the payment notification addresses.")
    acct.c2b_registered_at = _now()
    await db.flush()
    return account_out(acct, dist)


# ── amounts and orders ───────────────────────────────────────────────────────

def due_of(order: DealerOrder) -> Decimal:
    return max(Decimal(order.total or 0) - Decimal(order.paid_amount or 0), ZERO)


async def _lock_order(db: AsyncSession, order_id: uuid.UUID) -> Optional[DealerOrder]:
    return (await db.execute(select(DealerOrder).where(DealerOrder.id == order_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()


def _review(pay: DealerMpesaPayment, note: str) -> None:
    pay.review_status, pay.review_note = "OPEN", note[:300]


def _apply(pay: DealerMpesaPayment, order: DealerOrder, amount: Decimal) -> None:
    """Book `amount` of a receipt on an order exactly as it came: less than due is PARTIAL, more is OVERPAID (the excess is reviewed)."""
    due = due_of(order)
    order.paid_amount = Decimal(order.paid_amount or 0) + amount
    dn.refresh_payment_status(order)
    pay.order_id, pay.customer_id, pay.distributor_id = order.id, order.customer_id, order.distributor_id
    pay.applied_amount = Decimal(pay.applied_amount or 0) + amount
    allocs = json.loads(pay.allocations or "[]")
    allocs.append({"order_no": order.order_no, "amount": str(amount)})
    pay.allocations = json.dumps(allocs)
    if amount > due + TOL:
        pay.match_status = "OVERPAID"
        _review(pay, f"Paid {amount} but only {due} was due on {order.order_no}.")
    elif amount < due - TOL:
        pay.match_status = "PARTIAL"
    else:
        pay.match_status = "MATCHED"


async def _open_orders(db: AsyncSession, dist_id: uuid.UUID, customer_id: uuid.UUID) -> list[DealerOrder]:
    rows = (await db.execute(select(DealerOrder).where(DealerOrder.distributor_id == dist_id, DealerOrder.customer_id == customer_id,
                                                       DealerOrder.status.in_(PAYABLE)).order_by(DealerOrder.created_at).with_for_update()
                            .execution_options(populate_existing=True))).scalars().all()
    return [o for o in rows if due_of(o) > 0]


async def _book(db: AsyncSession, pay: DealerMpesaPayment, order: DealerOrder, amount: Decimal) -> None:
    if order.status not in PAYABLE:
        pay.distributor_id, pay.order_id, pay.customer_id = order.distributor_id, order.id, order.customer_id
        pay.match_status = "UNMATCHED"
        _review(pay, f"{order.order_no} is {order.status.lower()}; the payment needs a refund or another order.")
        return
    _apply(pay, order, amount)


async def _allocate_fifo(db: AsyncSession, pay: DealerMpesaPayment, dist_id: uuid.UUID, customer_id: uuid.UUID, amount: Decimal, note: str) -> None:
    orders = await _open_orders(db, dist_id, customer_id)
    left = amount
    for o in orders:
        take = min(due_of(o), left)
        _apply(pay, o, take)
        left -= take
        if left <= 0:
            break
    pay.distributor_id, pay.customer_id = dist_id, customer_id
    if not orders:
        pay.match_status = "UNMATCHED"
        _review(pay, f"{note}: no open order to pay.")
    elif left > 0:
        pay.match_status = "OVERPAID"
        _review(pay, f"{note}: {left} more than the open orders.")


# ── STK push (the dealer's own shortcode) ────────────────────────────────────

async def request_payment(db: AsyncSession, dist: Distributor, order: DealerOrder, phone: str, amount: Optional[int], by: str) -> DealerMpesaPayment:
    """Send the retailer an M-Pesa prompt for what is open on this dealer order, paid into the dealer's own number."""
    acct = await get_account(db, dist.id)
    if not ready(acct):
        raise HTTPException(409, "This dealer has not set up M-Pesa yet.")
    phone = phone254(phone)
    if not valid_phone(phone):
        raise HTTPException(422, "Enter a Kenyan mobile number such as 0712 345 678.")
    order = await _lock_order(db, order.id)
    if order.distributor_id != dist.id:
        raise HTTPException(404, "Order not found.")
    if order.status not in PUSHABLE:
        raise HTTPException(409, "The dealer must accept the order before it can be paid.")
    due = due_of(order)
    whole = int(due.to_integral_value(rounding="ROUND_CEILING"))
    if whole <= 0:
        raise HTTPException(422, "Nothing is due on this order.")
    amount = whole if amount is None else int(amount)
    if amount < 1 or amount > whole:
        raise HTTPException(422, f"Enter an amount between 1 and {whole}.")
    recent = (await db.execute(select(DealerMpesaPayment.id).where(
        DealerMpesaPayment.order_id == order.id, DealerMpesaPayment.channel == "stk", DealerMpesaPayment.status == "PENDING",
        DealerMpesaPayment.created_at > _now() - timedelta(minutes=2)))).first()
    if recent:
        raise HTTPException(409, "A payment request was just sent to the phone; check it or try again in two minutes.")
    c = _creds(acct)
    reference = order.pay_code or order.order_no
    if acct.account_rule == "retailer_code":
        from app.models.sales import Customer
        reference = (await db.get(Customer, order.customer_id)).code
    pay = DealerMpesaPayment(distributor_id=dist.id, direction="in", channel="stk", order_id=order.id, customer_id=order.customer_id, phone=phone,
                             amount_requested=Decimal(amount), status="PENDING", match_status="NONE", bill_ref=reference[:12], created_by=by[:200])
    db.add(pay)
    await db.flush()
    await db.commit()   # no open transaction or row lock across the Daraja call
    password, ts = _password(acct, c)
    till = acct.kind == "till"
    payload = {"BusinessShortCode": acct.shortcode, "Password": password, "Timestamp": ts,
               "TransactionType": "CustomerBuyGoodsOnline" if till else "CustomerPayBillOnline", "Amount": amount, "PartyA": phone,
               "PartyB": (acct.till_number or acct.shortcode) if till else acct.shortcode, "PhoneNumber": phone,
               "CallBackURL": f"{_public_base()}/stk-callback/{c['callback_token']}", "AccountReference": reference[:12], "TransactionDesc": "Order payment"}
    try:
        resp = await _post(acct, c, "/mpesa/stkpush/v1/processrequest", payload)
        body = resp.json() if resp.content else {}
    except HTTPException as exc:
        await _fail(db, pay.id, "token", exc.status_code)
        raise
    except (httpx.HTTPError, ValueError) as exc:
        await _fail(db, pay.id, type(exc).__name__, 504)
        raise HTTPException(504, "M-Pesa could not be reached; no payment request was sent.")
    if resp.status_code >= 400 or str(body.get("ResponseCode", "")) != "0" or not body.get("CheckoutRequestID"):
        await _fail(db, pay.id, str(body.get("errorMessage") or body.get("ResponseDescription") or resp.status_code)[:250], 502)
        raise HTTPException(502, "M-Pesa did not accept the payment request.")
    pay = await db.get(DealerMpesaPayment, pay.id)
    pay.checkout_request_id, pay.merchant_request_id = body["CheckoutRequestID"], body.get("MerchantRequestID")
    await db.flush()
    return pay


async def _fail(db: AsyncSession, pay_id: uuid.UUID, why: str, _status: int) -> None:
    pay = await db.get(DealerMpesaPayment, pay_id)
    if pay is not None:
        pay.status, pay.result_desc = "FAILED", f"Push not sent: {why}"[:300]
        await db.commit()


def _items(cb: dict) -> dict:
    return {i.get("Name"): i.get("Value") for i in (cb.get("CallbackMetadata") or {}).get("Item", []) if isinstance(i, dict)}


async def _by_receipt(db: AsyncSession, receipt: str, exclude: Optional[uuid.UUID] = None) -> Optional[DealerMpesaPayment]:
    q = select(DealerMpesaPayment).where(DealerMpesaPayment.receipt_number == receipt)
    if exclude is not None:
        q = q.where(DealerMpesaPayment.id != exclude)
    return (await db.execute(q.with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()


async def handle_stk_callback(db: AsyncSession, acct: DealerMpesaAccount, payload: dict) -> dict:
    """Daraja's answer to a push. Replays, other dealers' pushes and unknown pushes change nothing twice; a success always keeps its receipt."""
    try:
        cb = payload["Body"]["stkCallback"]
        checkout, code = str(cb["CheckoutRequestID"]), int(cb["ResultCode"])
    except (KeyError, TypeError, ValueError):
        return ACK
    desc = str(cb.get("ResultDesc") or "")[:300]
    pay = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.checkout_request_id == checkout)
                            .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if pay is not None and pay.distributor_id != acct.distributor_id:
        return ACK                       # a push of another dealer, sent to this dealer's address: never touch it
    items = _items(cb) if code == 0 else {}
    receipt = str(items.get("MpesaReceiptNumber") or "")[:30] or None
    paid = None
    try:
        paid = Decimal(str(items["Amount"])) if "Amount" in items else None
    except ArithmeticError:
        paid = None
    if pay is None:
        if code == 0 and receipt and paid:
            await _record_unmatched(db, acct, receipt, paid, str(items.get("PhoneNumber") or "") or None, "stk",
                                    "A successful push this system does not know.")
        return ACK
    if pay.status == "SUCCESS":
        if receipt and not pay.receipt_number and not await _by_receipt(db, receipt, pay.id):
            pay.receipt_number = receipt
        return ACK                       # replay
    pay.result_code, pay.result_desc = code, desc
    if code != 0:
        pay.status = STK_RESULT.get(code, "FAILED")
        return ACK
    if paid is None or paid <= 0:
        pay.status, pay.result_desc = "FAILED", "The success answer carried no amount."
        return ACK
    pay.status, pay.amount_paid, pay.paid_at = "SUCCESS", paid, _now()
    pay.phone = str(items.get("PhoneNumber") or pay.phone or "")[:30] or None
    other = await _by_receipt(db, receipt, pay.id) if receipt else None
    if other is not None:                # the C2B confirmation of this same payment arrived first
        if other.review_status == "OPEN" and other.match_status == "UNMATCHED" and pay.order_id:
            order = await _lock_order(db, pay.order_id)
            other.review_status, other.review_note = "NONE", None
            await _book(db, other, order, Decimal(other.amount_paid))
        pay.match_status = other.match_status
        return ACK
    pay.receipt_number = receipt
    order = await _lock_order(db, pay.order_id) if pay.order_id else None
    if order is None:
        pay.match_status = "UNMATCHED"
        _review(pay, "The order of this push no longer exists.")
    else:
        await _book(db, pay, order, paid)
    return ACK


async def query_status(db: AsyncSession, dist: Distributor, pay_id: uuid.UUID) -> DealerMpesaPayment:
    """Ask Daraja about a push that has not answered (STK Push Query). A success without a receipt is booked; the callback or the C2B
    confirmation that follows adds the receipt and changes nothing twice."""
    pay = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.id == pay_id, DealerMpesaPayment.distributor_id == dist.id))).scalar_one_or_none()
    if pay is None or pay.channel != "stk":
        raise HTTPException(404, "Payment not found.")
    acct = await get_account(db, dist.id)
    if pay.status != "PENDING" or not pay.checkout_request_id or not ready(acct):
        return pay
    c, checkout = _creds(acct), pay.checkout_request_id
    password, ts = _password(acct, c)
    await db.commit()
    try:
        resp = await _post(acct, c, "/mpesa/stkpushquery/v1/query", {"BusinessShortCode": acct.shortcode, "Password": password, "Timestamp": ts,
                                                                    "CheckoutRequestID": checkout}, 20.0)
    except (HTTPException, httpx.HTTPError):
        return await db.get(DealerMpesaPayment, pay_id)
    pay = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.id == pay_id).with_for_update().execution_options(populate_existing=True))).scalar_one()
    if pay.status != "PENDING" or resp.status_code >= 400:
        return pay                       # answered meanwhile, or still being processed
    body = resp.json()
    try:
        code = int(body.get("ResultCode", -1))
    except (TypeError, ValueError):
        return pay
    pay.result_code, pay.result_desc = code, str(body.get("ResultDesc") or "")[:300]
    if code == 0:
        pay.status, pay.amount_paid, pay.paid_at = "SUCCESS", pay.amount_requested, _now()
        order = await _lock_order(db, pay.order_id) if pay.order_id else None
        if order is not None:
            await _book(db, pay, order, Decimal(pay.amount_requested))
    elif code > 0:
        pay.status = STK_RESULT.get(code, "FAILED")
    await db.flush()
    return pay


async def expire_stale(db: AsyncSession, minutes: int = 15) -> int:
    """A push nobody answered for a quarter of an hour is a timeout (a late success is still honoured when it arrives)."""
    rows = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.channel == "stk", DealerMpesaPayment.status == "PENDING",
                                                              DealerMpesaPayment.created_at < _now() - timedelta(minutes=minutes))
                             .with_for_update(skip_locked=True))).scalars().all()
    for p in rows:
        p.status, p.result_desc = "TIMEOUT", "No answer from M-Pesa."
    await db.flush()
    return len(rows)


# ── C2B (the payer typed the account by hand) ────────────────────────────────

async def _record_unmatched(db, acct: Optional[DealerMpesaAccount], receipt: str, amount: Decimal, phone: Optional[str], channel: str, note: str,
                            bill_ref: Optional[str] = None) -> Optional[DealerMpesaPayment]:
    if await _by_receipt(db, receipt) is not None:
        return None
    pay = DealerMpesaPayment(distributor_id=acct.distributor_id if acct else None, direction="in", channel=channel, phone=(phone or "")[:30] or None,
                             amount_paid=amount, receipt_number=receipt, bill_ref=(bill_ref or "")[:100] or None, status="SUCCESS", match_status="UNMATCHED",
                             paid_at=_now())
    _review(pay, note)
    try:
        async with db.begin_nested():
            db.add(pay)
            await db.flush()
    except IntegrityError:
        return None
    return pay


def _c2b_fields(payload: dict) -> Optional[tuple[str, Decimal, str, str, str]]:
    try:
        receipt = str(payload["TransID"]).strip()[:30]
        amount = Decimal(str(payload["TransAmount"]))
    except (KeyError, ArithmeticError, ValueError):
        return None
    if not receipt or amount <= 0:
        return None
    return receipt, amount, str(payload.get("BillRefNumber") or "").strip(), str(payload.get("MSISDN") or ""), str(payload.get("BusinessShortCode") or "")


async def _resolve_target(db: AsyncSession, acct: DealerMpesaAccount, bill: str, msisdn: str):
    """('order', order) | ('retailer', customer_id) | None for what the payer typed (or, on a till, who paid)."""
    from app.models.sales import Customer
    ref = norm_ref(bill)
    if ref and acct.account_rule == "order_code":
        o = (await db.execute(select(DealerOrder).where(DealerOrder.distributor_id == acct.distributor_id).where(
            (func.upper(DealerOrder.pay_code) == ref) | (func.regexp_replace(func.upper(DealerOrder.order_no), "[^A-Z0-9]", "", "g") == ref)))).scalar_one_or_none()
        if o is not None:
            return "order", o
        return None
    if ref:
        cid = (await db.execute(select(Customer.id).join(DealerRetailerAssignment, DealerRetailerAssignment.customer_id == Customer.id).where(
            DealerRetailerAssignment.distributor_id == acct.distributor_id, DealerRetailerAssignment.is_active.is_(True),
            func.regexp_replace(func.upper(Customer.code), "[^A-Z0-9]", "", "g") == ref))).scalar_one_or_none()
        return ("retailer", cid) if cid else None
    phone = phone254(msisdn)
    if valid_phone(phone):   # a till has no account field: a plain (unmasked) MSISDN of exactly one of this dealer's retailers
        ids = (await db.execute(select(Customer.id).join(DealerRetailerAssignment, DealerRetailerAssignment.customer_id == Customer.id).where(
            DealerRetailerAssignment.distributor_id == acct.distributor_id, DealerRetailerAssignment.is_active.is_(True),
            func.regexp_replace(Customer.phone, r"\D", "", "g").in_([phone, "0" + phone[3:]])))).scalars().all()
        if len(ids) == 1:
            return "retailer", ids[0]
    return None


async def c2b_validation(db: AsyncSession, acct: DealerMpesaAccount, payload: dict) -> dict:
    """Optional Daraja validation: refuse a Paybill payment whose account matches none of this dealer's orders (a till has no account)."""
    if acct.kind == "till" or not norm_ref(payload.get("BillRefNumber")):
        return ACK
    if await _resolve_target(db, acct, str(payload.get("BillRefNumber")), str(payload.get("MSISDN") or "")) is None:
        return {"ResultCode": "C2B00012", "ResultDesc": "Rejected"}
    return ACK


async def handle_c2b(db: AsyncSession, acct: DealerMpesaAccount, payload: dict) -> dict:
    """A payment made by hand to the dealer's till / Paybill. Idempotent on the receipt number."""
    f = _c2b_fields(payload)
    if f is None:
        return ACK
    receipt, amount, bill, msisdn, shortcode = f
    if await _by_receipt(db, receipt) is not None:
        return ACK                       # replay, or the C2B copy of an STK payment already booked
    if shortcode and shortcode not in (acct.shortcode, acct.till_number):
        await _record_unmatched(db, acct, receipt, amount, msisdn, "c2b", "Paid to another number than this dealer's.", bill)
        return ACK
    target = await _resolve_target(db, acct, bill, msisdn)
    adopted = await _adopt_pushed(db, acct, receipt, amount, target)
    if adopted:
        return ACK
    pay = DealerMpesaPayment(distributor_id=acct.distributor_id, direction="in", channel="c2b", phone=msisdn[:30] or None, amount_paid=amount,
                             receipt_number=receipt, bill_ref=bill[:100] or None, status="SUCCESS", paid_at=_now())
    try:
        async with db.begin_nested():
            db.add(pay)
            await db.flush()
    except IntegrityError:
        return ACK
    if target is None:
        pay.match_status = "UNMATCHED"
        _review(pay, "No order or retailer of this dealer matches the account " + (bill or "(none)") + ".")
    elif target[0] == "order":
        order = await _lock_order(db, target[1].id)
        await _book(db, pay, order, amount)
    else:
        await _allocate_fifo(db, pay, acct.distributor_id, target[1], amount, "Retailer payment")
    await db.flush()
    return ACK


async def _adopt_pushed(db: AsyncSession, acct: DealerMpesaAccount, receipt: str, amount: Decimal, target) -> bool:
    """A push the status query already booked (no receipt then) is the same money as this confirmation: give it the receipt, book nothing."""
    if target is None or target[0] != "order":
        return False
    p = (await db.execute(select(DealerMpesaPayment).where(
        DealerMpesaPayment.distributor_id == acct.distributor_id, DealerMpesaPayment.channel == "stk", DealerMpesaPayment.status == "SUCCESS",
        DealerMpesaPayment.receipt_number.is_(None), DealerMpesaPayment.order_id == target[1].id, DealerMpesaPayment.amount_paid == amount)
        .limit(1).with_for_update())).scalar_one_or_none()
    if p is None:
        return False
    p.receipt_number = receipt
    return True


# ── the dealer pays the company (Paybill, account = dealer code) ─────────────

async def company_c2b(db: AsyncSession, payload: dict) -> dict:
    """The company Paybill's confirmation: the account is the dealer code. Matched dealers have the money booked as a pending cash
    collection on their oldest open invoices (finance confirms it); an unknown code waits in the review queue."""
    f = _c2b_fields(payload)
    if f is None:
        return ACK
    receipt, amount, bill, msisdn, _sc = f
    if await _by_receipt(db, receipt) is not None:
        return ACK
    pay = DealerMpesaPayment(distributor_id=None, direction="upstream", channel="c2b", phone=msisdn[:30] or None, amount_paid=amount, receipt_number=receipt,
                             bill_ref=bill[:100] or None, status="SUCCESS", paid_at=_now())
    try:
        async with db.begin_nested():
            db.add(pay)
            await db.flush()
    except IntegrityError:
        return ACK
    ref = norm_ref(bill)
    dealer = None
    if ref:
        dealer = (await db.execute(select(Distributor).where(func.regexp_replace(func.upper(Distributor.code), "[^A-Z0-9]", "", "g") == ref))).scalar_one_or_none()
    if dealer is None:
        pay.match_status = "UNMATCHED"
        _review(pay, "No dealer has the code " + (bill or "(none)") + ".")
    else:
        await book_upstream(db, pay, dealer)
    await db.flush()
    return ACK


async def book_upstream(db: AsyncSession, pay: DealerMpesaPayment, dealer: Distributor) -> None:
    """Allocate a dealer's payment to the company over its oldest open invoices as PENDING cash collections; the rest is on account."""
    from app.api.v1.endpoints.field_app import open_to_collect
    from app.models.field_ops import CashCollection
    from app.models.sales import Invoice, InvoiceStatus

    amount = Decimal(pay.amount_paid)
    pay.distributor_id = dealer.id
    pay.direction = "upstream"
    if dealer.customer_id is None:
        pay.match_status = "UNMATCHED"
        _review(pay, f"{dealer.name} has no customer record to put the payment on.")
        return
    invs = (await db.execute(select(Invoice).where(Invoice.customer_id == dealer.customer_id,
                                                   Invoice.status.notin_((InvoiceStatus.CANCELLED, InvoiceStatus.DRAFT, InvoiceStatus.PAID)))
                             .order_by(Invoice.due_date, Invoice.invoice_no).with_for_update())).scalars().all()
    left, allocs, first = amount, [], True
    for inv in invs:
        room = await open_to_collect(db, inv)
        if room <= 0:
            continue
        take = min(room, left)
        db.add(CashCollection(collection_no=f"COL-DLR-{secrets.token_hex(5).upper()}", customer_id=dealer.customer_id, invoice_id=inv.id, sales_order_id=inv.so_id,
                              collection_date=date.today(), method="MPESA", amount=take, currency=inv.currency, reference=f"Dealer Paybill {pay.receipt_number}",
                              mpesa_code=pay.receipt_number if first else None, mpesa_phone=pay.phone, status="PENDING",
                              client_ref=f"dlrpay:{pay.id}:{inv.id}"[:64], notes="Paid by the dealer to the company Paybill. Finance confirms to post."))
        allocs.append({"invoice_no": inv.invoice_no, "amount": str(take)})
        first, left = False, left - take
        if left <= 0:
            break
    await db.flush()
    pay.allocations = json.dumps(allocs)
    pay.applied_amount = amount - left
    if left > 0:
        pay.match_status = "OVERPAID"
        _review(pay, f"{left} is more than {dealer.name}'s open invoices: it stays on account until finance decides.")
    else:
        pay.match_status = "MATCHED"


# ── review queue, statement ──────────────────────────────────────────────────

def payment_out(p: DealerMpesaPayment, extra: Optional[dict] = None) -> dict:
    return {"id": str(p.id), "direction": p.direction, "channel": p.channel, "status": p.status, "match_status": p.match_status, "receipt": p.receipt_number,
            "amount_requested": float(p.amount_requested) if p.amount_requested is not None else None,
            "amount": float(p.amount_paid) if p.amount_paid is not None else None, "applied": float(p.applied_amount or 0),
            "bill_ref": p.bill_ref, "phone_hint": ("…" + p.phone[-3:]) if p.phone else None, "order_id": str(p.order_id) if p.order_id else None,
            "review_status": p.review_status, "review_note": p.review_note, "result": p.result_desc,
            "paid_at": p.paid_at.isoformat() if p.paid_at else None, "created_at": p.created_at.isoformat() if p.created_at else None, **(extra or {})}


async def review_queue(db: AsyncSession, dist_id: Optional[uuid.UUID]) -> list[dict]:
    """Receipts that need a person. A dealer sees its own; staff (dist_id None) see everyone's, including receipts no dealer was found for."""
    q = select(DealerMpesaPayment).where(DealerMpesaPayment.review_status == "OPEN")
    if dist_id is not None:
        q = q.where(DealerMpesaPayment.distributor_id == dist_id)
    rows = (await db.execute(q.order_by(DealerMpesaPayment.created_at.desc()).limit(200))).scalars().all()
    names = {d.id: d.name for d in (await db.execute(select(Distributor).where(Distributor.id.in_({r.distributor_id for r in rows if r.distributor_id})))).scalars()} if rows else {}
    return [payment_out(r, {"dealer": names.get(r.distributor_id)}) for r in rows]


async def _locked_review(db: AsyncSession, pay_id: uuid.UUID, dist_id: Optional[uuid.UUID]) -> DealerMpesaPayment:
    q = select(DealerMpesaPayment).where(DealerMpesaPayment.id == pay_id).with_for_update().execution_options(populate_existing=True)
    if dist_id is not None:
        q = q.where(DealerMpesaPayment.distributor_id == dist_id)
    p = (await db.execute(q)).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Payment not found.")
    if p.review_status != "OPEN":
        raise HTTPException(409, "This payment is not waiting for review.")
    return p


async def assign_to_order(db: AsyncSession, dist: Distributor, pay_id: uuid.UUID, order_id: uuid.UUID, by: str) -> DealerMpesaPayment:
    """The dealer puts an unmatched receipt (or the unapplied rest of an overpayment) on one of its own orders."""
    p = await _locked_review(db, pay_id, dist.id)
    if p.direction != "in":
        raise HTTPException(409, "This payment is not a retailer payment.")
    order = (await db.execute(select(DealerOrder).where(DealerOrder.id == order_id, DealerOrder.distributor_id == dist.id).with_for_update())).scalar_one_or_none()
    if order is None:
        raise HTTPException(404, "Order not found.")
    if order.status not in PAYABLE:
        raise HTTPException(409, "That order cannot take a payment.")
    rest = Decimal(p.amount_paid or 0) - Decimal(p.applied_amount or 0)
    if rest <= 0:
        raise HTTPException(409, "Nothing is left of this payment to apply.")
    p.review_status, p.review_note = "NONE", None
    _apply(p, order, rest)
    if p.review_status == "NONE":
        p.review_status, p.review_note = "RESOLVED", f"Put on {order.order_no} by {by}"[:300]
    await db.flush()
    return p


async def assign_to_dealer(db: AsyncSession, pay_id: uuid.UUID, distributor_id: uuid.UUID, by: str) -> DealerMpesaPayment:
    """Staff: a company-Paybill receipt with an unknown or missing dealer code is booked for the right dealer."""
    p = await _locked_review(db, pay_id, None)
    if p.direction != "upstream" or Decimal(p.applied_amount or 0) > 0:
        raise HTTPException(409, "Only a payment to the company that has not been booked can be given a dealer.")
    dealer = await db.get(Distributor, distributor_id)
    if dealer is None:
        raise HTTPException(404, "Dealer not found.")
    p.review_status, p.review_note = "NONE", None
    await book_upstream(db, p, dealer)
    if p.review_status == "NONE":
        p.review_status, p.review_note = "RESOLVED", f"Booked for {dealer.name} by {by}"[:300]
    await db.flush()
    return p


async def resolve(db: AsyncSession, pay_id: uuid.UUID, dist_id: Optional[uuid.UUID], note: str, by: str) -> DealerMpesaPayment:
    """Closed without booking (refunded to the payer, or kept as credit): the note says what was done."""
    p = await _locked_review(db, pay_id, dist_id)
    p.review_status, p.review_note = "RESOLVED", f"{note.strip()} ({by})"[:300]
    if p.match_status == "UNMATCHED":
        p.match_status = "RESOLVED"
    await db.flush()
    return p


async def statement(db: AsyncSession, dist: Distributor) -> dict:
    """What the dealer received through M-Pesa (with receipt numbers), what it paid the company, and what it still owes the company."""
    from app.api.v1.endpoints.field_app import open_to_collect
    from app.models.sales import Customer, Invoice, InvoiceStatus

    inc = (await db.execute(select(DealerMpesaPayment, DealerOrder.order_no, Customer.name)
                            .outerjoin(DealerOrder, DealerOrder.id == DealerMpesaPayment.order_id).outerjoin(Customer, Customer.id == DealerMpesaPayment.customer_id)
                            .where(DealerMpesaPayment.distributor_id == dist.id, DealerMpesaPayment.direction == "in", DealerMpesaPayment.status == "SUCCESS")
                            .order_by(DealerMpesaPayment.paid_at.desc()).limit(100))).all()
    up = (await db.execute(select(DealerMpesaPayment).where(DealerMpesaPayment.distributor_id == dist.id, DealerMpesaPayment.direction == "upstream")
                           .order_by(DealerMpesaPayment.paid_at.desc()).limit(100))).scalars().all()
    totals = (await db.execute(select(func.coalesce(func.sum(DealerMpesaPayment.amount_paid), 0), func.coalesce(func.sum(DealerMpesaPayment.applied_amount), 0))
                               .where(DealerMpesaPayment.distributor_id == dist.id, DealerMpesaPayment.direction == "in", DealerMpesaPayment.status == "SUCCESS"))).one()
    company = {"customer_linked": dist.customer_id is not None, "invoices": [], "outstanding": 0.0}
    if dist.customer_id is not None:
        invs = (await db.execute(select(Invoice).where(Invoice.customer_id == dist.customer_id,
                                                       Invoice.status.notin_((InvoiceStatus.CANCELLED, InvoiceStatus.DRAFT, InvoiceStatus.PAID)))
                                 .order_by(Invoice.due_date))).scalars().all()
        out = Decimal("0")
        for i in invs:
            open_ = Decimal(i.total_amount) - Decimal(i.paid_amount)
            out += open_
            company["invoices"].append({"invoice_no": i.invoice_no, "due_date": i.due_date.isoformat(), "total": float(i.total_amount), "paid": float(i.paid_amount),
                                        "outstanding": float(open_), "awaiting_finance": float(Decimal(i.total_amount) - Decimal(i.paid_amount) - await open_to_collect(db, i))})
        company["outstanding"] = float(out)
    paid_up = sum((Decimal(p.amount_paid or 0) for p in up if p.status == "SUCCESS"), ZERO)
    on_account = sum((Decimal(p.amount_paid or 0) - Decimal(p.applied_amount or 0) for p in up if p.status == "SUCCESS" and p.review_status != "RESOLVED"), ZERO)
    return {"received": [payment_out(p, {"order_no": ono, "retailer": cname}) for p, ono, cname in inc],
            "received_total": float(totals[0]), "applied_total": float(totals[1]), "unapplied_total": float(totals[0] - totals[1]),
            "company": {**company, "paid_total": float(paid_up), "on_account": float(on_account), "payments": [payment_out(p) for p in up],
                        "pay_to": {"paybill": settings.MPESA_SHORTCODE or None, "account": dist.code}}}
