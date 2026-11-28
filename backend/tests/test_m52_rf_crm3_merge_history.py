"""M52 RF CRM-3: after a dedupe merge the CRM activities and the audit rows are kept (DB part needs M52_DB=1).

Customer merge: a CRM opportunity of the merged customer (with two activities) now belongs to the survivor, nothing is lost or
duplicated, the audit row written before the merge stays, a CUSTOMER_MERGED audit row is added; undo gives the records back and adds
a CUSTOMER_MERGE_UNDONE row without removing any earlier one. Contact merge: lifecycle history (the contact's activity trail) moves
to the survivor. Synthetic POVU data only.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.services import dedupe_service as dd

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")
ADMIN = SimpleNamespace(id=None, username="steward", email=None, full_name="Data steward")


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_customer_merge_keeps_crm_activities_and_audit_rows():
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.crm import CRMActivity, CRMActivityType, CRMRecord, CRMRecordType
    from app.models.sales import Customer
    s = uuid.uuid4().hex[:6]
    async with AsyncSessionLocal() as db:
        keep = Customer(code=f"K-{s}", name=f"POVU Duka Kuu {s} Ltd", currency="KES", phone="0711222333")
        dup = Customer(code=f"D-{s}", name=f"POVU Duka Kuu {s}", currency="KES", phone="+254 711 222 333")
        db.add_all([keep, dup])
        await db.flush()
        rec = CRMRecord(record_type=CRMRecordType.OPPORTUNITY, company_name=f"POVU AllClean 1 L deal {s}", assigned_customer_id=dup.id)
        db.add(rec)
        await db.flush()
        acts = [CRMActivity(crm_record_id=rec.id, activity_type=CRMActivityType.CALL, subject=f"Call {s} {i}") for i in range(2)]
        db.add_all(acts)
        db.add(AuditLog(event_type="CUSTOMER_UPDATED", module="sales", target_type="customer", target_id=str(dup.id), details={"note": "before merge"}))
        await db.flush()
        kid, did, rid = keep.id, dup.id, rec.id
        act_ids = sorted(str(a.id) for a in acts)
        await db.commit()

    async def snapshot(db):
        owner = (await db.execute(select(CRMRecord.assigned_customer_id).where(CRMRecord.id == rid))).scalar_one()
        ids = sorted(str(i) for i in (await db.execute(select(CRMActivity.id).where(CRMActivity.crm_record_id == rid))).scalars())
        events = (await db.execute(select(AuditLog.event_type, AuditLog.target_id, AuditLog.details)
                                   .where(AuditLog.target_id.in_([str(kid), str(did)])))).all()
        return owner, ids, events

    async with AsyncSessionLocal() as db:
        log = await dd.merge(db, "customer", kid, did, ADMIN, "same outlet")
        lid = log.id
        await db.commit()
    async with AsyncSessionLocal() as db:
        owner, ids, events = await snapshot(db)
        assert owner == kid                                                    # the deal followed the survivor
        assert ids == act_ids                                                  # same two activities, none lost, none copied
        assert (await db.execute(select(func.count()).select_from(CRMRecord).where(CRMRecord.company_name == f"POVU AllClean 1 L deal {s}"))).scalar_one() == 1
        kinds = [e[0] for e in events]
        assert "CUSTOMER_UPDATED" in kinds                                     # the audit row from before the merge is still there
        merged = [e for e in events if e[0] == "CUSTOMER_MERGED"]
        assert len(merged) == 1 and merged[0][1] == str(kid) and merged[0][2]["merged"] == str(did)
        assert "crm_records" in merged[0][2]["moved_tables"]
    async with AsyncSessionLocal() as db:
        await dd.undo(db, lid, ADMIN)
        await db.commit()
    async with AsyncSessionLocal() as db:
        owner, ids, events = await snapshot(db)
        assert owner == did and ids == act_ids                                 # given back, activities still the same rows
        kinds = [e[0] for e in events]
        assert kinds.count("CUSTOMER_UPDATED") == 1 and kinds.count("CUSTOMER_MERGED") == 1 and kinds.count("CUSTOMER_MERGE_UNDONE") == 1


@pytest.mark.asyncio
async def test_contact_merge_keeps_lifecycle_history_and_audit():
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.audit_log import AuditLog
    from app.models.crm import CRMContact, CRMLifecycleHistory
    s = uuid.uuid4().hex[:6]
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        a = CRMContact(full_name=f"Wanjiru Kamau {s}", email=f"wk{s}@povu-demo.test")
        b = CRMContact(full_name=f"Wanjiru Kamau {s}", phone="0733444555")
        db.add_all([a, b])
        await db.flush()
        db.add_all([CRMLifecycleHistory(contact_id=b.id, from_stage=None, to_stage="LEAD", source="web", changed_at=now),
                    CRMLifecycleHistory(contact_id=b.id, from_stage="LEAD", to_stage="MQL", source="campaign", changed_at=now)])
        await db.flush()
        aid, bid = a.id, b.id
        await db.commit()
    async with AsyncSessionLocal() as db:
        log = await dd.merge(db, "contact", aid, bid, ADMIN, "same buyer")
        lid = log.id
        await db.commit()
    async with AsyncSessionLocal() as db:
        n_keep = (await db.execute(select(func.count()).select_from(CRMLifecycleHistory).where(CRMLifecycleHistory.contact_id == aid))).scalar_one()
        assert n_keep == 2                                                     # the history survived the delete of the merged contact
        ev = (await db.execute(select(AuditLog.details).where(AuditLog.event_type == "CONTACT_MERGED", AuditLog.target_id == str(aid)))).scalars().all()
        assert len(ev) == 1 and ev[0]["merged"] == str(bid) and "crm_lifecycle_history" in ev[0]["moved_tables"]
    async with AsyncSessionLocal() as db:
        await dd.undo(db, lid, ADMIN)
        await db.commit()
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(func.count()).select_from(CRMLifecycleHistory).where(CRMLifecycleHistory.contact_id == bid))).scalar_one() == 2
        assert (await db.execute(select(func.count()).select_from(AuditLog).where(AuditLog.event_type == "CONTACT_MERGE_UNDONE", AuditLog.target_id == str(aid)))).scalar_one() == 1
        assert (await db.execute(select(func.count()).select_from(AuditLog).where(AuditLog.event_type == "CONTACT_MERGED", AuditLog.target_id == str(aid)))).scalar_one() == 1
