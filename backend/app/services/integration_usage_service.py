"""Per-integration usage metering, the central cost report and the shared volume reconciliation (M60 INT-053/054/056).

- record_usage: one upsert per connector and day (calls = provider requests, runs = console business operations, rows, bytes,
  errors); log_call and the console runs feed it.
- record_cost / cost_report: the central ledger for billed API costs (SMS, image ...), one row per billed reference (a re-delivered
  bill is not counted twice), each marked actual (the provider's figure) or estimated (computed by the ERP). The report ALSO reads AI
  usage (ai_usage_log.cost, USD, estimated) and ad spend (ads_campaign_days.spend, account currency, actual) from their own tables,
  so those modules keep one source of truth and nothing is counted twice. Amounts are never summed across currencies, and the
  live-capable connectors that record no cost are listed as not metered rather than shown as free (INT-R018).
- reconcile / reconciliation_report: sent vs acknowledged volume for any connector; default collectors cover webhook deliveries
  and web-shop order mappings.
"""
from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.integrations import IntegrationCostEntry, IntegrationReconciliation, IntegrationUsage


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def record_usage(db: AsyncSession, connector: str, *, calls: int = 1, rows: int = 0, bytes_: int = 0, errors: int = 0,
                       runs: int = 0, day: Optional[date] = None) -> None:
    """Add to today's counters of a connector (atomic upsert, safe under concurrency). `calls` counts provider requests, `runs` the
    console operations (one run may make many requests, each metered by log_call)."""
    day = day or _now().date()
    ins = insert(IntegrationUsage).values(connector=connector, day=day, calls=calls, rows=rows, bytes=bytes_, errors=errors, runs=runs)
    await db.execute(ins.on_conflict_do_update(
        index_elements=["company_id", "connector", "day"],
        set_={"calls": IntegrationUsage.calls + ins.excluded.calls, "rows": IntegrationUsage.rows + ins.excluded.rows,
              "bytes": IntegrationUsage.bytes + ins.excluded.bytes, "errors": IntegrationUsage.errors + ins.excluded.errors,
              "runs": IntegrationUsage.runs + ins.excluded.runs}))


async def usage_report(db: AsyncSession, days: int = 30) -> list[dict]:
    since = _now().date() - timedelta(days=days)
    q = (select(IntegrationUsage.connector, func.sum(IntegrationUsage.calls), func.sum(IntegrationUsage.runs), func.sum(IntegrationUsage.rows),
                func.sum(IntegrationUsage.bytes), func.sum(IntegrationUsage.errors))
         .where(IntegrationUsage.day >= since, _mine(IntegrationUsage)).group_by(IntegrationUsage.connector).order_by(IntegrationUsage.connector))
    return [{"connector": c, "calls": int(a or 0), "runs": int(n or 0), "rows": int(r or 0), "bytes": int(b or 0), "errors": int(e or 0)}
            for c, a, n, r, b, e in (await db.execute(q)).all()]


from sqlalchemy import text as _text

_MINE = _text("company_id = app_default_company_id()")   # the active company only, even for a role without row-level security


def _mine(_model):
    return _MINE


BASES = ("actual", "estimated")


async def record_cost(db: AsyncSession, connector: str, source: str, amount, currency: str = "USD",
                      reference: Optional[str] = None, occurred_at: Optional[datetime] = None, basis: str = "actual") -> bool:
    """One ledger row; False when this (connector, source, reference) bill is already recorded (a retried or re-delivered send).
    INT-N019: the provider's actual cost replaces an estimate recorded for the same reference (True); nothing replaces an actual."""
    amount = Decimal(str(amount))
    if amount < 0:
        raise ValueError("a cost cannot be negative")
    if basis not in BASES:
        raise ValueError(f"basis must be one of {BASES}")
    ins = insert(IntegrationCostEntry).values(
        id=uuid.uuid4(), connector=connector, source=source[:20], amount=amount, currency=currency.upper()[:3],
        reference=(reference or None) and reference[:200], occurred_at=occurred_at or _now(), basis=basis)
    res = await db.execute(ins.on_conflict_do_update(
        index_elements=["company_id", "connector", "source", "reference"], index_where=_text("reference IS NOT NULL"),
        set_={"amount": ins.excluded.amount, "currency": ins.excluded.currency, "basis": ins.excluded.basis},
        where=(IntegrationCostEntry.basis == "estimated") & (ins.excluded.basis == "actual")))
    return bool(res.rowcount)


def parse_cost(text: Optional[str], default_currency: str = "USD") -> Optional[tuple[Decimal, str]]:
    """A carrier's cost text ("KES 0.8000", "USD 0.0075", "0.8") -> (amount, currency); None when there is no usable amount."""
    import re
    m = re.fullmatch(r"\s*(?:([A-Za-z]{3})\s+)?(-?\d+(?:\.\d+)?)\s*(?:([A-Za-z]{3}))?\s*", text or "")
    if not m:
        return None
    amount = abs(Decimal(m.group(2)))
    return (amount, (m.group(1) or m.group(3) or default_currency).upper()) if amount > 0 else None


async def record_cost_detached(connector: str, source: str, amount, currency: str = "USD", reference: Optional[str] = None,
                               basis: str = "actual") -> bool:
    """Ledger entry from code that has no database session (a carrier call). Own short transaction in the active company; a ledger
    failure is logged and never fails the send that was already paid for."""
    import logging
    from app.db.session import AsyncSessionLocal
    try:
        async with AsyncSessionLocal() as db:
            ok = await record_cost(db, connector, source, amount, currency, reference, basis=basis)
            await db.commit()
        return ok                                                         # INT-N019: False = this bill was already recorded
    except Exception:                                                     # noqa: BLE001 - metering must not break delivery
        logging.getLogger(__name__).warning("cost ledger entry for %s failed", connector, exc_info=True)
        return False


def unmetered_connectors() -> list[dict]:
    """Live-capable connectors that record no cost anywhere: free, or billed outside the ERP. Shown so a total is never read as
    "everything else cost nothing"."""
    from app.core.integration_capabilities import (IntegrationCapabilityStatus as S, effective_capability_status,
                                                   list_integration_capabilities)
    return [{"connector": c.provider, "label": c.label} for c in list_integration_capabilities()      # INT-N019: as switched on now
            if c.live_capable and c.cost_metering == "none" and effective_capability_status(c) not in (S.DISABLED, S.PLANNED, S.STUB_ONLY)]


async def cost_report(db: AsyncSession, days: int = 30) -> dict:
    """{"by_source": [{source, connector, currency, amount, basis}], "totals": {currency: amount}, "unmetered": [...]} over the last
    `days` days, for the active company only."""
    from app.models.crm import AdCampaignDay, AdAccount
    from app.models.m50_ai_platform import AIUsageLog
    since_dt = _now() - timedelta(days=days)
    rows: dict[tuple, Decimal] = defaultdict(Decimal)
    for src, conn, cur, basis, amt in (await db.execute(
            select(IntegrationCostEntry.source, IntegrationCostEntry.connector, IntegrationCostEntry.currency, IntegrationCostEntry.basis,
                   func.sum(IntegrationCostEntry.amount)).where(IntegrationCostEntry.occurred_at >= since_dt, _mine(IntegrationCostEntry))
            .group_by(IntegrationCostEntry.source, IntegrationCostEntry.connector, IntegrationCostEntry.currency,
                      IntegrationCostEntry.basis))).all():
        rows[(src, conn, cur, basis)] += Decimal(amt or 0)
    ai = (await db.execute(select(func.sum(AIUsageLog.cost)).where(
        AIUsageLog.created_at >= since_dt, AIUsageLog.source == "PROVIDER",
        _text("ai_usage_log.company_id = app_default_company_id()")))).scalar()
    if ai:
        rows[("ai", "AI_PROVIDERS", "USD", "estimated")] += Decimal(ai)      # tokens x the ERP's price table, not the provider's bill
    for prov, cur, spend in (await db.execute(
            select(AdAccount.provider, AdAccount.currency, func.sum(AdCampaignDay.spend))
            .join(AdAccount, AdAccount.id == AdCampaignDay.account_id)
            .where(AdCampaignDay.day >= since_dt.date(), _text("ads_campaign_days.company_id = app_default_company_id()"))
            .group_by(AdAccount.provider, AdAccount.currency))).all():
        rows[("ads", f"{prov.upper()}_ADS", cur, "actual")] += Decimal(spend or 0)   # spend as the ad platform reports it
    by_source = [{"source": s, "connector": c, "currency": cur, "amount": str(amt.quantize(Decimal("0.0001"))), "basis": b}
                 for (s, c, cur, b), amt in sorted(rows.items())]
    totals: dict[str, Decimal] = defaultdict(Decimal)
    by_basis: dict[str, dict[str, Decimal]] = {b: defaultdict(Decimal) for b in BASES}
    for (_s, _c, cur, b), amt in rows.items():
        totals[cur] += amt
        by_basis[b][cur] += amt

    def q(d):
        return {k: str(v.quantize(Decimal("0.0001"))) for k, v in d.items()}
    # INT-N019: "totals" adds billed (actual) and estimated amounts; each part is shown on its own as well
    return {"days": days, "by_source": by_source, "totals": q(totals), "totals_basis": "actual + estimated",
            "totals_by_basis": {b: q(v) for b, v in by_basis.items()}, "unmetered": unmetered_connectors()}


# ── applied-volume reconciliation ────────────────────────────────────────────

async def reconcile(db: AsyncSession, connector: str, sent: int, acknowledged: int, period_start: datetime,
                    period_end: datetime, detail: Optional[dict] = None) -> IntegrationReconciliation:
    """Store one sent-vs-acknowledged comparison. MISMATCH whenever the two differ (more acknowledged than sent is a mismatch too)."""
    diff = int(sent) - int(acknowledged)
    row = IntegrationReconciliation(connector=connector, period_start=period_start, period_end=period_end, sent=int(sent),
                                    acknowledged=int(acknowledged), difference=diff, status="MATCHED" if diff == 0 else "MISMATCH",
                                    detail=json.dumps(detail) if detail else None)
    db.add(row)
    await db.flush()
    return row


async def collect_defaults(db: AsyncSession, days: int = 1, now: Optional[datetime] = None) -> list[IntegrationReconciliation]:
    """Built-in collectors: webhook deliveries (created vs delivered or finally dead) and web-shop order mappings (seen vs SYNCED)."""
    from app.models.integrations import EcommerceOrderMapping, SyncStatus
    from app.models.webhook import DeliveryAttempt, DeliveryStatus
    end = now or _now()
    start = end - timedelta(days=days)
    out = []
    wh = dict((getattr(s, "value", s), n) for s, n in (await db.execute(
        select(DeliveryAttempt.status, func.count()).where(DeliveryAttempt.created_at >= start, DeliveryAttempt.created_at < end)
        .group_by(DeliveryAttempt.status))).all())
    out.append(await reconcile(db, "WEBHOOKS", sum(wh.values()), wh.get(DeliveryStatus.SENT.value, 0), start, end, {"by_status": wh}))
    shop = dict((getattr(s, "value", s), n) for s, n in (await db.execute(
        select(EcommerceOrderMapping.sync_status, func.count()).where(EcommerceOrderMapping.created_at >= start, EcommerceOrderMapping.created_at < end)
        .group_by(EcommerceOrderMapping.sync_status))).all())
    out.append(await reconcile(db, "ECOMMERCE_SYNC", sum(shop.values()), shop.get(SyncStatus.SYNCED.value, 0), start, end, {"by_status": shop}))
    return out


async def reconciliation_report(db: AsyncSession, days: int = 30) -> list[dict]:
    since = _now() - timedelta(days=days)
    rows = (await db.execute(select(IntegrationReconciliation).where(IntegrationReconciliation.period_end >= since, _mine(IntegrationReconciliation))
                             .order_by(IntegrationReconciliation.period_end.desc()).limit(500))).scalars().all()
    return [{"connector": r.connector, "period_start": r.period_start, "period_end": r.period_end, "sent": r.sent,
             "acknowledged": r.acknowledged, "difference": r.difference, "status": r.status,
             "detail": json.loads(r.detail) if r.detail else None} for r in rows]
