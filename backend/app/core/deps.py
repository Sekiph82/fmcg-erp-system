import logging
import re
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
import uuid

from app.core.config import settings
from app.core.security import decode_access_token
from app.core import token_blocklist
from app.core.access_control import forbidden_detail, has_permission
from app.db.session import get_auth_db, get_db

logger = logging.getLogger(__name__)


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_auth_db),
):
    from app.models.user import User
    from app.models.role import Role

    token = request.cookies.get(settings.AUTH_COOKIE_NAME)
    via_bearer = False
    if not token:
        # M57.S03.T003: the one Bearer path (IdP-signed desktop tokens with a registered device, API-portal keys). A service
        # account is never a person: it only passes the service-scope dependencies of the integration API.
        from app.services import ecosystem_identity
        principal = await ecosystem_identity.resolve(db, request)
        if principal is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
        if principal.kind != "user":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="A service account cannot act as a person.")
        via_bearer = True
        payload, user_id = None, principal.user_id
    elif await token_blocklist.is_blocked(token):   # reject explicitly logged-out tokens
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked. Please log in again.")

    if not via_bearer:
        payload = decode_access_token(token)
        user_id = payload.get("sub") if payload and not payload.get("realm") else None  # portal/supplier tokens never
    if not user_id:
        logger.warning("Auth failed: invalid or expired token")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    session_id = payload.get("sid") if payload else None
    if session_id is not None:
        try:
            family_id = uuid.UUID(str(session_id))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
        from app.services.auth_refresh_tokens import touch_refresh_family_activity
        if not await touch_refresh_family_activity(db, family_id):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked, inactive, or expired")
    # M52 perf: for safe requests, reuse the user's loaded authorization data for a few seconds (core/auth_snapshot.py). The
    # active flag and the session version are still read from the database on every request.
    from app.core import auth_snapshot
    snapshot_ttl = float(getattr(settings, "AUTH_SNAPSHOT_TTL_S", 0) or 0)
    company_choice = (request.headers.get("x-company-id") or request.cookies.get("erp_company") or "") if snapshot_ttl > 0 else ""
    use_snapshot = (snapshot_ttl > 0 and getattr(request, "method", "") in ("GET", "HEAD") and not request.cookies.get("erp_imp")
                    and not via_bearer)
    if use_snapshot:
        snap = auth_snapshot.get(user_id, company_choice)
        if snap is not None:
            row = (await db.execute(select(User.is_active, User.auth_session_version).where(User.id == uuid.UUID(user_id)))).one_or_none()
            await db.commit()
            if row is not None and row[0] and row[1] == snap.session_version == payload.get("usv", 0):
                from app.core.tenant_context import current_company_id
                current_company_id.set(snap.company_id)
                _viewer_may(request, snap.user)
                return snap.user
            auth_snapshot.drop(user_id)   # deactivated, or the session version moved on: fall through to the full checks
    try:
        result = await db.execute(
            select(User)
            .options(selectinload(User.roles).selectinload(Role.permissions))
            .options(selectinload(User.roles).selectinload(Role.access_scopes))
            .options(selectinload(User.access_scopes))
            .options(selectinload(User.two_fa_settings))
            .where(User.id == uuid.UUID(user_id))
        )
    except Exception:
        logger.exception("Auth failed: database error looking up user_id=%s", user_id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Authentication error")
    user = result.scalar_one_or_none()
    if not user:
        logger.warning("Auth failed: user_id=%s not found", user_id)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    if not user.is_active:
        logger.warning("Auth failed: user_id=%s is inactive", user_id)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    token_session_version = payload.get("usv", 0) if payload else user.auth_session_version   # Bearer: IdP/key lifetime
    if not isinstance(token_session_version, int) or token_session_version != user.auth_session_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked. Please log in again.")
    from app.models.two_factor import TwoFAMethod
    from app.services.auth_2fa_policy import requires_privileged_2fa
    idp_mfa = via_bearer and bool(principal.claims)   # an IdP token: the company IdP enforces the second factor
    if not idp_mfa and await requires_privileged_2fa(db, user.id) and not (
        user.two_fa_settings
        and user.two_fa_settings.is_enabled
        and user.two_fa_settings.method == TwoFAMethod.TOTP
        and user.two_fa_settings.secret_key
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticator-app 2FA enrollment is required. Sign in again to continue setup.",
        )
    # M52.S01.T001/T005: end the auth read transaction so its pooled connection goes back to the pool now. Held for the whole
    # request it starves get_db (every request needed 2 connections; with pool=15 the pool deadlocked at ~15 concurrent requests
    # until pool_timeout). Loaded attributes survive (expire_on_commit=False); nothing is written here.
    await db.commit()
    imp = request.cookies.get("erp_imp")
    if imp:   # M45.S01.T023 audited support session: act as the target user
        from app.services.impersonation_service import resolve
        user = await resolve(db, request, user, imp)
    company_id = await activate_company(db, request, user)
    _viewer_may(request, user)
    await db.commit()   # the company lookup is another read on the auth session: release its connection again
    if use_snapshot:
        auth_snapshot.put(user_id, company_choice, user.auth_session_version, user, company_id, snapshot_ttl)
    return user


async def _resolve(db: AsyncSession, request, user):
    """-> (company_id, company role or None). The role is the UserCompanyAccess role (ADMIN/USER/VIEWER); None for superusers and for
    the single-company fallback of a user without access rows."""
    from app.models.company import Company, UserCompanyAccess
    headers = getattr(request, "headers", None) or {}
    cookies = getattr(request, "cookies", None) or {}
    raw = headers.get("x-company-id") or cookies.get("erp_company")
    rows = (await db.execute(
        select(UserCompanyAccess.company_id, UserCompanyAccess.is_default, Company.is_active, UserCompanyAccess.role)
        .join(Company, Company.id == UserCompanyAccess.company_id)
        .where(UserCompanyAccess.user_id == user.id)
        .order_by(UserCompanyAccess.is_default.desc(), UserCompanyAccess.created_at))).all()
    allowed = {r[0]: (r[2], r[3]) for r in rows}
    if raw:
        try:
            wanted = uuid.UUID(str(raw))
        except ValueError:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "no_company_access", "message": "Invalid company selection"})
        role = None
        if user.is_superuser:
            active = (await db.execute(select(Company.is_active).where(Company.id == wanted))).scalar_one_or_none()
        elif wanted in allowed:
            active, role = allowed[wanted]
        else:
            active = None
            if not allowed:   # no access rows at all: only the single company of a single-company install
                only = (await db.execute(select(Company.id).where(Company.is_active.is_(True)).limit(2))).scalars().all()
                if only == [wanted]:
                    return wanted, None
        if not active:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "no_company_access", "message": "No access to the selected company"})
        return wanted, role
    for cid, is_default, active, role in rows:
        if active:
            return cid, (None if user.is_superuser else role)
    companies = (await db.execute(select(Company.id).where(Company.is_active.is_(True))
                                  .order_by(Company.is_default.desc(), Company.created_at, Company.id).limit(2))).scalars().all()
    if user.is_superuser and companies:
        return companies[0], None
    if not rows and len(companies) == 1:
        return companies[0], None
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "no_company_access", "message": "No company access has been granted to this user"})


async def resolve_company_id(db: AsyncSession, request, user) -> uuid.UUID:
    """M52.S01.T017: the company this request acts for. X-Company-Id header, else the erp_company cookie, else the user's default
    UserCompanyAccess. Validated against UserCompanyAccess (a superuser may pick any active company); an invalid choice is 403.
    companies / user_company_access are global tables, so this runs on the auth session before any tenant context exists."""
    return (await _resolve(db, request, user))[0]


async def activate_company(db: AsyncSession, request, user) -> uuid.UUID:
    """Resolve the company, put it (and the user's company role) on the request, restamp any open transaction, and narrow the user's
    roles to the ones assigned for this company (user_role.company_id NULL = all companies)."""
    from sqlalchemy import text
    from sqlalchemy.orm.attributes import set_committed_value
    from app.core.tenant_context import current_company_id
    cid, role = await _resolve(db, request, user)
    if db.in_transaction():   # the transaction that read the access rows (or a public-scope bypass one) is restamped now
        await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(cid)})
    current_company_id.set(cid)   # visible to the endpoint and every later transaction of this request (same task context)
    try:
        user._company_role = getattr(role, "value", role)
        if not getattr(user, "is_superuser", False) and getattr(user, "roles", None) is not None:
            rows = (await db.execute(text("SELECT role_id, company_id FROM user_role WHERE user_id = :u"), {"u": user.id})).all()
            allowed = {r[0] for r in rows if r[1] is None or r[1] == cid}
            set_committed_value(user, "roles", [r for r in user.roles if r.id in allowed])   # no history, no backref, nothing to flush
    except AttributeError:   # a stand-in user object without mapped state (unit tests)
        pass
    return cid


_VIEWER_OWN = re.compile(r"/api/v1/(?:auth/(?:logout|logout-all|refresh|2fa/[a-z-]+)|users/me/change-password|"
                         r"companies/[^/]+/set-default|search/?|notifications/me/.*)$")   # a person's own session / preferences


def _viewer_may(request, user) -> None:
    """A company VIEWER may read only (own sign-in state and preferences excepted)."""
    path = getattr(getattr(request, "url", None), "path", "") or ""
    if (getattr(user, "_company_role", None) == "VIEWER" and getattr(request, "method", "GET") not in ("GET", "HEAD", "OPTIONS")
            and not _VIEWER_OWN.match(path)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "company_read_only", "message": "Your access to this company is read-only"})


async def get_current_active_superuser(current_user=Depends(get_current_user)):
    if not current_user.is_superuser:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not enough permissions")
    return current_user


def require_permission(module: str, action: str):
    """
    Returns a dependency that grants access when the user is superuser
    OR holds a role that includes the '{module}.{action}' permission.
    """
    permission_code = f"{module}.{action}"

    async def _check(current_user=Depends(get_current_user)):
        if not has_permission(current_user, permission_code):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=forbidden_detail(f"Permission '{permission_code}' required"),
            )
        return current_user

    return _check


def require_module_access(module: str, *, read: str = "view", write: str = "edit"):
    """Router-level guard: '{module}.{read}' for safe methods, '{module}.{write}' otherwise."""

    async def _check(request: Request, current_user=Depends(get_current_user)):
        action = read if request.method in {"GET", "HEAD", "OPTIONS"} else write
        codes = (f"{module}.{action}", f"{module}.{action}_all", f"{module}.{action}_own_scope")
        if not any(has_permission(current_user, code) for code in codes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=forbidden_detail(f"Permission '{module}.{action}' required"),
            )
        return current_user

    return _check
