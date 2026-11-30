"""M57.S01.T012 (audit D5): catalogued business events are written to the outbox in the SAME transaction as the business change.

Before, only POST /webhooks/events and the replay route ever wrote webhook_event_logs: no business code path produced an event,
so subscribers and the coming change feed (M57.S03.T001) saw nothing. A before_flush hook watches the catalogued state changes on
every code path (API, services, workers) and stages an EventLog row plus one PENDING DeliveryAttempt per matching active
subscription in the same flush. Commit -> event and delivery rows commit with the change; rollback -> neither exists.
Ordering: webhook_event_logs.sequence_no is filled from a database sequence (migration 20261206_0097). It is insert-ordered, not
commit-ordered: the commit-safe cursor of the change feed is M57.S03.T001. Retries, replay and dead letters are the existing
webhook delivery worker paths (DeliveryAttempt status/next_retry_at, replay_of_id, M52 dead letters).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session


def _rules():
    from app.models.inventory import StockMovement
    from app.models.invoice_match import InvoiceMatchHeader
    from app.models.production import ProductionOrder
    from app.models.quality import QCInspection
    from app.models.sales import SalesOrder, Shipment
    # model -> (status attribute or None for "every insert", values that fire, event code, module, business key attribute)
    return {
        ProductionOrder: ("status", {"COMPLETED"}, "production_order.completed", "production", "order_no"),
        QCInspection: ("status", {"FAILED"}, "quality.inspection_failed", "quality", "inspection_no"),
        SalesOrder: ("status", {"CONFIRMED"}, "sales_order.confirmed", "sales", "order_no"),
        Shipment: ("status", {"DISPATCHED"}, "shipment.dispatched", "logistics", "shipment_no"),
        # AP approval: an invoice match that clears for payment (within tolerance or by an approved exception)
        InvoiceMatchHeader: ("overall_status", {"FULLY_MATCHED", "MATCHED_WITHIN_TOLERANCE", "APPROVED_EXCEPTION"},
                             "invoice.approved", "finance", "invoice_no"),
        StockMovement: (None, None, "inventory.moved", "inventory", "reference_number"),
    }


_RULES = None


def _plain(value):
    value = getattr(value, "value", value)
    return str(value) if isinstance(value, uuid.UUID) else value


def _fired(obj, attr, targets, is_new):
    if attr is None:
        return is_new, None
    current = _plain(getattr(obj, attr, None))
    if current not in targets:
        return False, None
    if is_new:
        return True, None
    hist = inspect(obj).attrs[attr].history
    if not hist.has_changes():
        return False, None
    previous = _plain(hist.deleted[0]) if hist.deleted else None
    return previous not in targets, previous


def _payload(obj, attr, key, previous):
    data = {"id": str(obj.id), "number": getattr(obj, key, None)}
    if attr:
        data.update(status=_plain(getattr(obj, attr)), previous_status=previous)
    else:   # a stock movement: enough for a subscriber to know what moved where (reversal rows carry reversal_of_id)
        for f in ("movement_type", "stock_type", "product_id", "material_id", "lot_id", "source_warehouse_id",
                  "destination_warehouse_id", "quantity", "movement_date", "reversal_of_id"):
            v = _plain(getattr(obj, f, None))
            data[f] = str(v) if v is not None and not isinstance(v, (str, int, float, bool)) else v
    return data


def stage_business_events(session: Session, flush_context=None, instances=None) -> None:
    global _RULES
    if _RULES is None:
        _RULES = _rules()
    staged = []
    for obj in list(session.new) + list(session.dirty):
        rule = _RULES.get(type(obj))
        if rule is None:
            continue
        attr, targets, code, module, key = rule
        fired, previous = _fired(obj, attr, targets, obj in session.new)
        if fired:
            staged.append((obj, code, module, attr, key, previous))
    if not staged:
        return

    from app.models.webhook import DeliveryAttempt, DeliveryStatus, EventDefinition, EventLog, Subscription
    from app.services.webhook_service import _build_event_envelope, _evaluate_filter
    with session.no_autoflush:
        codes = {s[1] for s in staged}
        defs = {d.event_code: d for d in session.execute(
            select(EventDefinition).where(EventDefinition.event_code.in_(codes))).scalars()}
        subs = session.execute(select(Subscription).where(Subscription.active_flag.is_(True))).scalars().all()

    now = datetime.now(timezone.utc)
    for obj, code, module, attr, key, previous in staged:
        if obj.id is None:
            obj.id = uuid.uuid4()
        event_def = defs.get(code)
        event_id = uuid.uuid4()
        envelope = _build_event_envelope(
            event_id=event_id, event_code=code, module=event_def.module if event_def else module, occurred_at=now,
            payload=_payload(obj, attr, key, previous), schema_version=event_def.schema_version if event_def else 1,
            reference_type=obj.__tablename__, reference_id=str(obj.id),
            actor_id=_plain(getattr(obj, "created_by_id", None)))
        session.add(EventLog(id=event_id, event_def_id=event_def.id if event_def else None, event_code=code,
                             module=envelope["module"], reference_type=obj.__tablename__, reference_id=str(obj.id),
                             payload=envelope, actor_id=envelope.get("actor_id"), partition_key=str(obj.id), created_at=now))
        for sub in subs:
            if sub.event_codes and code not in sub.event_codes:
                continue
            if not _evaluate_filter(sub.filter_expression, envelope):
                continue
            session.add(DeliveryAttempt(event_log_id=event_id, subscription_id=sub.id, attempt_no=1, status=DeliveryStatus.PENDING))


event.listen(Session, "before_flush", stage_business_events)
