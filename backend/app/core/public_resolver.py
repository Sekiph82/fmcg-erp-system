"""Explicit company resolution for requests without a staff session (M52.S01.T017 remediation H3).

Before ANY handler query runs, the company is worked out from what the request itself proves: a globally unique token or slug row, the
provider's own record id (webhooks, callbacks), the site's domain (Host / Origin), or the signed realm cookie. The lookup runs in a
SECURITY DEFINER functions; the handler then runs as that company with no bypass at all. Nothing found: a single-company
installation uses its only company (unchanged behaviour); a multi-company installation gets an empty context (the nil company), so the
route sees no data and writes nothing. docs/MULTI_COMPANY.md lists every rule.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import uuid
from typing import Awaitable, Callable, Optional
from urllib.parse import urlparse

from fastapi import Request
from sqlalchemy import text

logger = logging.getLogger(__name__)
NIL = uuid.UUID(int=0)
API = "/api/v1"

Resolver = Callable[[Request, "re.Match", object], Awaitable[Optional[uuid.UUID]]]
RULES: list[tuple[re.Pattern, Optional[Resolver], str]] = []   # (path regex, resolver or None = global, human description)


def sha256(v: str) -> str:
    return hashlib.sha256((v or "").encode()).hexdigest()


async def _unique(db, table: str, col: str, value) -> Optional[uuid.UUID]:
    """The one company owning `table.col = value` (SECURITY DEFINER app_resolve_company, allow-listed keys only); None when absent or
    ambiguous (two companies hold the same value). The application role itself cannot read other companies' rows."""
    if value in (None, ""):
        return None
    try:
        rows = (await db.execute(text("SELECT app_resolve_company(:t, :c, :v)"), {"t": table, "c": col, "v": str(value)})).scalar() or []
    except Exception:   # noqa: BLE001
        await db.rollback()
        return None
    return rows[0] if len(rows) == 1 else None


async def _single(db) -> Optional[uuid.UUID]:
    rows = (await db.execute(text("SELECT id FROM companies WHERE is_active LIMIT 2"))).scalars().all()
    return rows[0] if len(rows) == 1 else None


def _hosts(request: Request) -> list[str]:
    out = []
    for h in (request.headers.get("origin"), request.headers.get("referer"), request.headers.get("x-forwarded-host"), request.headers.get("host")):
        if not h:
            continue
        host = (urlparse(h).hostname if "//" in h else h.split(":")[0]) or ""
        if host:
            out.append(host.lower())
    return out


async def _by_host(db, request: Request) -> Optional[uuid.UUID]:
    hosts = _hosts(request)
    if not hosts:
        return None
    rows = (await db.execute(text("SELECT app_company_by_domain(:h)"), {"h": hosts})).scalar() or []
    return rows[0] if len(rows) == 1 else None


def _find(obj, keys) -> list:
    """Every value stored under one of `keys` anywhere in a parsed JSON body."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys and isinstance(v, (str, int)):
                found.append(str(v))
            else:
                found += _find(v, keys)
    elif isinstance(obj, list):
        for v in obj:
            found += _find(v, keys)
    return found


async def _json(request: Request):
    try:
        return json.loads((await request.body()) or b"{}")
    except ValueError:
        return {}


async def _form(request: Request) -> dict:
    try:
        return {k: str(v) for k, v in (await request.form()).items()}
    except Exception:   # noqa: BLE001
        return {}


def rule(pattern: str, resolver: Optional[Resolver], doc: str) -> None:
    RULES.append((re.compile(pattern), resolver, doc))


def _path(table: str, col: str, group: int = 1, transform=None) -> Resolver:
    async def r(request, m, db):
        v = m.group(group)
        return await _unique(db, table, col, transform(v) if transform else v)
    return r


def _body(table: str, col: str, keys: tuple, transform=None, form: bool = False) -> Resolver:
    async def r(request, m, db):
        data = await (_form(request) if form else _json(request))
        for v in _find(data, keys):
            cid = await _unique(db, table, col, transform(v) if transform else v)
            if cid:
                return cid
        return None
    return r


def _query(table: str, col: str, name: str, transform=None) -> Resolver:
    async def r(request, m, db):
        v = request.query_params.get(name, "")
        return await _unique(db, table, col, transform(v) if transform else v)
    return r


def _bearer(table: str, col: str) -> Resolver:
    async def r(request, m, db):
        auth = request.headers.get("authorization", "")
        return await _unique(db, table, col, sha256(auth[7:].strip())) if auth.lower().startswith("bearer ") else None
    return r


# ── rules (first match wins) ─────────────────────────────────────────────────────────────────────────────────────────

# Global routes: they read only global tables (users, tokens, SSO) before a company exists; the default company stamps their audit rows.
rule(r"^/(health|metrics|ops/job-heartbeats|auth/|sso/|public/mcp|public/crm-addin/)", None, "global: sign-in, SSO, token APIs (company chosen after authentication)")

# M57.S03.T007 signed artifact download (M60: and the signed upload / chunk / status / complete links): the artifact row's company (the HMAC signature is checked by the handler)
rule(r"^/ecosystem/artifacts/(?:download|upload)/([0-9a-fA-F-]{36})(?:/complete)?$", _path("ecosystem_artifacts", "id"), "artifact id in the signed link")

# portal / supplier realm sign-in: the person's e-mail (ambiguous across companies -> closed)
rule(r"^/portal-self/auth/", _body("portal_users", "email", ("email", "username", "login"), transform=lambda v: v.strip().lower()),
     "portal sign-in: the person's e-mail (unique across companies)")


def _e164(v: str) -> str:
    from app.models.portal import phone_e164
    return phone_e164(v)


rule(r"^/portal-self/connect/otp/", _body("portal_users", "phone_e164", ("phone",), transform=_e164),
     "POVU CONNECT phone sign-in: the partner's phone (unique across companies, else closed)")
rule(r"^/supplier-self/connect/otp/", _body("sp_users", "phone_e164", ("phone",), transform=_e164),
     "POVU CONNECT phone sign-in: the supplier contact's phone (unique across companies, else closed)")
rule(r"^/supplier-self/auth/", _body("sp_users", "email", ("email", "username", "login"), transform=lambda v: v.strip().lower()),
     "supplier sign-in: the person's e-mail (unique across companies)")

rule(r"^/public/lead-forms/([^/]+)", _path("crm_lead_forms", "slug"), "lead form slug (globally unique)")
rule(r"^/public/kb/articles/([^/]+)", _path("kb_articles", "slug"), "KB article slug (globally unique)")
rule(r"^/public/kb/members/articles/([^/]+)", _path("kb_articles", "slug"), "KB article slug (globally unique)")


async def _portal_cookie(request, m, db):
    from app.core.external_auth import COOKIES
    import jwt
    from app.core.config import settings
    tok = request.cookies.get(COOKIES["portal"])
    if not tok:
        return None
    try:
        claims = jwt.decode(tok, settings.SECRET_KEY, algorithms=["HS256"], options={"verify_exp": True})
        return await _unique(db, "portal_users", "id", uuid.UUID(str(claims.get("sub"))))
    except Exception:   # noqa: BLE001
        return None


async def _host_then_portal(request, m, db):
    return await _by_host(db, request) or await _portal_cookie(request, m, db)


rule(r"^/public/kb/(search|members/articles)$", _host_then_portal, "site domain (Host / Origin vs cms_sites.domain) or the portal cookie's company")


async def _site_by_key(request, m, db):
    """CMS site: its domain first; else its key when only ONE company has that key (two companies with the same key need the domain)."""
    by_host = await _by_host(db, request)
    if by_host:
        return by_host
    return await _unique(db, "cms_sites", "key", m.group(1))


rule(r"^/public/cms/site/([^/]+)", _site_by_key, "site domain, else the site key when unique across companies")
rule(r"^/public/cms/media/([^/]+)", _path("cms_media", "id"), "CMS media id")
rule(r"^/public/book/manage/([^/]+)", _path("booking_page_bookings", "manage_token_hash", transform=sha256), "booking manage token (SHA-256)")
rule(r"^/public/book/([^/]+)", _path("booking_pages", "slug"), "booking page slug (globally unique)")
rule(r"^/public/calendar/([^/]+?)(?:\.ics)?$", _path("meeting_calendar_feeds", "token_hash", transform=sha256), "calendar feed token (SHA-256)")
rule(r"^/public/nps/([^/]+)", _path("nps_survey_links", "token_hash", transform=sha256), "survey link token (SHA-256)")
rule(r"^/public/documents/([^/]+)", _path("crm_document_links", "token_hash", transform=sha256), "shared quotation token (SHA-256)")
rule(r"^/public/deal-plans/([^/]+)", _path("crm_deal_plans", "share_token_hash", transform=sha256), "deal plan share token (SHA-256)")
rule(r"^/public/cards/([^/]+?)(?:\.vcf)?(?:/photo)?$", _path("employee_business_cards", "slug"), "business card slug (globally unique)")
rule(r"^/public/lp/([^/]+)", _path("crm_landing_pages", "slug"), "landing page slug (globally unique)")
rule(r"^/public/video/([^/]+)", _path("sales_video_messages", "token_hash", transform=sha256), "video message token (SHA-256)")
rule(r"^/public/docs/([^/]+)", _path("doc_share_links", "token_hash", transform=sha256), "shared document token (SHA-256)")
rule(r"^/public/pay/([^/]+)", _path("pay_links", "token_hash", transform=sha256), "payment link token (SHA-256)")
rule(r"^/public/assets/([^/]+)/", _path("documents", "id"), "DAM document id (the URL signature is checked by the handler)")
rule(r"^/public/survey/([^/]+)", _path("sd_surveys", "token_hash", transform=sha256), "service survey token (SHA-256)")
rule(r"^/public/chat/sessions/([^/]+)", _path("crm_chat_sessions", "id"), "chat session id")
rule(r"^/public/crm-workflow-hooks/([^/]+)", _path("crm_workflows", "id"), "workflow id")
rule(r"^/public/data-sync/([^/]+)", _path("ds_syncs", "id"), "data sync id")
rule(r"^/public/media-files/member/([^/]+)", _path("cms_media", "id"), "CMS media id")
rule(r"^/webhooks/inbound/(.+)$", _path("webhook_inbound_endpoints", "endpoint_path"), "inbound endpoint path (globally unique)")
rule(r"^/traceability/blockchain/public/([^/]+)", _path("trace_blockchain_anchors", "public_qr_token"), "QR token (globally unique)")
async def _stripe(request, m, db):
    """checkout.session.*: the Session id (= our tracking id); charge.refunded: the PaymentIntent (= our confirmation code)."""
    data = await _json(request)
    for v in _find(data, ("id",)):
        cid = await _unique(db, "card_payments", "order_tracking_id", v)
        if cid:
            return cid
    for v in _find(data, ("payment_intent",)):
        cid = await _unique(db, "card_payments", "confirmation_code", v)
        if cid:
            return cid
    return None


async def _pesapal(request, m, db):
    """Pesapal IPN: OrderTrackingId in the query (GET IPN) or in the JSON body (POST IPN)."""
    v = request.query_params.get("OrderTrackingId", "")
    if not v and request.method == "POST":
        v = next(iter(_find(await _json(request), ("OrderTrackingId",))), "")
    return await _unique(db, "card_payments", "order_tracking_id", v)


rule(r"^/public/card-ipn/stripe$", _stripe, "Stripe Checkout Session id (= our tracking id) or, for refund events, the PaymentIntent (= our confirmation code); both globally unique")
rule(r"^/public/card-ipn/flutterwave$", _body("card_payments", "order_tracking_id", ("tx_ref",)), "Flutterwave tx_ref (= our tracking id, globally unique)")
rule(r"^/public/card-ipn/", _pesapal, "Pesapal tracking id (globally unique), from the query or a POST IPN's JSON body")
rule(r"^/integrations/oauth/callback", _query("oauth_states", "state", "state"), "OAuth state (globally unique)")


async def _tracking(request, m, db):
    from app.services.crm_engagement_service import parse_token
    parsed = parse_token(m.group(1))
    return await _unique(db, "crm_outbound_messages", "id", parsed[0]) if parsed else None


rule(r"^/public/t/[oc]/([^/]+?)(?:\.gif)?$", _tracking, "signed tracking token carries the outbound message id")


async def _signed_email_token(request, m, db):
    from app.services import crm_outbound_service as o
    t = request.query_params.get("t", "")
    return o.company_from_token(t) if t else None


rule(r"^/public/(unsubscribe|consent-confirm)$", _signed_email_token, "company id inside the signed unsubscribe / confirmation token")


async def _channels(request, m, db):
    return await _bearer("crm_custom_channels", "token_hash")(request, m, db) or await _unique(db, "crm_custom_channels", "key", m.group(1))


rule(r"^/public/channels/([^/]+)", _channels, "channel bearer token (SHA-256), else the channel key when unique")
rule(r"^/public/mail-events/", _body("crm_outbound_messages", "provider_message_id",
                                      ("message-id", "MessageID", "messageId", "message_id", "MessageId", "smtp-id")), "provider message id in the event body")
rule(r"^/public/esign/", _body("esign_envelopes", "provider_ref", ("envelopeId", "envelope_id", "agreementId", "id")), "envelope id in the provider body")
rule(r"^/public/calendar-hooks/google", lambda r, m, db: _unique(db, "calendar_subscriptions", "token_hash",
                                                                 sha256(r.headers.get("x-goog-channel-token", ""))), "Google channel token (SHA-256)")
rule(r"^/public/calendar-hooks/microsoft", _body("calendar_subscriptions", "token_hash", ("clientState",), transform=sha256),
     "Microsoft clientState (SHA-256)")


async def _social(request, m, db):
    ids = _find(await _json(request), ("id", "page_id", "user_id"))
    for v in ids:
        cid = await _unique(db, "social_channels", "external_id", v)
        if cid:
            return cid
    return None


rule(r"^/public/social/(meta|tiktok)", _social, "page / account id in the webhook body (social_channels.external_id)")
rule(r"^/public/social/r/([^/]+)", _path("social_automations", "link_slug"), "tracked link slug of a comment-to-DM reply (globally unique)")
rule(r"^/voice-ai/sessions$", _body("voice_queues", "did", ("did",), lambda v: "".join(c for c in str(v) if c.isdigit())),
     "dialled number of a voice-agent call (voice_queues.did)")
rule(r"^/voice-ai/sessions/([^/]+)/", _path("voice_ai_sessions", "id"), "voice-agent session id (M56.S06.T001)")
rule(r"^/voice-ai/attempts/([^/]+)/", _path("voice_campaign_attempts", "id"), "outbound campaign attempt id (M56.S06.T002)")
rule(r"^/public/sms/inbound/", _body("voice_textbacks", "phone_number", ("From", "from"), form=True), "sender phone of an inbound SMS (voice_textbacks)")


async def _checkout(request, m, db):
    """Daraja callbacks: the CheckoutRequestID in the body, in whichever ledger holds it; else the callback secret of one company."""
    ids = _find(await _json(request), ("CheckoutRequestID", "checkout_request_id", "MerchantRequestID"))
    for v in ids:
        for table, col in (("integration_mpesa_transactions", "checkout_request_id"), ("van_mpesa_payments", "checkout_request_id"),
                           ("mpesa_transactions", "mpesa_request_id")):
            cid = await _unique(db, table, col, v)
            if cid:
                return cid
    return _by_secret("MPESA_CALLBACK_SECRET", request.query_params.get("token", ""))


def _by_secret(attr: str, token: str) -> Optional[uuid.UUID]:
    """The company whose stored credential `attr` equals the secret in the URL (provider-credentials overlays)."""
    from app.core import tenant_context as tc
    from app.core.config import COMPANY_OVERLAYS, settings
    if not token:
        return None
    secrets = {c: ov.get(attr) for c, ov in COMPANY_OVERLAYS.items()}
    default = tc._default_cache["id"]
    if default is not None and not secrets.get(default):   # R6: the default company's overlay entry is its .env secret
        secrets[default] = settings.__dict__.get(attr)   # raw .env value, no per-company overlay indirection
    hits = [c for c, v in secrets.items() if v and hmac.compare_digest(str(v), token)]
    return hits[0] if len(hits) == 1 else None


rule(r"^/integrations/mpesa/reversal-result$", _query("mpesa_transactions", "mpesa_request_id", "cid"), "CheckoutRequestID in the result URL we gave Daraja (?cid=)")
rule(r"^/(integrations|sales|moto-sales)/mpesa/callback", _checkout, "CheckoutRequestID in the body, else the company holding that callback secret")


rule(r"^/dealer-self/mpesa/(?:stk-callback|c2b)/([^/]+)", _path("dealer_mpesa_accounts", "callback_token_hash", transform=sha256),
     "the dealer M-Pesa account holding the token in the callback address (sha256 of it)")


async def _company_c2b(request, m, db):
    return _by_secret("MPESA_CALLBACK_SECRET", request.query_params.get("token", ""))


rule(r"^/dealer-self/mpesa/company-c2b/", _company_c2b, "the company holding that M-Pesa callback secret (company Paybill, dealer pays)")


async def _whatsapp(request, m, db):
    if request.method == "GET":
        token = request.query_params.get("hub.verify_token", "")
        return await _unique(db, "whatsapp_configs", "webhook_verify_token", token)
    for v in _find(await _json(request), ("phone_number_id",)):
        cid = await _unique(db, "whatsapp_configs", "business_phone_id", v)
        if cid:
            return cid
    return None


rule(r"^/whatsapp/webhook", _whatsapp, "phone_number_id in the body / verify token (whatsapp_configs)")
rule(r"^/calls/cc/twilio/webhook", _body("call_logs", "provider_session_id", ("CallSid", "ParentCallSid"), form=True), "CallSid (call_logs)")
async def _voice(request, m, db):
    return _by_secret("VOICE_CALLBACK_SECRET", request.query_params.get("token", ""))


rule(r"^/calls/provider/callback", _voice, "the company holding that voice callback secret")

async def _shop(request, m, db):
    """Web-shop webhooks: the company whose stored webhook token equals ?t= in the URL we gave the platform (one company: its own)."""
    return _by_secret(f"{m.group(1).upper()}_WEBHOOK_TOKEN", request.query_params.get("t", ""))


rule(r"^/public/ecommerce/(shopify|woocommerce)/", _shop, "the company holding that web-shop webhook token (?t=)")

# anything else public: the site's domain
rule(r"^/public/", lambda r, m, db: _by_host(db, r), "site domain (Host / Origin vs cms_sites.domain)")


def describe() -> list[tuple[str, str]]:
    return [(p.pattern, d) for p, _r, d in RULES]


async def resolve(request: Request) -> Optional[uuid.UUID]:
    path = request.url.path
    path = path.split(API, 1)[1] if API in path else path
    for pattern, resolver, _doc in RULES:
        m = pattern.match(path)
        if not m:
            continue
        if resolver is None:
            return None   # global route: default company context
        from app.db.session import AsyncSessionLocal
        try:
            async with AsyncSessionLocal() as db:   # plain application role: only the definer functions see across companies
                return (await resolver(request, m, db)) or (await _single(db))
        except Exception:   # noqa: BLE001
            logger.exception("public company resolution failed for %s", path)
            return NIL
    return None


async def public_scope_dependency(request: Request) -> None:
    """Router dependency of every public / webhook / callback / external-realm route: company first, then the handler (no bypass)."""
    from app.core.tenant_context import current_company_id
    path = request.url.path
    is_global = any(p.match(path.split(API, 1)[1] if API in path else path) and r is None for p, r, _d in RULES)
    cid = await resolve(request)
    current_company_id.set(None if is_global else (cid or NIL))


async def resolve_company_by_row(table: str, col: str, value) -> uuid.UUID:
    """For code outside a request (MQTT messages, realm cookies): company of a row looked up through the definer functions, or the nil company."""
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        return (await _unique(db, table, col, value)) or (await _single(db)) or NIL
