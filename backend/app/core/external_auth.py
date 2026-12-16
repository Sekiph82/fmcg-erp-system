"""Sign-in for people outside the company: distributors/customers (realm "portal") and suppliers (realm "supplier").

Each realm has its own signed JWT in its own HttpOnly cookie. Tokens carry a ``realm`` claim, so a staff token is
never accepted here and an external token is never accepted by the staff ``get_current_user``. A token also carries
a fingerprint of the password hash, so changing a password (or a hash upgrade) ends earlier sessions. Passwords are
bcrypt; legacy unsalted SHA-256 hashes still verify once and are upgraded to bcrypt on that login.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import token_blocklist
from app.core.config import settings
from app.core.login_limiter import check_login_allowed, clear_login_failures, record_login_failure
from app.core.security import ALGORITHM, hash_password, verify_password
from app.db.session import get_db

COOKIES = {"portal": "erp_portal_token", "supplier": "erp_supplier_token"}
TOKEN_HOURS = 12
_LEGACY_SHA256 = re.compile(r"[0-9a-f]{64}")


def check_password(plain: str, stored: str | None) -> tuple[bool, bool]:
    """(matches, needs_upgrade). Legacy SHA-256 hashes match in constant time and must be re-hashed."""
    if not stored:
        return False, False
    if _LEGACY_SHA256.fullmatch(stored):
        return hmac.compare_digest(hashlib.sha256(plain.encode()).hexdigest(), stored), True
    try:
        return verify_password(plain, stored), False
    except (ValueError, TypeError):
        return False, False


_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def dummy_password_check(plain: str) -> None:
    """Spend the same bcrypt time when the account doesn't exist, so timing doesn't reveal valid e-mails."""
    verify_password(plain, _DUMMY_HASH)


def _fingerprint(password_hash: str | None) -> str:
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


def issue(response: Response, realm: str, user_id, password_hash: str | None) -> None:
    exp = datetime.now(timezone.utc) + timedelta(hours=TOKEN_HOURS)
    token = jwt.encode({"sub": str(user_id), "realm": realm, "pwf": _fingerprint(password_hash), "exp": exp,
                        "jti": str(uuid.uuid4())}, settings.SECRET_KEY, algorithm=ALGORITHM)
    response.set_cookie(COOKIES[realm], token, max_age=TOKEN_HOURS * 3600, httponly=True,
                        secure=settings.AUTH_COOKIE_SECURE, samesite=settings.AUTH_COOKIE_SAMESITE, path="/")


async def sign_out(request: Request, response: Response, realm: str) -> None:
    token = request.cookies.get(COOKIES[realm])
    if token:
        try:
            exp = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])["exp"]
            await token_blocklist.add(token, float(exp))
        except jwt.PyJWTError:
            pass
    response.delete_cookie(COOKIES[realm], httponly=True, secure=settings.AUTH_COOKIE_SECURE,
                           samesite=settings.AUTH_COOKIE_SAMESITE, path="/")


async def login_guard(realm: str, email: str, request: Request | None = None):
    """Lockout key per (realm, e-mail, client address): failed guesses from one address lock only that address out
    of that account, so nobody can lock a known partner out remotely; guessing stays limited per address."""
    from app.core.rate_limit import client_ip
    ip = client_ip(request) if request is not None else "-"   # behind a trusted proxy: the real client, not the proxy
    key = f"{realm}:{email.strip().lower()}:{ip}"
    await check_login_allowed(key)
    return key


async def _claims(request: Request, realm: str) -> dict:
    token = request.cookies.get(COOKIES[realm])
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    if not token or await token_blocklist.is_blocked(token):
        raise unauthorized
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise unauthorized
    if claims.get("realm") != realm:
        raise unauthorized
    try:
        claims["uid"] = uuid.UUID(str(claims.get("sub")))
    except ValueError:
        raise unauthorized
    return claims


async def _enter_company(table: str, user_id) -> None:
    from app.core.public_resolver import resolve_company_by_row
    from app.core.tenant_context import current_company_id
    cid = await resolve_company_by_row(table, "id", user_id)
    current_company_id.set(cid)


async def get_portal_user(request: Request, db: AsyncSession = Depends(get_db)):
    """The signed-in distributor/customer portal user, with an ACTIVE account."""
    from app.models.portal import PortalAccountStatus, PortalUser

    matrix = not request.cookies.get(COOKIES["portal"]) and request.headers.get("authorization", "").startswith("Bearer ")
    if matrix:   # M54.S01.T002: the POVU CONNECT app, signed in by phone as @p-<portal user id>
        claims = {"uid": await _connect_portal_user(request)}
    else:
        claims = await _claims(request, "portal")
    await _enter_company("portal_users", claims["uid"])   # M52.S01.T017: the signed cookie names the person; their own row names the company
    user = (await db.execute(select(PortalUser).options(selectinload(PortalUser.account))
                             .where(PortalUser.id == claims["uid"]))).scalar_one_or_none()
    if (user is None or not user.is_active or user.account.portal_status != PortalAccountStatus.ACTIVE
            or not (matrix or hmac.compare_digest(claims.get("pwf", ""), _fingerprint(user.password_hash)))):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    user.via_connect = matrix   # order notes/audit say the order came from POVU CONNECT
    return user


# Portal routes the CONNECT app may use with the person's Matrix session (ordering and its status); everything else needs the portal cookie
CONNECT_PORTAL_PATHS = re.compile(r"^/api/v1/portal-self/(me|assistant|catalog|payment-options|promotions|vans/live|orders(/quote|/[0-9a-f-]{36}(/(cancel|pay-mpesa))?)?|invoices/[0-9a-f-]{36}/pay-link)$")
CONNECT_DEALER_PATHS = re.compile(r"^/api/v1/dealer-self/(me|retailers|orders|orders/[0-9a-f-]{36}(/(accept|reject|deliver|request-payment))?|stock|stock/adjust|purchases|purchases/[0-9a-f-]{36}/receive|prices|prices/[0-9a-f-]{36}|mpesa-account|mpesa-account/register-c2b|statement|payments|payments/review|payments/[0-9a-f-]{36}/(status|assign|resolve))$")   # M60.G10 dealer screens
_PARTNER_MXID = re.compile(r"^@p-([0-9a-f]{32}):")


async def _connect_portal_user(request: Request) -> uuid.UUID:
    """The portal user behind a CONNECT Matrix access token: the homeserver says whose token it is (whoami); partner accounts are
    created only by the ERP's phone sign-in as @p-<portal user id hex>, so staff and other Matrix accounts never match."""
    from app.api.v1.endpoints.connect_push_public import _matrix_user
    if not (CONNECT_PORTAL_PATHS.match(request.url.path) or CONNECT_DEALER_PATHS.match(request.url.path)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    m = _PARTNER_MXID.match(await _matrix_user(request.headers.get("authorization")))
    if not m:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    return uuid.UUID(m.group(1))


async def get_supplier_user(request: Request, db: AsyncSession = Depends(get_db)):
    """The signed-in supplier portal user, with an ACTIVE account."""
    from app.models.supplier_portal import SPAccount, SPAccountStatus, SPUser

    claims = await _claims(request, "supplier")
    await _enter_company("sp_users", claims["uid"])
    user = (await db.execute(select(SPUser).where(SPUser.id == claims["uid"]))).scalar_one_or_none()
    account = await db.get(SPAccount, user.account_id) if user else None
    if (user is None or not user.is_active or account is None or account.portal_status != SPAccountStatus.ACTIVE
            or not hmac.compare_digest(claims.get("pwf", ""), _fingerprint(user.password_hash))):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    user.account = account
    return user


async def password_login(db: AsyncSession, response: Response, realm: str, user, password: str, key: str) -> bool:
    """Shared password check: rate-limited, upgrades legacy hashes, issues the realm cookie."""
    ok, upgrade = check_password(password, getattr(user, "password_hash", None))
    if not ok:
        await record_login_failure(key)
        return False
    if upgrade:
        user.password_hash = hash_password(password)
    clear_login_failures(key)
    issue(response, realm, user.id, user.password_hash)
    return True
