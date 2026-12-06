"""Standalone contacts, labelled associations and lifecycle stage (M43.S01.T015).

A contact is a person. It links many-to-many to customers (companies), CRM records (leads/deals), helpdesk tickets,
quotations and sales orders through labelled associations (e.g. billing contact, decision maker). Consent and
suppression stay per e-mail address in crm_contact_consents, so they follow the person everywhere.

Lifecycle: SUBSCRIBER < LEAD < MQL < SQL < OPPORTUNITY < CUSTOMER < EVANGELIST (+ OTHER). Automatic updates only move
forward (record created → LEAD, qualified → SQL, converted → OPPORTUNITY, won → CUSTOMER) and every change is
written to the history with its source; a person may move a contact backwards manually with a reason.
Duplicates: one contact per normalised e-mail (partial unique index); creating a second one returns the existing id.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.crm import CRMContact, CRMContactAssociation, CRMLifecycleHistory, CRMRecord, CRMRecordType, CRMStatus

STAGES = ("SUBSCRIBER", "LEAD", "MQL", "SQL", "OPPORTUNITY", "CUSTOMER", "EVANGELIST", "OTHER")
ORDER = {s: i for i, s in enumerate(STAGES[:-1])}
OBJECT_TYPES = ("customer", "crm_record", "ticket", "quotation", "sales_order")
LABELS = ("primary", "billing", "decision_maker", "buyer", "influencer", "champion", "user", "blocker", "finance",
          "technical", "other")


class ContactError(Exception):
    def __init__(self, message: str, status_code: int = 422, existing_id: Optional[UUID] = None):
        super().__init__(message)
        self.status_code, self.existing_id = status_code, existing_id


def norm_email(email: Optional[str]) -> Optional[str]:
    e = (email or "").strip().lower()
    return e or None


async def find_by_email(db: AsyncSession, email: Optional[str]) -> Optional[CRMContact]:
    e = norm_email(email)
    if not e:
        return None
    return (await db.execute(select(CRMContact).where(func.lower(CRMContact.email) == e))).scalar_one_or_none()


async def set_lifecycle(db: AsyncSession, c: CRMContact, stage: str, source: str, actor_id=None,
                        allow_backward: bool = False, reason: Optional[str] = None) -> bool:
    if stage not in STAGES:
        raise ContactError(f"Unknown lifecycle stage {stage}")
    cur = c.lifecycle_stage
    if cur == stage:
        return False
    if not allow_backward and cur in ORDER and stage in ORDER and ORDER[stage] < ORDER[cur]:
        return False                                    # automatic updates never move a contact back
    if allow_backward and cur in ORDER and stage in ORDER and ORDER[stage] < ORDER[cur] and not reason:
        raise ContactError("Moving a contact back needs a reason.")
    c.lifecycle_stage, c.lifecycle_changed_at = stage, datetime.now(timezone.utc)
    db.add(CRMLifecycleHistory(contact_id=c.id, from_stage=cur, to_stage=stage, source=source[:60],
                               reason=(reason or None) and reason[:300], changed_by_id=actor_id,
                               changed_at=c.lifecycle_changed_at))
    return True


async def associate(db: AsyncSession, contact_id: UUID, object_type: str, object_id: UUID, label: str = "primary") -> CRMContactAssociation:
    if object_type not in OBJECT_TYPES:
        raise ContactError(f"Cannot associate with {object_type}")
    if label not in LABELS:
        raise ContactError(f"Unknown association label {label}")
    a = (await db.execute(select(CRMContactAssociation).where(
        CRMContactAssociation.contact_id == contact_id, CRMContactAssociation.object_type == object_type,
        CRMContactAssociation.object_id == object_id, CRMContactAssociation.label == label))).scalar_one_or_none()
    if a is None:
        a = CRMContactAssociation(contact_id=contact_id, object_type=object_type, object_id=object_id, label=label,
                                  created_at=datetime.now(timezone.utc))
        db.add(a)
        await db.flush()
    return a


def _stage_for(rec: CRMRecord) -> str:
    status = getattr(rec.status, "value", rec.status)
    rtype = getattr(rec.record_type, "value", rec.record_type)
    if status == CRMStatus.WON.value:
        return "CUSTOMER"
    if rtype == CRMRecordType.OPPORTUNITY.value:
        return "OPPORTUNITY"
    return "SQL" if rec.qualified_flag else "LEAD"


async def sync_record(db: AsyncSession, rec: CRMRecord, source: str) -> Optional[CRMContact]:
    """Keep the record's primary contact in step with the CRM record (called on create / qualify / convert / win)."""
    if not (rec.contact_email or rec.contact_person_name):
        return None
    c = await find_by_email(db, rec.contact_email)
    if c is None:
        linked = (await db.execute(select(CRMContact).join(
            CRMContactAssociation, CRMContactAssociation.contact_id == CRMContact.id).where(
            CRMContactAssociation.object_type == "crm_record", CRMContactAssociation.object_id == rec.id,
            CRMContactAssociation.label == "primary"))).scalars().first()
        c = linked
    if c is None:
        c = CRMContact(full_name=(rec.contact_person_name or rec.contact_email or "Contact")[:200],
                       email=norm_email(rec.contact_email), phone=rec.contact_phone, company_id=rec.company_id,
                       lifecycle_stage=None, source=f"crm:{source}"[:60])
        db.add(c)
        await db.flush()
    await associate(db, c.id, "crm_record", rec.id, "primary")
    if rec.assigned_customer_id:
        await associate(db, c.id, "customer", rec.assigned_customer_id, "primary")
    await set_lifecycle(db, c, _stage_for(rec), f"crm:{source}")
    return c


async def contacts_for(db: AsyncSession, object_type: str, object_id: UUID) -> list[tuple[CRMContact, str]]:
    rows = (await db.execute(select(CRMContact, CRMContactAssociation.label).join(
        CRMContactAssociation, CRMContactAssociation.contact_id == CRMContact.id).where(
        CRMContactAssociation.object_type == object_type, CRMContactAssociation.object_id == object_id)
        .order_by(CRMContact.full_name))).all()
    return [(c, label) for c, label in rows]


# ── M47.S01.T010 smart properties ────────────────────────────────────────────
# Rule-filled contact properties computed from activity; recomputed by recompute_smart_properties (daily ledger hook).
#   last_order_date   newest sales-order date of the customers the contact is associated with
#   preferred_channel most used of CALL / EMAIL / WHATSAPP / MEETING / VISIT among completed activities on the
#                     contact's CRM records (ties: the most recent one wins)
#   last_objection    text after "#objection" in the newest activity note/description on those records
SMART_KEYS = ("last_order_date", "preferred_channel", "last_objection")
CHANNEL_TYPES = ("CALL", "EMAIL", "WHATSAPP", "MEETING", "VISIT")


async def smart_values(db: AsyncSession, contact_id: UUID) -> dict[str, Optional[str]]:
    return (await smart_values_many(db, [contact_id]))[contact_id]


async def smart_values_many(db: AsyncSession, contact_ids: list[UUID]) -> dict[UUID, dict[str, Optional[str]]]:
    """Smart values for a batch of contacts in four queries (was three or four per contact): last order date over the linked
    customers, preferred channel and the newest #objection over the newest 500 activities of the linked CRM records."""
    import re
    from app.models.crm import CRMActivity, CRMActivityResult
    from app.models.sales import SalesOrder
    customers: dict[UUID, list[UUID]] = {c: [] for c in contact_ids}
    records: dict[UUID, list[UUID]] = {c: [] for c in contact_ids}
    for cid, t, oid in (await db.execute(select(CRMContactAssociation.contact_id, CRMContactAssociation.object_type, CRMContactAssociation.object_id)
                                         .where(CRMContactAssociation.contact_id.in_(contact_ids)))).all():
        if t == "customer":
            customers[cid].append(oid)
        elif t == "crm_record":
            records[cid].append(oid)
    all_customers = {i for v in customers.values() for i in v}
    last_by_customer = dict((await db.execute(select(SalesOrder.customer_id, func.max(SalesOrder.order_date))
                                              .where(SalesOrder.customer_id.in_(all_customers)).group_by(SalesOrder.customer_id))).all()) if all_customers else {}
    acts: dict[UUID, list] = {c: [] for c in contact_ids}
    if any(records.values()):
        link = (select(CRMContactAssociation.contact_id.label("cid"), CRMContactAssociation.object_id.label("rid"))
                .where(CRMContactAssociation.contact_id.in_(contact_ids), CRMContactAssociation.object_type == "crm_record").subquery())
        rn = func.row_number().over(partition_by=link.c.cid, order_by=CRMActivity.created_at.desc()).label("rn")
        ranked = (select(link.c.cid, CRMActivity.activity_type, CRMActivity.result_status, CRMActivity.notes, CRMActivity.description,
                         CRMActivity.created_at, rn).join(CRMActivity, CRMActivity.crm_record_id == link.c.rid).subquery())
        for cid, typ, res, notes, desc, _at, _rn in (await db.execute(select(ranked).where(ranked.c.rn <= 500)
                                                                       .order_by(ranked.c.cid, ranked.c.rn))).all():
            acts[cid].append((getattr(typ, "value", typ), res, notes, desc))
    out = {}
    for cid in contact_ids:
        dates = [last_by_customer[c] for c in customers[cid] if last_by_customer.get(c)]
        last_order = max(dates) if dates else None
        channel = objection = None
        counts: dict[str, int] = {}
        for t, res, _n, _d in acts[cid]:
            if t in CHANNEL_TYPES and res == CRMActivityResult.COMPLETED:
                counts[t] = counts.get(t, 0) + 1
        if counts:
            best = max(counts.values())
            channel = next(t for t, *_ in acts[cid] if counts.get(t) == best)
        for _t, _r, notes, desc in acts[cid]:                       # newest first
            m = re.search(r"#objection\b[:\s]*(.+)", f"{notes or ''}\n{desc or ''}", re.I)
            if m:
                objection = m.group(1).strip().splitlines()[0][:300] or None
                break
        out[cid] = {"last_order_date": last_order.isoformat() if last_order else None, "preferred_channel": channel,
                    "last_objection": objection}
    return out


async def recompute_smart_properties(db: AsyncSession, contact_ids: Optional[list[UUID]] = None) -> int:
    """Recompute smart properties (all contacts, or the given ones). Does not commit. Returns changed values.
    M52 perf: batches of 1000 contacts (four reads and one upsert per batch); was several queries per contact (409 s for 100,000)."""
    from sqlalchemy.dialects.postgresql import insert
    from app.models.m47_platform import CRMContactProperty
    ids = contact_ids if contact_ids is not None else list((await db.execute(select(CRMContact.id).order_by(CRMContact.id))).scalars())
    changed = 0
    for i in range(0, len(ids), 1000):
        chunk = ids[i:i + 1000]
        values = await smart_values_many(db, chunk)
        old: dict[UUID, dict] = {c: {} for c in chunk}
        for p in (await db.execute(select(CRMContactProperty).where(CRMContactProperty.contact_id.in_(chunk),
                                                                     CRMContactProperty.key.in_(SMART_KEYS)))).scalars():
            old[p.contact_id][p.key] = p.value
        now = datetime.now(timezone.utc)
        rows = [{"contact_id": cid, "key": k, "value": v, "source": "SMART", "updated_at": now}
                for cid in chunk for k, v in values[cid].items() if not (old[cid].get(k) == v and (k in old[cid] or v is None))]
        if rows:
            stmt = insert(CRMContactProperty).values(rows)
            await db.execute(stmt.on_conflict_do_update(index_elements=["contact_id", "key"],
                                                        set_={"value": stmt.excluded.value, "source": "SMART", "updated_at": stmt.excluded.updated_at}))
            changed += len(rows)
    return changed
