"""M57.S03.T003 server-side Bearer authentication for FormuLab/PackLab desktops, service accounts and API-portal keys.

One token path (closes M57.S01.T011): `Authorization: Bearer <token>` is resolved here and nowhere else.
- Company IdP access token (JWT): signature from the IdP JWKS (RS256/ES256, cached, refetched once on an unknown key id), issuer =
  the active SSO configuration's issuer (ERP stays an OIDC client, never an issuer), audience = IDP_API_AUDIENCE, exp/iat required.
  * A human token's (iss, sub) must be linked to an active ERP user (IdentityLink) and name an active registered device of that user
    (X-Device-Id): the desktop signs in with authorization code + PKCE at the IdP, the ERP only validates the token.
  * A client-credentials token whose azp/client_id is an active ServiceAccount is a service principal: explicit scopes, one company,
    never a user and never accepted where a person is required.
- API-portal key (`erp_...`): hash lookup, active, unexpired, per-key rate limit and usage log; acts as its owner, read-only unless
  it holds the write scope; the admin scope is never honoured over Bearer.
Step-up: `require_step_up` accepts a fresh IdP MFA authentication (acr in IDP_MFA_ACR or amr with a second factor, auth_time within
STEP_UP_MAX_AGE) or the existing TOTP step-up token (X-Step-Up-Token) for cookie sessions.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db

SERVICE_SCOPES = {
    "feed.read": "read the company change feed and snapshots",
    "commands.write": "submit commands (drafts and stock movements are still checked and approved in ERP)",
    "formula_release.import": "submit approved FormuLab formula releases (imported as DRAFT)",
    "packaging_release.import": "submit validated PackLab packaging releases (imported as DRAFT)",
    "artifacts.write": "request upload grants for engineering artifacts",
    "load_plan.solve": "ask the shared load optimizer for a pallet/container/vehicle load proposal (ERP keeps the decision)",
}
SECOND_FACTORS = {"mfa", "otp", "hwk", "swk", "sms", "fido", "webauthn"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_JWKS: dict[str, tuple[float, dict]] = {}
JWKS_TTL, JWKS_MIN_REFETCH = 600.0, 60.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cfg(name: str, default):
    return getattr(settings, name, default)


def _unauthorized(msg: str, error: str = "invalid_token") -> HTTPException:
    return HTTPException(401, detail=msg, headers={"WWW-Authenticate": f'Bearer error="{error}"'})


@dataclass
class Principal:
    kind: str                       # "user" | "service"
    user_id: Optional[str] = None
    service: Optional[object] = None
    claims: dict = field(default_factory=dict)
    scopes: frozenset = frozenset()
    read_only: bool = False
    device_bootstrap: bool = False  # person token without X-Device-Id, admitted only to POST /identity/devices


def _client_version(request: Request) -> Optional[str]:
    """M57.S03.T009: the desktop/server build a FormuLab/PackLab client reports (X-Client-Version), for the sync health view."""
    v = (request.headers.get("x-client-version") or "").strip()
    return "".join(ch for ch in v if ch.isprintable())[:100] or None


def bearer_token(request: Request) -> Optional[str]:
    raw = request.headers.get("authorization") or ""
    scheme, _, value = raw.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


# ── IdP JWT ──────────────────────────────────────────────────────────────────

async def _issuer(db: AsyncSession) -> str:
    from app.services.sso_service import active_config
    cfg = await active_config(db)
    issuer = (getattr(cfg, "issuer", None) or "").rstrip("/")
    if not issuer:
        raise _unauthorized("No company identity provider is configured for Bearer tokens.")
    return issuer


async def fetch_jwks(issuer: str) -> dict:
    """The IdP's JWKS via OIDC discovery (provider egress policy applies). Tests replace this function."""
    from app.services.sso_service import discovery
    from app.core.provider_http import provider_client
    meta = await discovery(issuer)
    async with provider_client(timeout=10) as c:
        return (await c.get(meta["jwks_uri"])).json()


async def _key_for(issuer: str, kid: Optional[str]):
    cached = _JWKS.get(issuer)
    fresh = cached is not None and time.monotonic() - cached[0] < JWKS_TTL
    jwks = cached[1] if fresh else None
    if jwks is None or not any(k.get("kid") == kid for k in jwks.get("keys", [])):
        if cached is None or time.monotonic() - cached[0] >= JWKS_MIN_REFETCH or jwks is None:
            jwks = await fetch_jwks(issuer)
            _JWKS[issuer] = (time.monotonic(), jwks)
    key = next((k for k in (jwks or {}).get("keys", []) if k.get("kid") == kid), None)
    if key is None:
        raise _unauthorized("The token was not signed by a key of the company identity provider.")
    return jwt.PyJWK(key).key


async def verify_idp_token(db: AsyncSession, token: str) -> dict:
    try:   # malformed tokens are refused before any database or IdP call
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise _unauthorized("Malformed Bearer token.") from exc
    if header.get("alg") not in ("RS256", "ES256"):
        raise _unauthorized("The token algorithm is not allowed.")
    issuer = await _issuer(db)
    key = await _key_for(issuer, header.get("kid"))
    try:
        return jwt.decode(token, key, algorithms=["RS256", "ES256"], audience=_cfg("IDP_API_AUDIENCE", "povu-erp-api"),
                          issuer=issuer, leeway=int(_cfg("IDP_LEEWAY_SECONDS", 30)),
                          options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("The Bearer token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("The Bearer token is not valid for this ERP.") from exc


# ── API-portal keys ──────────────────────────────────────────────────────────

async def _api_key(db: AsyncSession, request: Request, raw: str) -> Principal:
    from app.core import rate_limit as rl
    from app.models.api_portal import ApiKey, ApiKeyUsageLog
    key = (await db.execute(select(ApiKey).where(ApiKey.key_hash == hashlib.sha256(raw.encode()).hexdigest()))).scalar_one_or_none()
    now = datetime.utcnow()   # dev_api_keys keeps naive UTC timestamps
    if key is None or not key.is_active or (key.expires_at is not None and key.expires_at <= now):
        raise _unauthorized("The API key is unknown, revoked or expired.")
    scopes = {s.strip() for s in (key.scopes or "read").split(",") if s.strip()}
    await rl.hit("api_key", str(key.key_id), int(key.rate_limit_per_min or 60), 60,
                 message="Rate limit reached for this API key; try again in a minute.")
    key.last_used_at = now
    db.add(ApiKeyUsageLog(key_id=key.key_id, endpoint=str(request.url.path)[:500], method=request.method))
    await db.commit()
    from app.core.api_key_scopes import has_write_power
    return Principal("user", user_id=str(key.user_id), scopes=frozenset(scopes), read_only=not has_write_power(scopes))


def requested_scopes(claims: dict) -> set:
    """Scopes the token asks for: OAuth `scope`, Entra `scp` (space-separated or list) and app roles `roles` (list).
    Least privilege: the principal gets only requested AND account scopes; nothing requested = nothing granted (403)."""
    out = set()
    for name in ("scope", "scp", "roles"):
        v = claims.get(name)
        out |= set(v.split()) if isinstance(v, str) else {str(x) for x in v} if isinstance(v, list) else set()
    return out


# ── resolution ───────────────────────────────────────────────────────────────

async def resolve(db: AsyncSession, request: Request) -> Optional[Principal]:
    """The Bearer principal of this request, None without a Bearer header. Raises 401 for any token that does not verify."""
    from app.models.ecosystem_identity import IdentityDevice, IdentityLink, ServiceAccount
    token = bearer_token(request)
    if not token or token.startswith("pat_"):   # PATs keep their own routes (add-ins, MCP)
        return None
    if token.startswith("erp_"):
        principal = await _api_key(db, request, token)
    else:
        claims = await verify_idp_token(db, token)
        client = claims.get("azp") or claims.get("client_id")
        sa = (await db.execute(select(ServiceAccount).where(ServiceAccount.client_id == client))).scalar_one_or_none() \
            if client else None
        link = (await db.execute(select(IdentityLink).where(IdentityLink.issuer == claims["iss"].rstrip("/"),
                                                            IdentityLink.subject == str(claims["sub"])))).scalar_one_or_none()
        if sa is not None and link is None:
            if not sa.is_active:
                raise _unauthorized("This service account is disabled.")
            version = _client_version(request)
            if sa.last_seen_at is None or (_now() - sa.last_seen_at).total_seconds() > 60 or (version and version != sa.client_version):
                await db.execute(update(ServiceAccount).where(ServiceAccount.id == sa.id).values(
                    last_seen_at=_now(), client_version=version or sa.client_version))   # M57.S03.T009 sync health
                await db.commit()
                await db.refresh(sa)
            principal = Principal("service", service=sa, claims=claims,
                                  scopes=frozenset(requested_scopes(claims) & set(sa.scopes or [])))
        elif link is None:
            raise _unauthorized("This identity is not linked to an ERP user.", "invalid_token")
        elif not request.headers.get("x-device-id") and request.method.upper() == "POST" \
                and request.url.path.rstrip("/") == "/api/v1/identity/devices":
            # M57 item 7a: a desktop that has just signed in registers its first device; only this route, and the route
            # demands a fresh IdP second factor (require_step_up), so a bare token cannot enrol a new installation.
            principal = Principal("user", user_id=str(link.user_id), claims=claims, device_bootstrap=True)
        else:
            raw_device = request.headers.get("x-device-id") or ""
            try:
                device_id = uuid.UUID(raw_device)
            except ValueError:
                raise _unauthorized("A registered device (X-Device-Id) is required for desktop access.")
            device = await db.get(IdentityDevice, device_id)
            if device is None or device.user_id != link.user_id or device.revoked_at is not None:
                raise _unauthorized("This device is not registered for the user or has been revoked.")
            await db.execute(update(IdentityDevice).where(IdentityDevice.id == device.id).values(
                last_seen_at=_now(), client_version=_client_version(request) or device.client_version))
            await db.commit()
            principal = Principal("user", user_id=str(link.user_id), claims=claims)
    if principal.kind == "user" and principal.read_only and request.method.upper() not in SAFE_METHODS:
        raise HTTPException(403, detail="This API key is read-only.")
    if principal.kind == "user" and principal.scopes and not principal.claims:   # M60 INT-035: module/action scopes of an API-portal key
        from app.core.api_key_scopes import allows
        ok, need = allows(principal.scopes, request.method, request.url.path)
        if not ok:
            raise HTTPException(403, detail=f"This API key lacks the scope {need}.")
    request.state.bearer = principal
    return principal


async def get_service_principal(request: Request, db: AsyncSession = Depends(get_db)) -> Principal:
    """The service-account realm guard (route scanners treat it like the portal/supplier realm guards)."""
    p = await resolve(db, request)
    if p is None or p.kind != "service":
        raise _unauthorized("A service-account Bearer token is required.")
    from app.core.tenant_context import current_company_id
    current_company_id.set(p.service.company_id)
    await db.commit()   # the next transaction of this session starts inside the service account's company (row-level security)
    return p


def require_service_scope(scope: str):
    async def _dep(p: Principal = Depends(get_service_principal)) -> Principal:
        if scope not in p.scopes:
            raise HTTPException(403, detail=f"The service account lacks the scope {scope}.")
        return p
    return _dep


def step_up_satisfied(request: Request, user_id: str, action: str) -> bool:
    """A fresh second factor for this request: IdP MFA claims on a Bearer token, or the TOTP step-up token of a cookie session."""
    p = getattr(request.state, "bearer", None)
    max_age = int(_cfg("STEP_UP_MAX_AGE_SECONDS", 300))
    if p is not None and p.kind == "user" and p.claims:
        c = p.claims
        acr_ok = str(c.get("acr", "")) in set(_cfg("IDP_MFA_ACR", ("mfa", "urn:povu:acr:mfa")))
        amr_ok = bool(SECOND_FACTORS & {str(a).lower() for a in (c.get("amr") or [])})
        fresh = isinstance(c.get("auth_time"), (int, float)) and time.time() - c["auth_time"] <= max_age
        return (acr_ok or amr_ok) and fresh
    raw = request.headers.get("x-step-up-token")
    if raw:
        from app.core.totp import decode_stepup_token
        data = decode_stepup_token(raw)
        return bool(data) and data.get("uid") == str(user_id) and data.get("action") == action
    return False


def require_step_up(request: Request, user, action: str) -> None:
    if not step_up_satisfied(request, str(user.id), action):
        max_age = int(_cfg("STEP_UP_MAX_AGE_SECONDS", 300))
        raise HTTPException(401, detail={"code": "step_up_required", "message": "Confirm this action with a second factor."},
                            headers={"WWW-Authenticate": f'Bearer error="insufficient_user_authentication", max_age={max_age}'})
