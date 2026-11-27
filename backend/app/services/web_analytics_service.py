"""First-party website analytics (M44.S01.T009).

Privacy rules:
- Nothing is stored without the visitor's analytics consent (the SDK asks first; the collector checks again).
- The browser's random visitor/session ids are stored only as keyed hashes; no IP address, no user agent, no full
  referrer URL, no query string (only the three UTM fields are kept).
- Bots, crawlers and headless browsers are dropped. A client event id makes retries count once. One visitor can send
  at most MAX_EVENTS_PER_HOUR events; more are dropped.
- A visitor is linked to an e-mail address only when they gave marketing consent and typed the address themselves.
- Events are deleted after WEB_ANALYTICS_RETENTION_DAYS; a visitor can ask for their own events to be deleted.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlsplit

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.crm import WebConsent, WebEvent, WebIdentity
from app.models.m47_automation import WebEventDefinition, WebEventProperty

KINDS = ("PAGE", "FORM", "CTA", "CUSTOM")
BOT_RE = re.compile(r"bot|crawl|spider|slurp|headless|preview|lighthouse|pingdom|monitor|curl|wget|python-requests", re.I)
MAX_EVENTS_PER_HOUR = 300


def hashed(kind: str, raw: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"web:{kind}:{raw}".encode(), hashlib.sha256).hexdigest()


def clean_path(path: str) -> str:
    p = urlsplit(path or "/").path or "/"
    return re.sub(r"[^\w\-./~%]", "", p)[:300] or "/"


def referrer_host(ref: Optional[str]) -> Optional[str]:
    host = urlsplit(ref or "").hostname
    return host[:200] if host else None


async def record_consent(db: AsyncSession, visitor: str, analytics: bool, marketing: bool) -> None:
    vh = hashed("v", visitor)
    db.add(WebConsent(visitor_hash=vh, analytics=analytics, marketing=marketing, decided_at=datetime.now(timezone.utc)))
    if not marketing:   # withdrawing marketing consent unlinks the visitor from their e-mail (M44 review)
        await db.execute(delete(WebIdentity).where(WebIdentity.visitor_hash == vh))


async def _latest_consent(db: AsyncSession, vh: str) -> Optional[WebConsent]:
    return (await db.execute(select(WebConsent).where(WebConsent.visitor_hash == vh)
                             .order_by(WebConsent.decided_at.desc()).limit(1))).scalars().first()


async def collect(db: AsyncSession, visitor: str, session: str, events: list[dict], user_agent: str = "") -> dict:
    """Store consented, non-bot, not-yet-seen events. Returns counts of what happened."""
    if BOT_RE.search(user_agent or ""):
        return {"stored": 0, "dropped": len(events), "reason": "bot"}
    vh = hashed("v", visitor)
    consent = await _latest_consent(db, vh)
    if consent is None or not consent.analytics:
        return {"stored": 0, "dropped": len(events), "reason": "no analytics consent"}
    now = datetime.now(timezone.utc)
    recent = (await db.execute(select(func.count()).select_from(WebEvent).where(
        WebEvent.visitor_hash == vh, WebEvent.occurred_at > now - timedelta(hours=1)))).scalar_one()
    stored, dropped_props = 0, 0
    defs = await definitions(db) if any(e.get("kind") == "CUSTOM" for e in events) else {}
    for e in events[: max(0, MAX_EVENTS_PER_HOUR - recent)]:
        if e.get("kind") not in KINDS:
            continue
        res = await db.execute(insert(WebEvent).values(
            id=uuid.uuid4(), visitor_hash=vh, session_id=hashed("s", session), event_id=str(e["event_id"])[:64],
            kind=e["kind"], name=(str(e.get("name"))[:100] if e.get("name") else None), path=clean_path(e.get("path", "/")),
            referrer_host=referrer_host(e.get("referrer")),
            utm_source=(e.get("utm_source") or None), utm_medium=(e.get("utm_medium") or None),
            utm_campaign=(e.get("utm_campaign") or None), occurred_at=now,
        ).on_conflict_do_nothing(constraint="uq_web_event_visitor_event").returning(WebEvent.id))
        new_id = res.scalar_one_or_none()
        stored += 1 if new_id else 0
        raw = e.get("properties") or {}
        if new_id and e["kind"] == "CUSTOM" and e.get("name") in defs:   # M47.S01.T008 defined events keep valid props
            props = clean_properties(defs[e["name"]], raw)
            dropped_props += len(raw) - len(props)
            if props:
                await db.execute(insert(WebEventProperty).values(event_id=new_id, properties=props))
        elif new_id:
            dropped_props += len(raw)                                     # undefined event: properties never stored
    return {"stored": stored, "dropped": len(events) - stored, "dropped_properties": dropped_props}


async def identify(db: AsyncSession, visitor: str, email: str, verified: bool = False) -> bool:
    """Link the visitor to an e-mail only with marketing consent on record. A typed address is UNVERIFIED (anybody can
    type anybody's address); ``verified`` is passed only by a flow that proved it (a signed-in portal user's own
    e-mail). Re-identifying with the same address keeps an earlier verification; a different address drops it."""
    vh = hashed("v", visitor)
    consent = await _latest_consent(db, vh)
    if consent is None or not consent.marketing:
        return False
    from sqlalchemy import case
    e, now = email.strip().lower()[:254], datetime.now(timezone.utc)
    keep = now if verified else case((WebIdentity.email == e, WebIdentity.verified_at), else_=None)
    await db.execute(insert(WebIdentity).values(visitor_hash=vh, email=e, linked_at=now, verified_at=now if verified else None)
                     .on_conflict_do_update(index_elements=["company_id", "visitor_hash"],
                                            set_={"email": e, "linked_at": now, "verified_at": keep}))
    return True


async def verified_email(db: AsyncSession, visitor: Optional[str]) -> Optional[str]:
    """The visitor's linked e-mail when it is verified and marketing consent still stands, else None."""
    if not visitor:
        return None
    vh = hashed("v", visitor)
    consent = await _latest_consent(db, vh)
    ident = await db.get(WebIdentity, vh, populate_existing=True)   # the upsert above bypasses the identity map
    if consent is None or not consent.marketing or ident is None or ident.verified_at is None:
        return None
    return ident.email


async def forget(db: AsyncSession, visitor: str) -> int:
    """Visitor's own erase request: events, identity and consent log go."""
    vh = hashed("v", visitor)
    n = (await db.execute(delete(WebEvent).where(WebEvent.visitor_hash == vh))).rowcount or 0
    await db.execute(delete(WebIdentity).where(WebIdentity.visitor_hash == vh))
    await db.execute(delete(WebConsent).where(WebConsent.visitor_hash == vh))
    from app.models.cms import CmsExperimentEvent   # M46 experiment attribution goes with the visitor's other data
    await db.execute(delete(CmsExperimentEvent).where(CmsExperimentEvent.visitor_hash == vh))
    return n


async def purge_expired(db: AsyncSession, now: Optional[datetime] = None) -> int:
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=settings.WEB_ANALYTICS_RETENTION_DAYS)
    n = (await db.execute(delete(WebEvent).where(WebEvent.occurred_at < cutoff))).rowcount or 0
    # identities and consent records of visitors with no event left in the retention window go too (M44 review)
    stale = select(WebEvent.visitor_hash).where(WebEvent.occurred_at >= cutoff)
    await db.execute(delete(WebIdentity).where(WebIdentity.visitor_hash.not_in(stale)))
    await db.execute(delete(WebConsent).where(WebConsent.decided_at < cutoff, WebConsent.visitor_hash.not_in(stale)))
    from app.models.cms import CmsExperimentEvent   # M47.S01.T006: experiment attribution follows the same retention
    await db.execute(delete(CmsExperimentEvent).where(CmsExperimentEvent.created_at < cutoff))
    return n


async def _events(db: AsyncSession, since: datetime, limit: int = 200_000) -> list[WebEvent]:
    # ponytail: reports scan raw events in Python; move to SQL aggregates / rollup table if traffic passes ~200k/period
    return list((await db.execute(select(WebEvent).where(WebEvent.occurred_at >= since)
                                  .order_by(WebEvent.occurred_at).limit(limit))).scalars().all())


async def summary(db: AsyncSession, days: int) -> dict:
    # M52.S01.T005: SQL aggregates (was: load up to 200k events and count in Python, 1.5 s at 45k events and silently capped at 200k)
    W = WebEvent
    inp = W.occurred_at >= datetime.now(timezone.utc) - timedelta(days=days)
    visitors, sessions, page_views = (await db.execute(
        select(func.count(func.distinct(W.visitor_hash)), func.count(func.distinct(W.session_id)),
               func.count().filter(W.kind == "PAGE")).where(inp))).one()
    n = func.count().label("n")
    top_pages = [(p, c) for p, c in (await db.execute(select(W.path, n).where(inp, W.kind == "PAGE").group_by(W.path)
                                                      .order_by(n.desc(), W.path).limit(10))).all()]
    events = [(f"{k}:{nm}", c) for k, nm, c in (await db.execute(select(W.kind, W.name, n).where(inp, W.kind != "PAGE")
                                                                  .group_by(W.kind, W.name).order_by(n.desc(), W.kind, W.name).limit(10))).all()]
    first = (select(W.visitor_hash, func.coalesce(func.nullif(W.utm_source, ""), case(
                 (func.coalesce(W.referrer_host, "") != "", func.concat("referral:", W.referrer_host)), else_="direct")).label("src"))
             .where(inp).distinct(W.visitor_hash).order_by(W.visitor_hash, W.occurred_at).subquery())
    sources = [(s, c) for s, c in (await db.execute(select(first.c.src, func.count().label("n")).group_by(first.c.src)
                                                    .order_by(func.count().desc(), first.c.src).limit(10))).all()]
    return {"visitors": visitors, "sessions": sessions, "page_views": page_views,
            "top_pages": top_pages, "sources": sources, "events": events,
            "identified_visitors": (await db.execute(select(func.count()).select_from(WebIdentity))).scalar_one(),
            "note": "Consented visitors only; bots dropped. Sources are first touch in the period."}


async def funnel(db: AsyncSession, steps: list[str], days: int) -> list[dict]:
    """Visitors reaching each step in order (a step is a page path or KIND:name)."""
    evs = await _events(db, datetime.now(timezone.utc) - timedelta(days=days))
    per: dict[str, list[WebEvent]] = defaultdict(list)
    for e in evs:
        per[e.visitor_hash].append(e)

    def match(e: WebEvent, step: str) -> bool:
        return e.path == step if step.startswith("/") else f"{e.kind}:{e.name}" == step

    reached = [0] * len(steps)
    for seq in per.values():
        i = 0
        for e in seq:
            if i < len(steps) and match(e, steps[i]):
                reached[i] += 1
                i += 1
    return [{"step": s, "visitors": n, "of_previous": (round(n / reached[i - 1], 3) if i and reached[i - 1] else None)}
            for i, (s, n) in enumerate(zip(steps, reached))]


async def journey(db: AsyncSession, email: str) -> dict:
    """An identified contact's website journey (all their linked visitor ids), with first-touch source."""
    vhs = list((await db.execute(select(WebIdentity.visitor_hash).where(WebIdentity.email == email.strip().lower()))).scalars())
    if not vhs:
        return {"email": email, "linked": False, "events": [], "first_touch": None}
    evs = list((await db.execute(select(WebEvent).where(WebEvent.visitor_hash.in_(vhs)).order_by(WebEvent.occurred_at)
                                 .limit(500))).scalars())
    ft = evs[0] if evs else None
    return {"email": email, "linked": True,
            "first_touch": ({"source": ft.utm_source or ft.referrer_host or "direct", "medium": ft.utm_medium,
                             "campaign": ft.utm_campaign, "at": ft.occurred_at.isoformat()} if ft else None),
            "events": [{"at": e.occurred_at.isoformat(), "kind": e.kind, "name": e.name, "path": e.path} for e in evs]}


async def deal_journey(db: AsyncSession, record_id: uuid.UUID) -> dict:
    """Deal-level web journey (M45.S01.T024): the merged journeys of the contacts associated with the deal."""
    from app.models.crm import CRMContact, CRMContactAssociation
    emails = sorted({e for e in (await db.execute(select(CRMContact.email).join(
        CRMContactAssociation, CRMContactAssociation.contact_id == CRMContact.id).where(
        CRMContactAssociation.object_type == "crm_record", CRMContactAssociation.object_id == record_id,
        CRMContact.email.is_not(None)))).scalars()})
    per = [await journey(db, e) for e in emails]
    events = sorted(({**ev, "email": j["email"]} for j in per for ev in j["events"]), key=lambda x: x["at"])
    firsts = [j["first_touch"] for j in per if j["first_touch"]]
    return {"record_id": str(record_id), "contacts": len(emails), "linked": sum(1 for j in per if j["linked"]),
            "first_touch": min(firsts, key=lambda f: f["at"]) if firsts else None, "events": events[:500]}


# ── M47.S01.T008 custom web-event definitions ───────────────────────────────────

PROP_TYPES = ("string", "number", "boolean")
NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
PROP_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def validate_definition(name: str, properties) -> tuple[str, dict]:
    name = (name or "").strip()
    if not NAME_RE.fullmatch(name):
        raise ValueError("Event name: 1-100 letters, digits, _ . : - (no spaces).")
    if not isinstance(properties, dict) or len(properties) > 20:
        raise ValueError("Properties must be an object of at most 20 entries.")
    for k, t in properties.items():
        if not PROP_RE.fullmatch(str(k)) or t not in PROP_TYPES:
            raise ValueError(f"Property {k!r}: lowercase name (a-z, 0-9, _) and type string, number or boolean.")
    return name, dict(properties)


async def definitions(db: AsyncSession) -> dict[str, dict]:
    """Active definitions: name -> {property: type}."""
    return {d.name: d.properties or {} for d in (await db.execute(
        select(WebEventDefinition).where(WebEventDefinition.active.is_(True)))).scalars()}


def clean_properties(allowed: dict, raw) -> dict:
    """Keep only defined properties whose value has the defined type (unknown or mistyped ones are dropped)."""
    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else []):
        t = allowed.get(k)
        if t == "boolean" and isinstance(v, bool):
            out[k] = v
        elif t == "number" and isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e15:
            out[k] = v
        elif t == "string" and isinstance(v, str):
            out[k] = v[:200]
    return out


# ── M47.S01.T011 event tags (point-and-click tagging) ───────────────────────────────────────────────────────────
TAG_SELECTOR_BAD = re.compile(r"[<{};@]|url\(|expression\(", re.I)   # ">" is the child combinator; "\" comes from CSS.escape


async def event_tags(db: AsyncSession, active_only: bool = False) -> list[dict]:
    from app.models.customer_intel import CISetting
    from app.models.m47_automation import WebEventDefinition
    row = await db.get(CISetting, "web_tags")
    rules = list((row.value or {}).get("rules", [])) if row else []
    if active_only:
        active = set((await db.execute(select(WebEventDefinition.name).where(WebEventDefinition.active.is_(True)))).scalars())
        rules = [r for r in rules if r.get("event") in active]
    return [{"selector": r["selector"], "event": r["event"]} for r in rules]


async def save_event_tags(db: AsyncSession, rules: list[dict], by: str) -> list[dict]:
    """Each tag maps a CSS selector to an ACTIVE event definition; selectors are plain CSS (no markup or at-rules)."""
    from app.models.customer_intel import CISetting
    from app.models.m47_automation import WebEventDefinition
    defined = set((await db.execute(select(WebEventDefinition.name).where(WebEventDefinition.active.is_(True)))).scalars())
    clean = []
    for r in rules:
        sel, ev = str(r.get("selector") or "").strip(), str(r.get("event") or "").strip()
        if not sel or len(sel) > 200 or TAG_SELECTOR_BAD.search(sel):
            raise ValueError(f"Not a plain CSS selector: {sel[:60]!r}")
        if ev not in defined:
            raise ValueError(f"Define the event {ev!r} first (Web analytics → Event definitions)")
        clean.append({"selector": sel, "event": ev})
    row = await db.get(CISetting, "web_tags")
    if row is None:
        db.add(CISetting(key="web_tags", value={"rules": clean}, updated_by=by))
    else:
        row.value = {"rules": clean}
        row.updated_by = by
    return clean
