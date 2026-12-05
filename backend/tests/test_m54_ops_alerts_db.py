"""M54.S02.T001 quality, batch and maintenance events in POVU CONNECT, disposable PostgreSQL + in-memory Synapse fake: a failed QC
inspection, a lot put on hold, an active recall reach the quality approvers and a new breakdown reaches the maintenance editors as ERP
notifications (once each, after commit) and then as POVU CONNECT notices; staff without the right get nothing; a rolled-back change
tells nobody."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import date, datetime, timezone

import pytest
import pytest_asyncio

from tests.test_m54_connect_notices_db import FakeSynapse

pytestmark = pytest.mark.skipif(os.environ.get("ECO_DB") != "1", reason="requires the task-owned disposable PostgreSQL")


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    from app.db.session import engine
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_quality_and_maintenance_events_reach_the_right_staff(monkeypatch):
    from sqlalchemy import select
    from app.core.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.ecosystem_identity import IdentityLink
    from app.models.inventory import Lot
    from app.models.maintenance import Asset, BreakdownRecord
    from app.models.notifications import ConnectNotice, Notification
    from app.models.quality import LotQualityStatus, QCInspection, QCStatus, QCType, ReleaseStatus
    from app.models.role import Permission, Role
    from app.models.traceability import RecallHeader, RecallSeverity, RecallStatus, RecallTrigger, RecallType
    from app.models.user import User
    from app.services import connect_directory as cd, ops_alerts, web_push_service

    s = uuid.uuid4().hex[:8]
    fake = FakeSynapse({f"sub-qa-{s}": f"@qa{s}:connect.povu-demo.test"})
    monkeypatch.setattr(cd, "_admin", fake)
    monkeypatch.setattr(settings, "CONNECT_ADMIN_URL", "http://synapse.invalid")
    monkeypatch.setattr(settings, "CONNECT_ADMIN_TOKEN", "fake")
    web_push_service.install_notification_hook()
    ops_alerts.install_hook()
    iss = "http://localhost:8180/realms/povu"

    async def perm(db, code):
        return (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none() \
            or Permission(code=code, name=code, module=code.split(".")[0], action=code.split(".")[1])

    async with AsyncSessionLocal() as db:
        qa_role = Role(name=f"QA approver {s}", permissions=[await perm(db, "quality.approve")])
        mt_role = Role(name=f"Maintenance {s}", permissions=[await perm(db, "maintenance.edit")])
        sales_role = Role(name=f"Sales {s}", permissions=[await perm(db, "sales.edit")])
        mk = lambda n, r: User(email=f"{n}-{s}@povu-demo.example.com", username=f"{n}{s}", full_name=f"POVU {n}",  # noqa: E731
                               hashed_password="x", is_active=True, roles=[r])
        qa, tech, rep = mk("qa", qa_role), mk("tech", mt_role), mk("rep", sales_role)
        db.add_all([qa, tech, rep])
        await db.flush()
        db.add(IdentityLink(user_id=qa.id, issuer=iss, subject=f"sub-qa-{s}"))
        asset = Asset(asset_no=f"FILL-{s}", name=f"POVU filling line {s}")
        lot = Lot(lot_number=f"POVU-DISH-{s}")
        db.add_all([asset, lot])
        await db.flush()
        insp = QCInspection(inspection_no=f"QC-{s}", qc_type=QCType.IN_PROCESS, status=QCStatus.IN_PROGRESS, inspection_date=date.today())
        lqs = LotQualityStatus(lot_id=lot.id, release_status=ReleaseStatus.RELEASED)
        rec = RecallHeader(recall_no=f"RCL-{s}", recall_type=RecallType.market, recall_reason="Cap seal leak",
                           trigger_source=RecallTrigger.complaint, severity_level=RecallSeverity.critical,
                           status=RecallStatus.draft, initiation_datetime=datetime.utcnow())
        db.add_all([insp, lqs, rec])
        await db.commit()
        qa_id, tech_id, rep_id = qa.id, tech.id, rep.id

        insp.status = QCStatus.FAILED
        lqs.release_status = ReleaseStatus.ON_HOLD
        rec.status = RecallStatus.active
        db.add(BreakdownRecord(breakdown_no=f"BD-{s}", asset_id=asset.id, start_time=datetime.now(timezone.utc), reason="Capper jammed"))
        await db.commit()

        rec.status = RecallStatus.contained                  # not an alert state
        insp.status = QCStatus.PASSED
        lqs.release_status = ReleaseStatus.REJECTED
        await db.flush()
        await db.rollback()                                  # rolled back: tells nobody
        await asyncio.sleep(1.0)

        def titles(uid):
            return select(Notification.title).where(Notification.user_id == str(uid))
        qa_t = set((await db.execute(titles(qa_id))).scalars())
        assert qa_t == {f"QC inspection QC-{s} failed", f"Lot POVU-DISH-{s} is on hold", f"Recall RCL-{s} is active"}
        assert set((await db.execute(titles(tech_id))).scalars()) == {f"Breakdown BD-{s} (MEDIUM)"}
        assert list((await db.execute(titles(rep_id))).scalars()) == []

        ids = (await db.execute(select(Notification.notification_id).where(Notification.user_id == str(qa_id)))).scalars().all()
        rows = (await db.execute(select(ConnectNotice.status).where(ConnectNotice.notification_id.in_(ids)))).scalars().all()
        assert sorted(rows) == ["sent"] * 3                  # the QA approver reads them in POVU CONNECT
        bodies = [b for (_, b, _) in fake.events.values()]
        assert any(b.startswith(f"Lot POVU-DISH-{s} is on hold\nLot POVU-DISH-{s} was set to ON_HOLD.") for b in bodies)

