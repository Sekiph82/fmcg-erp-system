"""M54.S02.T001: quality, batch and maintenance events reach the responsible staff (ERP bell, web push and POVU CONNECT, through the
normal Notification path). After-flush hook on status changes; notices are created once the transaction commits:

- QC inspection FAILED                          -> quality.approve holders
- lot QUARANTINED / ON_HOLD / REJECTED          -> quality.approve holders
- recall moved to active                        -> quality.approve holders
- new machine breakdown                         -> maintenance.edit holders
"""
from __future__ import annotations

import asyncio
import logging
import uuid

log = logging.getLogger(__name__)
LOT_STATES = {"QUARANTINED", "ON_HOLD", "REJECTED"}


def _events(session) -> list[tuple[str, uuid.UUID, str]]:
    from sqlalchemy import inspect
    out = []
    for obj in list(session.new) + list(session.dirty):
        name = type(obj).__name__
        if name == "BreakdownRecord":   # status defaults to OPEN on insert: every new breakdown
            if obj in session.new:
                out.append((name, obj.id, "OPEN"))
            continue
        attr = {"QCInspection": "status", "LotQualityStatus": "release_status", "RecallHeader": "status"}.get(name)
        if not attr:
            continue
        hist = getattr(inspect(obj).attrs, attr).history
        if not hist.added or not (obj in session.new or hist.has_changes()):
            continue
        state = str(getattr(hist.added[0], "value", hist.added[0]))
        if (name == "QCInspection" and state == "FAILED") or (name == "LotQualityStatus" and state in LOT_STATES) \
                or (name == "RecallHeader" and state == "active"):
            out.append((name, obj.id, state))
    return out


async def notify(events) -> int:
    """Create the notices of these committed events; returns how many people were told."""
    from app.db.session import AsyncSessionLocal
    from app.models.inventory import Lot
    from app.models.maintenance import BreakdownRecord
    from app.models.quality import LotQualityStatus, QCInspection
    from app.models.traceability import RecallHeader
    from app.services.notifications_service import notify_permission_holders as tell
    n = 0
    async with AsyncSessionLocal() as db:
        for name, rid, state in events:
            if name == "QCInspection" and (r := await db.get(QCInspection, rid)):
                n += await tell(db, "quality.approve", f"QC inspection {r.inspection_no} failed",
                                f"Inspection {r.inspection_no} failed. Check the lot and decide the disposition.",
                                reference_type="qc_inspection", reference_id=str(rid), module="quality")
            elif name == "LotQualityStatus" and (r := await db.get(LotQualityStatus, rid)):
                lot = await db.get(Lot, r.lot_id)
                ref = lot.lot_number if lot else str(r.lot_id)
                n += await tell(db, "quality.approve", f"Lot {ref} is {state.lower().replace('_', ' ')}",
                                f"Lot {ref} was set to {state}. It cannot be shipped until quality releases it.",
                                reference_type="lot", reference_id=str(r.lot_id), module="quality")
            elif name == "RecallHeader" and (r := await db.get(RecallHeader, rid)):
                n += await tell(db, "quality.approve", f"Recall {r.recall_no} is active",
                                f"Recall {r.recall_no} is now active. Block and recover the affected lots.",
                                reference_type="recall", reference_id=str(rid), module="traceability")
            elif name == "BreakdownRecord" and (r := await db.get(BreakdownRecord, rid)):
                sev = getattr(r.severity, "value", r.severity)
                n += await tell(db, "maintenance.edit", f"Breakdown {r.breakdown_no} ({sev})",
                                f"Machine breakdown {r.breakdown_no}: {r.reason}", reference_type="breakdown",
                                reference_id=str(rid), module="maintenance")
    return n


async def _notify_safe(events) -> None:
    try:
        await notify(events)
    except Exception:
        log.warning("operations alert failed", exc_info=True)


_hook_installed = False


def install_hook() -> None:
    global _hook_installed
    if _hook_installed:
        return
    _hook_installed = True
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from app.services.connect_partner_events import _within

    @event.listens_for(Session, "after_flush")
    def _collect(session, _ctx):
        ev = _events(session)
        if ev:
            t = session.get_nested_transaction() or session.get_transaction()
            session.info.setdefault("ops_alerts", []).extend((t, e) for e in ev)

    @event.listens_for(Session, "after_commit")
    def _send(session):
        if session.in_nested_transaction():
            return
        ev = [e for _, e in session.info.pop("ops_alerts", [])]
        if ev:
            try:
                asyncio.get_running_loop().create_task(_notify_safe(ev))
            except RuntimeError:
                pass   # no event loop (sync scripts)

    @event.listens_for(Session, "after_soft_rollback")
    def _drop(session, previous_transaction):
        session.info["ops_alerts"] = [(t, e) for t, e in session.info.get("ops_alerts", [])
                                      if not _within(t, previous_transaction)]
