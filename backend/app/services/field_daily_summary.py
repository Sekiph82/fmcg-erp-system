"""M54.S01.T004: field sales KPI per rep (the supervisor compliance view) and the end-of-day summary.

After 18:00 Nairobi time each rep with a login and activity that day gets their own numbers, and every holder of field.supervise
gets the team numbers by region; once per company and day (marker: notifications with reference_type field_daily and the date;
a transaction advisory lock keeps several worker processes from sending twice). Delivery is the existing notification path
(ERP bell, web push, POVU CONNECT through connect_notify). Numbers come from the authoritative ERP records only.
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text

log = logging.getLogger(__name__)
TZ = ZoneInfo("Africa/Nairobi")
SEND_HOUR = 18
REF = "field_daily"


async def rep_stats(db, since: date) -> list[dict]:
    """Per active rep since `since`: route coverage, visits, orders, collections, audit scores."""
    from app.models.field_ops import CashCollection, FieldAudit
    from app.models.field_sales import RouteStop, SalesRep, SalesRoute, VisitLog
    from app.models.sales import OrderSource, SalesOrder, SOLine, SOStatus

    reps = (await db.execute(select(SalesRep).where(SalesRep.is_active.is_(True)).order_by(SalesRep.name))).scalars().all()

    def per_rep(rows):
        return {r[0]: r[1:] for r in rows}

    stops = per_rep((await db.execute(select(SalesRoute.assigned_rep_id, func.count(func.distinct(RouteStop.customer_id))).join(
        RouteStop, RouteStop.route_id == SalesRoute.id).where(SalesRoute.is_active.is_(True))
        .group_by(SalesRoute.assigned_rep_id))).all())
    visits = per_rep((await db.execute(select(VisitLog.rep_id, func.count(VisitLog.id), func.count(func.distinct(VisitLog.customer_id)),
                                              func.count(VisitLog.gps_lat), func.max(VisitLog.visited_at))
                                       .where(VisitLog.visit_date >= since).group_by(VisitLog.rep_id))).all())
    orders = per_rep((await db.execute(select(SalesOrder.sales_rep_id, func.count(func.distinct(SalesOrder.id)),
                                              func.coalesce(func.sum(SOLine.ordered_quantity * SOLine.unit_price), 0))
                                       .join(SOLine, SOLine.so_id == SalesOrder.id)
                                       .where(SalesOrder.source == OrderSource.FIELD_SALES, SalesOrder.order_date >= since,
                                              SalesOrder.status != SOStatus.CANCELLED)
                                       .group_by(SalesOrder.sales_rep_id))).all())
    cols = per_rep((await db.execute(select(CashCollection.rep_id, func.count(CashCollection.id), func.sum(CashCollection.amount))
                                     .where(CashCollection.collection_date >= since,
                                            CashCollection.status.in_(("PENDING", "DEPOSITED", "CONFIRMED", "RECONCILED")))
                                     .group_by(CashCollection.rep_id))).all())
    audits = per_rep((await db.execute(select(FieldAudit.rep_id, func.count(FieldAudit.id), func.avg(FieldAudit.score))
                                       .where(FieldAudit.audit_date >= since).group_by(FieldAudit.rep_id))).all())
    out = []
    for r in reps:
        n_stops = (stops.get(r.id) or (0,))[0]
        v = visits.get(r.id) or (0, 0, 0, None)
        o = orders.get(r.id) or (0, 0)
        c = cols.get(r.id) or (0, 0)
        a = audits.get(r.id) or (0, None)
        out.append({"rep_id": str(r.id), "rep": r.name, "code": r.code, "vehicle": r.vehicle_type.value, "region": r.region,
                    "user_id": str(r.user_id) if r.user_id else None,
                    "route_stops": n_stops, "visits": v[0], "outlets_visited": v[1],
                    "coverage_pct": min(100.0, round(100 * v[1] / n_stops, 1)) if n_stops else None,
                    "visits_with_gps_pct": round(100 * v[2] / v[0], 1) if v[0] else None,
                    "last_visit_at": v[3].isoformat() if v[3] else None,
                    "orders": o[0], "order_value": float(o[1] or 0), "collections": c[0], "collected": float(c[1] or 0),
                    "audits": a[0], "audit_score": round(float(a[1]), 1) if a[1] is not None else None})
    return out


def _line(s: dict, target=None) -> str:
    cov = f" ({s['coverage_pct']}% of {s['route_stops']} route outlets)" if s["coverage_pct"] is not None else ""
    out = (f"{s['visits']} visit(s), {s['outlets_visited']} outlet(s){cov}; {s['orders']} order(s) worth {s['order_value']:,.0f}; "
           f"{s['collections']} collection(s) of {s['collected']:,.0f}")
    if target is not None and (target.target_amount or target.target_orders):
        pct = f" ({round(100 * s['order_value'] / float(target.target_amount))}%)" if target.target_amount else ""
        out += f"; target {target.target_orders} order(s) worth {float(target.target_amount):,.0f}{pct}"
    return out


def coach(s: dict) -> str:
    """Coaching tips from the rep's own numbers (rules only, nothing invented); empty when nothing stands out."""
    tips = []
    if s["coverage_pct"] is not None and s["coverage_pct"] < 80:
        tips.append(f"{s['route_stops'] - s['outlets_visited']} route outlet(s) not visited: plan them first tomorrow")
    if s["visits_with_gps_pct"] is not None and s["visits_with_gps_pct"] < 100:
        tips.append("record GPS on every visit")
    if s["visits"] and not s["orders"]:
        tips.append("visits without orders: check stock and offers at each outlet")
    if s["audits"] and s["audit_score"] is not None and s["audit_score"] < 70:
        tips.append(f"audit score {s['audit_score']}: review the shelf checklist")
    return ("Tips: " + "; ".join(tips) + ".") if tips else ""


async def send_daily(db, day: date) -> int:
    """The summary for `day` (once); returns notices sent (0 when already sent, locked by another worker, or no activity)."""
    from app.core.tenant_context import current_company_id
    from app.models.notifications import (Notification, NotificationChannel, NotificationPriority, NotificationStatus,
                                          NotificationType)
    from app.services.notification_policy_service import should_notify
    from app.services.notifications_service import notify_permission_holders

    if not (await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('field-daily:' || :c))"),
                             {"c": str(current_company_id.get())})).scalar():
        return 0
    if (await db.execute(select(func.count()).select_from(Notification).where(
            Notification.reference_type == REF, Notification.reference_id == str(day)))).scalar_one():
        await db.rollback()
        return 0
    active = [s for s in await rep_stats(db, day) if s["visits"] or s["orders"] or s["collections"]]
    if not active:
        await db.rollback()
        return 0
    from app.models.field_sales import DailyTarget
    targets = {str(t.rep_id): t for t in (await db.execute(select(DailyTarget).where(DailyTarget.target_date == day))).scalars()}
    n, now = 0, datetime.utcnow()
    for s in active:
        if s["user_id"] and await should_notify(db, s["user_id"], NotificationType.INFO, NotificationChannel.IN_APP):
            db.add(Notification(user_id=s["user_id"], user_name=s["rep"], title=f"Your day {day}", message=(_line(s, targets.get(s["rep_id"])) + ". " + coach(s)).strip(),
                                notification_type=NotificationType.INFO, priority=NotificationPriority.NORMAL,
                                channel=NotificationChannel.IN_APP, reference_type=REF, reference_id=str(day),
                                module="field_sales", status=NotificationStatus.SENT, sent_at=now))
            n += 1
    regions = defaultdict(list)
    for s in active:
        regions[s["region"] or "No region"].append(s)
    def vs_target(rows):
        goal = sum(float(targets[r["rep_id"]].target_amount) for r in rows if r["rep_id"] in targets)
        return f" ({round(100 * sum(r['order_value'] for r in rows) / goal)}% of target {goal:,.0f})" if goal else ""
    team = "\n".join(
        f"{region}: {len(rows)} active rep(s); {sum(r['visits'] for r in rows)} visit(s), {sum(r['orders'] for r in rows)} order(s) worth "
        f"{sum(r['order_value'] for r in rows):,.0f}{vs_target(rows)}, {sum(r['collected'] for r in rows):,.0f} collected. "
        + "; ".join(f"{r['rep']}: {r['visits']}v/{r['orders']}o" for r in rows)
        for region, rows in sorted(regions.items()))
    n += await notify_permission_holders(db, "field.supervise", f"Field team day {day}", team, reference_type=REF,
                                         reference_id=str(day), module="field_sales", notification_type=NotificationType.INFO)
    return n   # notify_permission_holders committed the rep notices too


async def run_field_daily_summary(interval: float = 900.0) -> None:
    from app.core.tenant_context import each_company
    from app.db.session import AsyncSessionLocal
    while True:
        now = datetime.now(TZ)
        if now.hour >= SEND_HOUR:
            async for _company in each_company():
                try:
                    async with AsyncSessionLocal() as db:
                        await send_daily(db, now.date())
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("field daily summary failed")
        await asyncio.sleep(interval)
