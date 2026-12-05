# Campaign and dialer rules ported in design from AI Native Call Center (Apache-2.0, Copyright 2026 Rason Yang):
# docs/design/10-campaigns.md, internal/campaign (attempt/contact state, retry, window), internal/dialer (write-ahead, admit),
# internal/dayrange. Re-expressed in Python for the ERP; no code copied verbatim.
"""Outbound AI voice campaigns (M56.S06.T002).

Rules:
* Only an APPROVED voice flow (approved by someone other than its author) can run; every word said comes from it.
* Calling hours in Nairobi time (EAT): campaign window [start, end), weekdays in `days` (Sunday off by default), Kenyan fixed-date
  public holidays and the campaign's own holiday dates off. Outside the window nothing is dialled; contacts wait (deferred).
* DNC: a number on the company's do-not-call list is never dialled; the contact is marked DNC.
* Write-ahead, then dial: the attempt row (its id is the idempotency key) is committed before the carrier is asked; the dial only
  happens on the QUEUED -> DIALING transition, so a replayed attempt id never dials twice.
* Customer first, bot on answer: the agent joins only when the callee answers (LiveKit SIP `wait_until_answered`); a ring that is
  not answered creates no voice session and frees its slot. Slots = calls ringing + answered calls in progress <= max_concurrent.
* No live transfer inside campaign calls: "a person" and disputes become callbacks in the campaign queue (contact centre).
* Retries after `retry_minutes` up to `max_attempts`; voicemail (answering-machine detection in the worker) counts as unanswered.
* Pause / resume are idempotent; a paused campaign dials nothing.
* After the call a wrap-up is drafted from the flow's result and transcript; a person confirms it (CallLog notes).
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.m49_voice import (VoiceAiFlow, VoiceAiSession, VoiceCampaign, VoiceCampaignAttempt, VoiceCampaignContact,
                                  VoiceDnc)
from app.models.voip import CallLog
from app.services import voice_flow
from app.services.contact_center_service import CCError, request_callback

log = logging.getLogger(__name__)
EAT = ZoneInfo("Africa/Nairobi")
E164 = re.compile(r"\+[1-9]\d{7,14}")
KE_HOLIDAYS = {"01-01", "05-01", "06-01", "10-10", "10-20", "12-12", "12-25", "12-26"}   # fixed-date; movable ones go in `holidays`
FINAL = ("NO_ANSWER", "BUSY", "VOICEMAIL", "FAILED")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def e164(phone: str) -> str:
    p = re.sub(r"[^\d+]", "", phone or "")
    if re.fullmatch(r"0\d{9}", p):
        p = "+254" + p[1:]
    elif re.fullmatch(r"254\d{9}", p):
        p = "+" + p
    if not E164.fullmatch(p):
        raise CCError("The phone number must be in international format, e.g. +254712345678.", 422)
    return p


def in_window(c: VoiceCampaign, now: datetime) -> bool:
    local = now.astimezone(EAT)
    return (str(local.weekday()) in (c.days or "") and local.strftime("%m-%d") not in KE_HOLIDAYS
            and local.date().isoformat() not in (c.holidays or []) and c.window_start <= local.hour < c.window_end)


# ── flows ────────────────────────────────────────────────────────────────────

async def save_flow(db: AsyncSession, doc: dict, user_id) -> VoiceAiFlow:
    try:
        flow = voice_flow.load(doc)
    except voice_flow.FlowError as e:
        raise CCError(f"Invalid voice flow: {e}", 422)
    last = (await db.execute(select(func.max(VoiceAiFlow.version)).where(VoiceAiFlow.key == flow.id))).scalar() or 0
    f = VoiceAiFlow(key=flow.id, version=last + 1, purpose=flow.purpose, spec=doc, status="DRAFT", created_by=user_id)
    db.add(f)
    await db.flush()
    return f


async def approve_flow(db: AsyncSession, f: VoiceAiFlow, user_id) -> VoiceAiFlow:
    if f.status == "APPROVED":
        return f
    if f.created_by is not None and str(f.created_by) == str(user_id):
        raise CCError("A voice flow must be approved by someone other than its author.", 409)
    voice_flow.load(f.spec)
    f.status, f.approved_by, f.approved_at = "APPROVED", user_id, _now()
    return f


# ── campaigns ────────────────────────────────────────────────────────────────

async def add_contacts(db: AsyncSession, c: VoiceCampaign, items: list[dict]) -> dict:
    added = dup = 0
    have = set((await db.execute(select(VoiceCampaignContact.phone).where(VoiceCampaignContact.campaign_id == c.id))).scalars())
    for it in items:
        p = e164(it.get("phone", ""))
        if p in have:
            dup += 1
            continue
        have.add(p)
        db.add(VoiceCampaignContact(campaign_id=c.id, phone=p, customer_id=it.get("customer_id"), crm_record_id=it.get("crm_record_id"),
                                    dunning_case_id=it.get("dunning_case_id"), state="PENDING", result={}))
        added += 1
    await db.flush()
    return {"added": added, "duplicates": dup}


async def set_status(db: AsyncSession, c: VoiceCampaign, action: str) -> VoiceCampaign:
    """start / resume -> RUNNING, pause -> PAUSED, finish -> DONE. Repeating an action changes nothing."""
    want = {"start": "RUNNING", "resume": "RUNNING", "pause": "PAUSED", "finish": "DONE"}.get(action)
    if want is None:
        raise CCError("Unknown campaign action.", 422)
    if c.status == want:
        return c
    if c.status == "DONE":
        raise CCError("This campaign is finished.", 409)
    if want == "RUNNING":
        f = await db.get(VoiceAiFlow, c.flow_id)
        if f is None or f.status != "APPROVED":
            raise CCError("The campaign's voice flow is not approved.", 409)
    if want == "PAUSED" and c.status != "RUNNING":
        raise CCError("Only a running campaign can be paused.", 409)
    c.status = want
    return c


async def _dnc(db: AsyncSession, phone: str) -> bool:
    return (await db.execute(select(VoiceDnc.id).where(VoiceDnc.phone == phone))).first() is not None


async def plan(db: AsyncSession, now: Optional[datetime] = None) -> list[uuid.UUID]:
    """Write-ahead: queue the attempts that may be dialled now. The caller commits, then dials each id."""
    now = now or _now()
    if not dialer_configured():
        return []
    out: list[uuid.UUID] = []
    for c in (await db.execute(select(VoiceCampaign).where(VoiceCampaign.status == "RUNNING"))).scalars().all():
        if not in_window(c, now):
            continue                                                   # deferred, not placed
        busy = (await db.execute(select(func.count()).select_from(VoiceCampaignAttempt).where(
            VoiceCampaignAttempt.campaign_id == c.id, VoiceCampaignAttempt.status.in_(("QUEUED", "DIALING", "ANSWERED"))))).scalar_one()
        free = c.max_concurrent - busy
        if free <= 0:
            continue
        due = (await db.execute(select(VoiceCampaignContact).where(
            VoiceCampaignContact.campaign_id == c.id, VoiceCampaignContact.state == "PENDING",
            (VoiceCampaignContact.next_attempt_at.is_(None)) | (VoiceCampaignContact.next_attempt_at <= now))
            .order_by(VoiceCampaignContact.next_attempt_at.nulls_first(), VoiceCampaignContact.created_at)
            .limit(free * 3).with_for_update(skip_locked=True))).scalars().all()
        for ct in due:
            if free <= 0:
                break
            if await _dnc(db, ct.phone):
                ct.state, ct.outcome = "DNC", "DNC"
                continue
            a = VoiceCampaignAttempt(campaign_id=c.id, contact_id=ct.id, status="QUEUED")
            db.add(a)
            ct.state, ct.attempts = "DIALING", ct.attempts + 1
            await db.flush()
            out.append(a.id)
            free -= 1
    return out


def dialer_configured() -> bool:
    return bool(settings.LIVEKIT_URL and settings.LIVEKIT_API_KEY and settings.LIVEKIT_API_SECRET and settings.LIVEKIT_SIP_OUTBOUND_TRUNK_ID)


def _token() -> str:
    import jwt
    t = int(time.time())
    return jwt.encode({"iss": settings.LIVEKIT_API_KEY, "sub": "povu-erp-dialer", "nbf": t, "exp": t + 300, "video": {},
                       "sip": {"call": True}}, settings.LIVEKIT_API_SECRET, algorithm="HS256")


async def dial(db: AsyncSession, attempt_id: uuid.UUID) -> bool:
    """Dial a queued attempt once. Returns False when the attempt is not QUEUED any more (replay: nothing is dialled)."""
    import httpx

    from app.core.provider_http import provider_client
    won = (await db.execute(update(VoiceCampaignAttempt).where(VoiceCampaignAttempt.id == attempt_id, VoiceCampaignAttempt.status == "QUEUED")
                            .values(status="DIALING", dialed_at=_now()).returning(VoiceCampaignAttempt.id))).first()
    if won is None:
        return False
    await db.commit()                                                   # the DIALING state is durable before the carrier is asked
    a = await db.get(VoiceCampaignAttempt, attempt_id)
    ct = await db.get(VoiceCampaignContact, a.contact_id)
    room = f"camp-{a.id}"
    body = {"sip_trunk_id": settings.LIVEKIT_SIP_OUTBOUND_TRUNK_ID, "sip_call_to": ct.phone, "room_name": room,
            "participant_identity": f"callee-{a.id}", "participant_attributes": {"povu.attempt": str(a.id),
                                                                               "povu.agent": settings.VOICE_AGENT_NAME},
            "wait_until_answered": False}
    try:
        async with provider_client(timeout=20) as client:
            r = await client.post(settings.LIVEKIT_URL.rstrip("/") + "/twirp/livekit.SIP/CreateSIPParticipant", json=body,
                                  headers={"Authorization": f"Bearer {_token()}"})
        if r.status_code >= 400:
            raise RuntimeError(f"LiveKit SIP {r.status_code}: {r.json().get('code', '') if 'json' in r.headers.get('content-type', '') else ''}")
        a.provider_ref = (r.json().get("sip_call_id") or "")[:120]
    except httpx.TimeoutException:                                      # the call may have been placed: never ring twice
        a.status, a.ended_at, a.error = "FAILED", _now(), "dial timeout (not retried)"
        ct.state, ct.outcome = "EXHAUSTED", "DIAL_TIMEOUT"
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        await _unanswered(db, a, ct, "FAILED", str(e)[:300])
    await db.flush()
    return True


async def _unanswered(db: AsyncSession, a: VoiceCampaignAttempt, ct: VoiceCampaignContact, status: str, error: Optional[str] = None) -> None:
    c = await db.get(VoiceCampaign, a.campaign_id)
    a.status, a.ended_at, a.error = status, _now(), error
    if ct.attempts >= c.max_attempts:
        ct.state, ct.outcome = "EXHAUSTED", status
    else:
        ct.state, ct.next_attempt_at = "PENDING", _now() + timedelta(minutes=c.retry_minutes)


async def report(db: AsyncSession, attempt_id, status: str) -> VoiceCampaignAttempt:
    """The worker's dial result: ANSWERED, NO_ANSWER, BUSY, VOICEMAIL (AMD) or FAILED. Only a DIALING attempt moves; replays are no-ops."""
    if status not in ("ANSWERED", *FINAL):
        raise CCError("Unknown dial result.", 422)
    a = await db.get(VoiceCampaignAttempt, uuid.UUID(str(attempt_id)), with_for_update=True)
    if a is None:
        raise CCError("Attempt not found.", 404)
    if a.status != "DIALING":
        return a
    ct = await db.get(VoiceCampaignContact, a.contact_id)
    if status == "ANSWERED":
        a.status, a.answered_at, ct.state = "ANSWERED", _now(), "IN_CALL"
    else:
        await _unanswered(db, a, ct, status)
    await db.flush()
    return a


STUCK_MINUTES = 10   # a ring the worker never reported, or an answer it never opened, frees its slot after this


async def sweep_stuck(db: AsyncSession) -> int:
    """M56 gate fix: a lost worker report must not hold a dial slot forever. DIALING -> NO_ANSWER (retried as usual);
    ANSWERED without a session -> FAILED (retried as usual)."""
    cut = _now() - timedelta(minutes=STUCK_MINUTES)
    stuck = (await db.execute(select(VoiceCampaignAttempt).where(
        ((VoiceCampaignAttempt.status == "DIALING") & (VoiceCampaignAttempt.dialed_at < cut))
        | ((VoiceCampaignAttempt.status == "ANSWERED") & VoiceCampaignAttempt.session_id.is_(None) & (VoiceCampaignAttempt.answered_at < cut)))
        .with_for_update(skip_locked=True))).scalars().all()
    for a in stuck:
        await _unanswered(db, a, await db.get(VoiceCampaignContact, a.contact_id), "NO_ANSWER" if a.status == "DIALING" else "FAILED",
                          "no result from the voice worker")
    await db.flush()
    return len(stuck)


async def tick(db: AsyncSession) -> int:
    """Hub job: free stuck slots, queue what may be dialled now (committed first), then dial each attempt."""
    await sweep_stuck(db)
    ids = await plan(db)
    await db.commit()
    for i in ids:
        await dial(db, i)
        await db.commit()
    return len(ids)


# ── the answered call: flow, tools, wrap-up ──────────────────────────────────

async def open_call(db: AsyncSession, attempt_id, room: str) -> tuple[VoiceAiSession, str]:
    """The callee answered and the agent joined room `room`: a voice session that follows the campaign's flow."""
    a = await db.get(VoiceCampaignAttempt, uuid.UUID(str(attempt_id)), with_for_update=True)
    if a is None:
        raise CCError("Attempt not found.", 404)
    if a.session_id is not None:
        s = await db.get(VoiceAiSession, a.session_id)
        return s, voice_flow.Run(voice_flow.load((await db.get(VoiceAiFlow, s.flow_id)).spec), s.language, s.flow_state).opening()
    if a.status != "ANSWERED":
        raise CCError("This call was not answered.", 409)
    c = await db.get(VoiceCampaign, a.campaign_id)
    ct = await db.get(VoiceCampaignContact, a.contact_id)
    f = await db.get(VoiceAiFlow, c.flow_id)
    run = voice_flow.Run(voice_flow.load(f.spec), c.language)
    run.state["slots"]["contact"] = {"last4": ct.phone[-4:]}
    t = _now()
    call = CallLog(call_ref=f"AIC-{uuid.uuid4().hex[:11].upper()}", direction="OUTBOUND", phone_number=ct.phone, customer_id=ct.customer_id,
                   crm_record_id=ct.crm_record_id, started_at=t.replace(tzinfo=None), provider="livekit-agent",
                   provider_session_id=(room or f"camp-{a.id}")[:100], status="ANSWERED", transcript="", transcript_language=c.language)
    db.add(call)
    await db.flush()
    s = VoiceAiSession(room=(room or f"camp-{a.id}")[:120], queue_id=c.queue_id, call_id=call.id, caller=ct.phone, language=c.language,
                       started_at=t, last_turn_at=t, flow_id=f.id, flow_state=run.state, attempt_id=a.id)
    db.add(s)
    await db.flush()
    a.session_id = s.id
    opening = run.opening()
    call.transcript = f"Agent: {opening}\n"
    return s, opening


def _tools(db: AsyncSession, s: VoiceAiSession, ct: VoiceCampaignContact, c: VoiceCampaign, today: date):
    async def tool(name: str, args: dict) -> dict:
        if name == "bill_lookup":
            from app.models.dunning import DunningCase, DunningCaseStatus
            case = await db.get(DunningCase, ct.dunning_case_id) if ct.dunning_case_id else None
            if case is None or case.customer_id != ct.customer_id or case.case_status in (DunningCaseStatus.RESOLVED, DunningCaseStatus.CLOSED) \
                    or not case.total_overdue_amount:
                return {"found": 0}
            due = case.oldest_due_date
            return {"found": 1, "amount": f"{Decimal(case.total_overdue_amount):,.2f}", "due_date": due.isoformat() if due else "",
                    "days_overdue": (today - due).days if due else 0}
        if name == "promise_record":
            if not args.get("date") or not ct.dunning_case_id:
                return {"recorded": 0}
            from app.models.dunning import DunningCase
            from app.schemas.dunning import DunningPTPCreate
            from app.services import dunning_service
            case = await db.get(DunningCase, ct.dunning_case_id)
            await dunning_service.create_ptp(db, case.id, DunningPTPCreate(promised_amount=case.total_overdue_amount,
                                                                           promised_date=date.fromisoformat(args["date"]),
                                                                           recorded_by="POVU voice agent", notes=f"campaign {c.name}"))
            ct.result = {**ct.result, "promise_date": args["date"]}
            return {"recorded": 1}
        if name == "dispute_record":
            if ct.dunning_case_id:
                from app.models.dunning import DunningCase, DunningCaseStatus
                case = await db.get(DunningCase, ct.dunning_case_id)
                case.case_status = DunningCaseStatus.DISPUTED
                case.collector_notes = ((case.collector_notes or "") + f"\n[voice agent] dispute: {args.get('text', '')[:300]}").strip()
            await request_callback(db, ct.phone, c.queue_id, s.call_id)       # the human task
            ct.result = {**ct.result, "dispute": args.get("text", "")[:300]}
            return {"recorded": 1}
        if name == "lead_record":
            ct.result = {**ct.result, "answers": [*ct.result.get("answers", []), args.get("text", "")[:300]]}
            return {"recorded": 1}
        if name == "visit_book":
            d = date.fromisoformat(args["date"]) if args.get("date") else None
            if d is None or d.weekday() == 6 or d <= today or d > today + timedelta(days=30):
                return {"booked": 0}
            if ct.customer_id:
                from app.models.marketing import CustomerVisit, VisitType
                db.add(CustomerVisit(customer_id=ct.customer_id, visit_date=d, followup_required=True,
                                     visit_type=VisitType.MERCHANDISING if voice_flow.load((await db.get(VoiceAiFlow, c.flow_id)).spec).purpose == "field_visit" else VisitType.SALES,
                                     purpose=f"Booked by the POVU voice agent (campaign {c.name})"))
            ct.result = {**ct.result, "visit_date": d.isoformat()}
            return {"booked": 1}
        if name == "transfer_to_agent":
            await request_callback(db, ct.phone, c.queue_id, s.call_id)       # no live transfer inside campaign calls
            return {"ok": 1}
        return {"ok": 1}                                                       # hangup
    return tool


async def flow_turn(db: AsyncSession, s: VoiceAiSession, call: Optional[CallLog], text: str) -> dict:
    a = await db.get(VoiceCampaignAttempt, s.attempt_id)
    c = await db.get(VoiceCampaign, a.campaign_id)
    ct = await db.get(VoiceCampaignContact, a.contact_id)
    f = await db.get(VoiceAiFlow, s.flow_id)
    run = voice_flow.Run(voice_flow.load(f.spec), s.language, dict(s.flow_state), today=_now().astimezone(EAT).date())
    if (_now() - s.started_at).total_seconds() > run.flow.global_.maxDurationSec and not run.state["done"]:
        out = {"say": [], "done": False}
        await run._enter(run.flow.global_.closingTarget, out["say"])
        out.update(done=True, end=run.state["end"])
    else:
        out = await run.step(text, _tools(db, s, ct, c, run.today))
    s.flow_state = dict(run.state)
    answer = " ".join(out["say"])
    if out["done"]:
        if out["end"] == "transfer":
            await request_callback(db, ct.phone, c.queue_id, s.call_id)
        ct.outcome = run.state["node"][:20]
    return {"text": answer, "action": "end" if out["done"] else None}


async def finish_attempt(db: AsyncSession, s: VoiceAiSession, call: Optional[CallLog]) -> None:
    """Session over: the attempt is COMPLETED, the contact DONE, a wrap-up drafted for a person to confirm."""
    a = await db.get(VoiceCampaignAttempt, s.attempt_id)
    if a is None or a.status == "COMPLETED":
        return
    ct = await db.get(VoiceCampaignContact, a.contact_id)
    st = s.flow_state or {}
    a.status, a.ended_at = "COMPLETED", _now()
    ct.state, ct.outcome = "DONE", ct.outcome or ("ABANDONED" if s.status == "ABANDONED" else (st.get("node") or "")[:20])
    facts = {k: v for k, v in (ct.result or {}).items() if v}
    a.wrapup_draft = (f"Outcome: {ct.outcome}. " + "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in facts.items())
                      + f". Turns: {st.get('turns', 0)}. Draft from the call; a person confirms it.")[:2000]


async def confirm_wrapup(db: AsyncSession, a: VoiceCampaignAttempt, user_id, text: Optional[str]) -> VoiceCampaignAttempt:
    if a.wrapup_draft is None:
        raise CCError("This call has no wrap-up to confirm yet.", 409)
    final = (text or a.wrapup_draft).strip()[:2000]
    a.wrapup_draft, a.wrapup_confirmed_by, a.wrapup_confirmed_at = final, user_id, _now()
    s = await db.get(VoiceAiSession, a.session_id) if a.session_id else None
    call = await db.get(CallLog, s.call_id) if s and s.call_id else None
    if call is not None:
        call.notes = final
    return a
