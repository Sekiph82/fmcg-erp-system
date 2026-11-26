import logging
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
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    # Reject explicitly logged-out tokens
    if await token_blocklist.is_blocked(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked. Please log in again.")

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
    token_session_version = payload.get("usv", 0)
    if not isinstance(token_session_version, int) or token_session_version != user.auth_session_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked. Please log in again.")
    from app.models.two_factor import TwoFAMethod
    from app.services.auth_2fa_policy import requires_privileged_2fa
    if await requires_privileged_2fa(db, user.id) and not (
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
        return await resolve(db, request, user, imp)
    return user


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
