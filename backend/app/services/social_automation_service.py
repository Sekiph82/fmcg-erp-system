"""M56.S04.T001 Instagram comment-to-DM automation: a keyword comment on the company's own post gets one private reply.

Ported to Python from CampaignCue (github.com/anishraj, instagram-comment-to-dm, MIT licence):
- lib/utils/keyword-matcher.ts  → strip_special(), match_keywords() (here Unicode-aware: Turkish İ/ı fold, Swahili words)
- lib/meta/client.ts            → the private reply POST /{ig-id}/messages {recipient: {comment_id}} and the Graph error map
                                  (190 re-authorize; 4/17/368 rate limit; 10/100/200 permission)
- lib/queue/dm-worker.ts        → one log row per (automation, comment); PENDING/SENT/FAILED/SKIPPED_*; reserve the hourly slot,
                                  release it on failure; 3 requeues with backoff, then SKIPPED_RATE_LIMIT
- lib/utils/rate-limiter.ts     → the atomic Redis reserve (Lua), per Instagram account
- lib/tracking/message.ts       → {username}/{link} merge tags and the tracked link
  MIT License, Copyright (c) 2026 Anish Raj. Permission is hereby granted, free of charge, to any person obtaining a copy of
  this software and associated documentation files (the "Software"), to deal in the Software without restriction, including
  without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the
  Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above
  copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.

ERP rules on top: the automation is LIVE only after a second editor approved its exact content (marketing_send_guard,
kind SOCIAL_DM) and the brand-claim check found no error; nothing is sent while SOCIAL_DM_AUTOMATION_ENABLED is off (kill
switch, also per company: pause_all). Meta rules: own posts only (the account's own webhook), once per comment, within
7 days of the comment. Opted-out authors are never messaged. Each automation has a daily cap. The commenter becomes a CRM
lead (source detail "IG comment") after a sent reply. Sends go through provider_client (simulator: tests/provider_sim/social_app).
"""
from __future__ import annotations

import logging
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.provider_http import provider_client
from app.models.crm import SocialChannel
from app.models.social_automation import SocialAutomation, SocialDMLog

logger = logging.getLogger(__name__)
KIND = "SOCIAL_DM"
WINDOW = timedelta(days=7)                       # Meta: a private reply only within 7 days of the comment
BACKOFF = (timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=45))
MAX_REQUEUES = 3
HOLD = timedelta(minutes=5)                      # kill switch on / token to renew / not connected: look again later
TOKEN_ERRORS, RATE_ERRORS, PERMISSION_ERRORS = {190}, {4, 17, 368}, {10, 100, 200}

# ── keyword matcher (keyword-matcher.ts) ────────────────────────────────────

def strip_special(text: str) -> str:
    """Emoji and punctuation become spaces, runs of spaces collapse; letters of every script and digits stay."""
    t = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]|_", " ", t)).strip()


def fold(text: str) -> str:
    """Case fold that treats Turkish İ/I/ı/i as one letter, so FİYAT, FIYAT and fiyat match (people often type without ı)."""
    return strip_special(text).replace("İ", "i").lower().replace("ı", "i")


def match_keywords(text: str, keywords: list[str], whole_word: bool = True) -> Optional[str]:
    """The first keyword found in the comment (OR logic), else None."""
    t = fold(text)
    if not t:
        return None
    for kw in keywords or []:
        k = fold(kw)
        if not k:
            continue
        if (re.search(rf"(?<!\w){re.escape(k)}(?!\w)", t) if whole_word else k in t):
            return kw
    return None


# ── message (tracking/message.ts) ───────────────────────────────────────────

def new_slug() -> str:
    return secrets.token_urlsafe(9)


def tracked_url(a: SocialAutomation, log_id) -> str:
    return f"{settings.PUBLIC_API_URL.rstrip('/')}/api/v1/public/social/r/{a.link_slug}?d={log_id}"


def render(a: SocialAutomation, username: Optional[str], log_id) -> str:
    msg = re.sub(r"\{username\}", lambda _: username or "there", a.message, flags=re.I)
    if not a.link_url:
        return msg
    url = tracked_url(a, log_id)
    if re.search(r"\{link\}", msg, re.I):
        return re.sub(r"\{link\}", lambda _: url, msg, flags=re.I)
    return msg.replace(a.link_url, url)


def content(a: SocialAutomation) -> dict:
    """What the second editor approves; any change needs a new approval."""
    return {"channel_id": str(a.channel_id), "media_ids": list(a.media_ids or []), "keywords": list(a.keywords or []),
            "whole_word": bool(a.whole_word), "message": a.message, "link_url": a.link_url, "daily_cap": int(a.daily_cap)}


# ── hourly reserve (rate-limiter.ts) ────────────────────────────────────────

_RESERVE = """
local current = tonumber(redis.call("GET", KEYS[1]) or "0")
if current >= tonumber(ARGV[1]) then return {0, current} end
local n = redis.call("INCR", KEYS[1])
if n == 1 then redis.call("EXPIRE", KEYS[1], tonumber(ARGV[2])) end
return {1, n}
"""
_RELEASE = """
local n = tonumber(redis.call("GET", KEYS[1]) or "0")
if n > 0 then return redis.call("DECR", KEYS[1]) end
return 0
"""


def rate_key(ch: SocialChannel) -> str:
    return f"social_dm:hour:{ch.external_id}"


def hourly_cap(ch: SocialChannel) -> int:
    own = str((ch.options or {}).get("dm_hourly_cap") or "")
    cap = int(settings.SOCIAL_DM_HOURLY_CAP)
    return min(cap, int(own)) if own.isdigit() and int(own) > 0 else cap   # a company may set a lower cap, never a higher one


async def reserve(ch: SocialChannel) -> bool:
    """Atomic check + count; False when the hour is full or Redis cannot be reached (fail closed: the job is requeued)."""
    from app.core.rate_limit import get_redis
    r = get_redis()
    if r is None:
        return False
    try:
        ok, _ = await r.eval(_RESERVE, 1, rate_key(ch), hourly_cap(ch), 3600)
        return bool(int(ok))
    except Exception:
        return False


async def release(ch: SocialChannel) -> None:
    from app.core.rate_limit import get_redis
    r = get_redis()
    if r is not None:
        try:
            await r.eval(_RELEASE, 1, rate_key(ch))
        except Exception:
            pass


# ── intake (webhook) ────────────────────────────────────────────────────────

def _ts(v) -> datetime:
    if str(v or "").isdigit():
        return datetime.fromtimestamp(int(v), timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00").replace("+0000", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


async def on_meta(db: AsyncSession, payload: dict, now: Optional[datetime] = None) -> int:
    """Instagram `comments` changes of a registered account → one log row per matching LIVE automation (dedupe on comment)."""
    if payload.get("object") != "instagram":
        return 0
    from app.services import social_listening as sl
    now = now or datetime.now(timezone.utc)
    queued = 0
    for entry in payload.get("entry", []):
        ch = (await db.execute(select(SocialChannel).where(SocialChannel.network == "instagram",
                                                           SocialChannel.external_id == str(entry.get("id"))))).scalar_one_or_none()
        if ch is None:
            continue
        autos = (await db.execute(select(SocialAutomation).where(SocialAutomation.channel_id == ch.id,
                                                                 SocialAutomation.status == "LIVE")
                                  .order_by(SocialAutomation.created_at))).scalars().all()
        for chg in entry.get("changes", []):
            v = chg.get("value") or {}
            author = v.get("from") or {}
            if chg.get("field") != "comments" or not v.get("id") or str(author.get("id")) == ch.external_id:
                continue                                    # not a comment, or our own reply
            media = str((v.get("media") or {}).get("id") or "")
            at = _ts(v.get("timestamp") or v.get("created_time"))
            for a in autos:
                if a.media_ids and media not in a.media_ids:
                    continue
                kw = match_keywords(v.get("text") or "", a.keywords, a.whole_word)
                if kw is None:
                    continue
                status = ("SKIPPED_TOO_OLD" if now - at > WINDOW else
                          "SKIPPED_OPTED_OUT" if await sl.is_opted_out(db, "instagram", author.get("username")) else "PENDING")
                res = await db.execute(insert(SocialDMLog).values(
                    automation_id=a.id, comment_id=str(v["id"])[:120], media_id=media[:120] or None,
                    commenter_id=str(author.get("id") or "")[:120] or None, commenter_name=(author.get("username") or "")[:200] or None,
                    comment_text=(v.get("text") or "")[:2000], commented_at=at, matched_keyword=kw[:120], status=status,
                    next_attempt_at=now if status == "PENDING" else None).on_conflict_do_nothing())
                queued += bool(res.rowcount) and status == "PENDING"
    return queued


# ── worker (dm-worker.ts) ───────────────────────────────────────────────────

def _graph_error(r: httpx.Response) -> tuple[Optional[int], str]:
    try:
        body = r.json()
    except ValueError:
        body = {}
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return (None, "") if r.status_code < 400 else (r.status_code, f"HTTP {r.status_code}")
    code = err.get("code")
    return (int(code) if isinstance(code, int) or str(code).isdigit() else r.status_code), str(err.get("message") or "")[:200]


def _requeue_or_skip(log: SocialDMLog, now: datetime, why: str) -> str:
    if log.requeues >= MAX_REQUEUES:
        log.status, log.next_attempt_at, log.error = "SKIPPED_RATE_LIMIT", None, "Hourly Instagram DM limit reached"
        return "skipped"
    log.next_attempt_at = now + BACKOFF[log.requeues]
    log.requeues += 1
    log.error = why
    return "requeued"


async def _sent_today(db: AsyncSession, a: SocialAutomation, now: datetime) -> int:
    return (await db.execute(select(func.count()).select_from(SocialDMLog).where(
        SocialDMLog.automation_id == a.id, SocialDMLog.status == "SENT", SocialDMLog.sent_at >= now - timedelta(days=1)))).scalar_one()


async def _lead(db: AsyncSession, log: SocialDMLog, a: SocialAutomation) -> None:
    """The commenter becomes (or stays) one CRM lead, attributed to the automation and keyword."""
    if log.commenter_id:
        prev = (await db.execute(select(SocialDMLog.lead_id).join(SocialAutomation, SocialAutomation.id == SocialDMLog.automation_id)
                                 .where(SocialDMLog.commenter_id == log.commenter_id, SocialDMLog.lead_id.isnot(None),
                                        SocialAutomation.channel_id == a.channel_id).limit(1))).scalar_one_or_none()
        if prev:
            log.lead_id = prev
            return
    from app.models.crm import CRMRecord, CRMRecordType, CRMSourceType
    from app.services.crm_pipeline_service import _next_lead_code
    name = log.commenter_name or f"Instagram user {(log.commenter_id or '')[-4:]}"
    async with db.begin_nested():
        lead = CRMRecord(record_type=CRMRecordType.LEAD, lead_code=await _next_lead_code(db), company_name=f"@{name} (Instagram)"[:200],
                         contact_person_name=name[:200], source_type=CRMSourceType.INBOUND,
                         source_detail=f"IG comment: {a.name} | keyword={log.matched_keyword} | comment={log.comment_id}"[:200],
                         notes=(log.comment_text or "")[:2000] or None, created_by="ig-comment", activities=[], interest_lines=[])
        db.add(lead)
        await db.flush()
    log.lead_id = lead.id


async def send_one(db: AsyncSession, log: SocialDMLog, a: SocialAutomation, ch: SocialChannel, now: datetime) -> str:
    from app.services import social_listening as sl
    if not settings.SOCIAL_DM_AUTOMATION_ENABLED or (ch.options or {}).get("reauth_required"):
        return "held"                                   # kill switch / token to renew: the job waits, nothing is lost
    if a.status != "LIVE":
        log.status, log.next_attempt_at = "SKIPPED_PAUSED", None
        return "skipped"
    if now - log.commented_at > WINDOW:
        log.status, log.next_attempt_at = "SKIPPED_TOO_OLD", None
        return "skipped"
    if await sl.is_opted_out(db, "instagram", log.commenter_name):
        log.status, log.next_attempt_at = "SKIPPED_OPTED_OUT", None
        return "skipped"
    if await _sent_today(db, a, now) >= a.daily_cap:
        log.status, log.next_attempt_at, log.error = "SKIPPED_DAILY_CAP", None, f"Daily cap of {a.daily_cap} reached"
        return "skipped"
    if not settings.META_PAGE_ACCESS_TOKEN:
        log.error = "Instagram is not connected (META_PAGE_ACCESS_TOKEN)"
        return "held"
    if not await reserve(ch):
        return _requeue_or_skip(log, now, "Hourly limit reached; retry scheduled")
    log.attempts += 1
    url = f"{settings.META_ADS_API_URL.rstrip('/')}/{settings.META_ADS_API_VERSION}/{ch.external_id}/messages"
    try:
        async with provider_client() as c:
            r = await c.post(url, json={"recipient": {"comment_id": log.comment_id}, "message": {"text": render(a, log.commenter_name, log.id)}},
                             headers={"Authorization": f"Bearer {settings.META_PAGE_ACCESS_TOKEN}"})
    except httpx.TimeoutException:
        log.status, log.next_attempt_at = "FAILED", None   # Meta may have sent it: never risk a second DM
        log.error = "No answer from Instagram; not retried so the commenter never gets two messages"
        return "failed"
    except httpx.TransportError as e:
        await release(ch)
        if log.attempts >= MAX_REQUEUES:
            log.status, log.next_attempt_at, log.error = "FAILED", None, f"Instagram unreachable: {type(e).__name__}"
            return "failed"
        log.next_attempt_at, log.error = now + BACKOFF[log.attempts - 1], f"Instagram unreachable: {type(e).__name__}"
        return "retry"
    code, msg = _graph_error(r)
    if code is None:
        log.status, log.next_attempt_at, log.error = "SENT", None, None
        log.sent_at = now
        try:
            log.message_id = str((r.json() or {}).get("message_id") or "")[:120] or None
        except ValueError:
            log.message_id = None
        try:                                    # M56 gate: the DM is out; a lead failure must not roll the SENT state back
            async with db.begin_nested():
                await _lead(db, log, a)
        except Exception:                       # noqa: BLE001
            logger.exception("lead for sent DM %s not created", log.id)
        return "sent"
    await release(ch)
    if code in TOKEN_ERRORS:
        ch.options = {**(ch.options or {}), "reauth_required": True}
        flag_modified(ch, "options")
        log.error = "Instagram token expired: re-authorize the channel (the reply is kept and sent afterwards)"
        log.attempts -= 1
        return "held"
    if code in RATE_ERRORS:
        return _requeue_or_skip(log, now, f"Instagram rate limit ({code}); retry scheduled")
    log.status, log.next_attempt_at = "FAILED", None
    log.error = (f"Missing Instagram permission ({code}): {msg}" if code in PERMISSION_ERRORS else f"Instagram error {code}: {msg}")[:300]
    return "failed"


async def process_due(db: AsyncSession, now: Optional[datetime] = None, limit: int = 100) -> dict:
    """Hub tick (once per company): send the PENDING replies whose time has come."""
    now = now or datetime.now(timezone.utc)
    out: dict = {}
    for _ in range(limit):                              # claim one row at a time (other workers skip it), commit, next
        row = (await db.execute(select(SocialDMLog, SocialAutomation, SocialChannel)
                                .join(SocialAutomation, SocialAutomation.id == SocialDMLog.automation_id)
                                .join(SocialChannel, SocialChannel.id == SocialAutomation.channel_id)
                                .where(SocialDMLog.status == "PENDING", SocialDMLog.next_attempt_at <= now)
                                .order_by(SocialDMLog.next_attempt_at).limit(1)
                                .with_for_update(of=SocialDMLog, skip_locked=True))).first()
        if row is None:
            break
        log, a, ch = row
        res = await send_one(db, log, a, ch, now)
        if res == "held":
            log.next_attempt_at = now + HOLD
        out[res] = out.get(res, 0) + 1
        await db.commit()                               # one commit per reply: a crash never resends a SENT one
    return out


async def pause_all(db: AsyncSession) -> int:
    """Company kill switch: every LIVE automation is paused (each must be resumed on its own)."""
    rows = (await db.execute(select(SocialAutomation).where(SocialAutomation.status == "LIVE"))).scalars().all()
    for a in rows:
        a.status = "PAUSED"
    return len(rows)


async def stats(db: AsyncSession, a: SocialAutomation) -> dict:
    by = dict((await db.execute(select(SocialDMLog.status, func.count()).where(SocialDMLog.automation_id == a.id)
                                .group_by(SocialDMLog.status))).all())
    kws = (await db.execute(select(SocialDMLog.matched_keyword, func.count()).where(SocialDMLog.automation_id == a.id)
                            .group_by(SocialDMLog.matched_keyword).order_by(func.count().desc()).limit(5))).all()
    sent = by.get("SENT", 0)
    return {"sent": sent, "failed": by.get("FAILED", 0), "pending": by.get("PENDING", 0),
            "skipped": sum(n for s, n in by.items() if s.startswith("SKIPPED_")), "clicks": a.clicks,
            "ctr": round(a.clicks / sent * 100, 1) if sent else 0.0, "top_keywords": [{"keyword": k, "count": n} for k, n in kws if k]}
