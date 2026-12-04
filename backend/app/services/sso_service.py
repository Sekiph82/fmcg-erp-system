"""M45.S01.T016 staff single sign-on: OpenID Connect authorization code + PKCE (S256).

- Discovery from {issuer}/.well-known/openid-configuration; all calls go through provider_http (egress policy).
- Each start stores state, nonce and the PKCE verifier; the callback uses a state once and within 10 minutes
  (replays and stale states are refused).
- The ID token must be signed by a key from the provider's JWKS (RS256/ES256), with the configured issuer,
  audience = client id, a valid expiry and the stored nonce; the e-mail must be verified.
- Only pre-provisioned, active ERP users are signed in (matched by e-mail); unknown or disabled users are refused.
  Role mapping adds the ERP roles mapped from the token's groups claim; it never removes roles.
- Enforced SSO: password login is refused for everyone except the configured break-glass usernames.
- SAML 2.0 (M50.S01.T010): see saml_service.py (python3-saml + xmlsec); it shares login_user() with this flow.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode

import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.provider_http import provider_client
from app.models.identity import SSOConfig, SSOState

STATE_TTL = timedelta(minutes=10)
CALLBACK_PATH = "/api/v1/sso/callback"


class SSOError(Exception):
    def __init__(self, status: int, msg: str, audit_reason: str = ""):
        super().__init__(msg)
        self.status = status
        self.audit_reason = audit_reason or msg


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cipher():
    from cryptography.fernet import Fernet
    key = hashlib.sha256(b"fmcg-erp:sso-client-secret:v1\0" + settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(v: Optional[str]) -> Optional[str]:
    return _cipher().encrypt(v.encode()).decode() if v else None


def decrypt(v: Optional[str]) -> Optional[str]:
    return _cipher().decrypt(v.encode()).decode() if v else None


def redirect_uri() -> str:
    return settings.PUBLIC_API_URL.rstrip("/") + CALLBACK_PATH


async def active_config(db: AsyncSession) -> Optional[SSOConfig]:
    return (await db.execute(select(SSOConfig).where(SSOConfig.active.is_(True)).order_by(SSOConfig.updated_at.desc()))).scalars().first()


async def discovery(issuer: str) -> dict:
    async with provider_client() as c:
        r = await c.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
    if r.status_code != 200:
        raise SSOError(502, "The identity provider's discovery document could not be read.")
    meta = r.json()
    if meta.get("issuer", "").rstrip("/") != issuer.rstrip("/"):
        raise SSOError(502, "Discovery issuer does not match the configured issuer.")
    return meta


async def start(db: AsyncSession, cfg: SSOConfig, redirect_to: Optional[str] = None, stepup_user_id=None,
                stepup_action: Optional[str] = None) -> str:
    meta = await discovery(cfg.issuer)
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    st = SSOState(state=secrets.token_urlsafe(32), config_id=cfg.id, nonce=secrets.token_urlsafe(24), verifier=verifier,
                  redirect_to=redirect_to if (redirect_to or "").startswith("/dashboard") else "/dashboard")
    st.stepup_user_id, st.stepup_action = stepup_user_id, stepup_action
    db.add(st)
    await db.flush()
    q = {"response_type": "code", "client_id": cfg.client_id, "redirect_uri": redirect_uri(), "scope": cfg.scopes,
         "state": st.state, "nonce": st.nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
    if stepup_action:   # OIDC Core 3.1.2.1: the IdP must authenticate the person again now, not reuse its session
        q.update(prompt="login", max_age="0")
    return meta["authorization_endpoint"] + "?" + urlencode(q)


async def _verify_id_token(meta: dict, cfg: SSOConfig, id_token: str, nonce: str) -> dict:
    async with provider_client() as c:
        jwks = (await c.get(meta["jwks_uri"])).json()
    try:
        kid = jwt.get_unverified_header(id_token).get("kid")
    except jwt.PyJWTError:
        raise SSOError(401, "Malformed ID token.")
    key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
    if key is None:
        raise SSOError(401, "ID token signed with an unknown key.")
    try:
        claims = jwt.decode(id_token, jwt.PyJWK(key).key, algorithms=["RS256", "ES256"], audience=cfg.client_id,
                            issuer=cfg.issuer, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.PyJWTError as e:
        raise SSOError(401, f"ID token rejected: {e}")
    if not secrets.compare_digest(str(claims.get("nonce") or ""), nonce):
        raise SSOError(401, "ID token nonce does not match (possible replay).")
    return claims


async def callback(db: AsyncSession, state: str, code: str):
    """→ (user, claims). Raises SSOError for every refusal."""
    from sqlalchemy.orm import selectinload
    from app.models.role import Role
    from app.models.user import User
    st = await db.get(SSOState, state, with_for_update=True) if state else None
    if st is None:
        raise SSOError(400, "Unknown sign-in request.", "unknown_state")
    if st.used_at is not None:
        raise SSOError(400, "This sign-in link was already used.", "state_replay")
    st.used_at = _now()
    await db.flush()
    if st.created_at < _now() - STATE_TTL:
        raise SSOError(400, "This sign-in request expired; start again.", "state_expired")
    cfg = await db.get(SSOConfig, st.config_id)
    if cfg is None or not cfg.active:
        raise SSOError(403, "Single sign-on is not active.")
    meta = await discovery(cfg.issuer)
    async with provider_client() as c:
        r = await c.post(meta["token_endpoint"], data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(), "client_id": cfg.client_id,
            "client_secret": decrypt(cfg.client_secret) or "", "code_verifier": st.verifier})
    if r.status_code != 200 or "id_token" not in r.json():
        raise SSOError(401, "The identity provider refused the sign-in code.", "token_exchange_failed")
    claims = await _verify_id_token(meta, cfg, r.json()["id_token"], st.nonce)
    email = str(claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") is not True:
        raise SSOError(403, "The identity provider did not confirm an e-mail address.", "no_verified_email")
    if st.stepup_action:
        return await _step_up_user(db, st, email, claims), claims, st.redirect_to
    user = await login_user(db, email, claims.get("groups") or [], cfg.role_mapping or {})
    return user, claims, st.redirect_to


async def stepup_action_of(db: AsyncSession, state: str) -> Optional[str]:
    st = await db.get(SSOState, state)
    return st.stepup_action if st else None


async def _step_up_user(db: AsyncSession, st: SSOState, email: str, claims: dict):
    """A step-up re-authentication counts only for the user who asked, with a second factor, just now (amr + auth_time)."""
    import time
    from app.models.user import User
    from app.services.ecosystem_identity import SECOND_FACTORS, _cfg
    user = await db.get(User, st.stepup_user_id)
    if user is None or not user.is_active or (user.email or "").strip().lower() != email:
        raise SSOError(403, "The confirmation was made by another account than the one signed in.", "stepup_other_user")
    if not SECOND_FACTORS & {str(a).lower() for a in (claims.get("amr") or [])}:
        raise SSOError(403, "The identity provider did not confirm a second factor.", "stepup_no_second_factor")
    at = claims.get("auth_time")
    if not isinstance(at, (int, float)) or time.time() - at > int(_cfg("STEP_UP_MAX_AGE_SECONDS", 300)):
        raise SSOError(403, "The identity provider did not sign you in again just now.", "stepup_not_fresh")
    return user


async def login_user(db: AsyncSession, email: str, groups: list, role_mapping: dict):
    """The pre-provisioned, active, non-privileged ERP user for a verified IdP e-mail (OIDC and SAML); maps groups to roles."""
    from sqlalchemy.orm import selectinload
    from app.models.role import Role
    from app.models.user import User
    from sqlalchemy import func
    user = (await db.execute(select(User).options(selectinload(User.roles)).where(func.lower(User.email) == email))).scalar_one_or_none()
    if user is None:
        raise SSOError(403, "No ERP account exists for this e-mail. Ask an administrator to create it first.", "unknown_user")
    if not user.is_active:
        raise SSOError(403, "This ERP account is disabled.", "inactive_user")
    from app.services.auth_2fa_policy import requires_privileged_2fa
    if await requires_privileged_2fa(db, user.id):
        raise SSOError(403, "Privileged accounts sign in with password and authenticator app (break-glass), not SSO.",
                       "privileged_2fa_required")
    mapped = {role_mapping[g] for g in groups if g in role_mapping}
    if mapped:
        # M52.S01.T017: the IdP groups grant roles in ONE company (the user's default company), never in every company
        from sqlalchemy import delete, insert, text
        from app.models.user import user_role
        from app.services.company_users import default_company_of
        cid = await default_company_of(db, user.id) or (await db.execute(text("SELECT app_default_company_id()"))).scalar()
        have = {n for (n,) in (await db.execute(text(
            "SELECT r.name FROM user_role ur JOIN roles r ON r.id = ur.role_id WHERE ur.user_id = :u AND (ur.company_id IS NULL OR ur.company_id = :c)"),
            {"u": user.id, "c": cid})).all()}
        added = list((await db.execute(select(Role).where(Role.name.in_(mapped - have), Role.is_active.is_(True)))).scalars())
        for role in added:
            await db.execute(insert(user_role).values(user_id=user.id, role_id=role.id, company_id=cid))
        if added:
            await db.flush()
            if await requires_privileged_2fa(db, user.id):      # the mapping itself made the account privileged
                await db.execute(delete(user_role).where(user_role.c.user_id == user.id, user_role.c.company_id == cid,
                                                         user_role.c.role_id.in_([r.id for r in added])))
                await db.flush()
                raise SSOError(403, "Privileged accounts sign in with password and authenticator app (break-glass), not SSO.",
                               "privileged_2fa_required")
            await db.refresh(user, attribute_names=["roles"])   # Core inserts bypass the loaded collection
    return user


async def password_allowed(db: AsyncSession, user) -> bool:
    """Enforced SSO blocks password login except for the break-glass accounts."""
    cfg = await active_config(db)
    if cfg is None or not cfg.enforced:
        return True
    return user.username in (cfg.break_glass or [])
