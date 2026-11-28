"""M52 RF SA-5: a CRM workflow run that is interrupted mid-way is resumed exactly once by the next tick (DB part needs M52_DB=1).

Graph: trigger -> task "POVU step A" -> wait 1 day -> task "POVU step B" -> end.
* tick 1 runs step A and parks the run (WAITING) - committed;
* tick 2 (after the wait) is KILLED while it executes step B (a BaseException that `process` does not catch, nothing is committed):
  the run still shows the committed state and step B left no trace;
* a worker that still holds the row lock (hung, not yet dropped) makes the next tick skip the run (SKIP LOCKED), not run it twice;
* once the lock is gone the next tick finishes the run: step B exactly once, step A not repeated; a further tick does nothing;
* two ticks started at the same moment on another run still produce each step once.
Synthetic POVU data only; the workflow is archived at the end.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

pytestmark = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the disposable M52 PostgreSQL")


class Crash(BaseException):
    """The worker process dies: not an Exception, so process() cannot record it as a failed run."""


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine():
    yield
    from app.db.session import engine
    await engine.dispose()


def _graph():
    return {"nodes": [
        {"id": "t", "type": "trigger", "config": {"event": "created"}},
        {"id": "a1", "type": "action", "config": {"action_type": "create_task", "payload": {"subject": "POVU step A", "due_in_days": 1}}},
        {"id": "w", "type": "delay", "config": {"days": 1}},
        {"id": "a2", "type": "action", "config": {"action_type": "create_task", "payload": {"subject": "POVU step B", "due_in_days": 1}}},
        {"id": "end", "type": "end"}],
        "edges": [{"from": "t", "to": "a1"}, {"from": "a1", "to": "w"}, {"from": "w", "to": "a2"}, {"from": "a2", "to": "end"}]}


@pytest.mark.asyncio
async def test_interrupted_run_resumes_once(monkeypatch):
    from sqlalchemy import func, select
    from app.db.session import AsyncSessionLocal
    from app.models.crm import CRMActivity, CRMRecord, CRMRecordType, CRMWorkflow, CRMWorkflowRun, CRMWorkflowVersion
    from app.services import crm_workflow_service as wfs

    s = uuid.uuid4().hex[:8]
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        wf = CRMWorkflow(name=f"POVU crash resume {s}", trigger_event=None)
        db.add(wf)
        await db.flush()
        ver = CRMWorkflowVersion(workflow_id=wf.id, version_no=1, graph=_graph(), status="PUBLISHED", published_at=now - timedelta(minutes=5))
        db.add(ver)
        await db.flush()
        wf.published_version_id = ver.id
        recs = [CRMRecord(record_type=CRMRecordType.LEAD, company_name=f"POVU AllClean 1 L duka {i} {s}") for i in range(1)]
        db.add_all(recs)
        await db.flush()
        run_ids = [await wfs.start_run(db, ver, r.id, f"test:{s}:{i}", now) for i, r in enumerate(recs)]
        assert all(run_ids)
        await db.commit()
        rec_ids, ver_id, wf_id = [r.id for r in recs], ver.id, wf.id

    async def subjects(db, rid):
        rows = (await db.execute(select(CRMActivity.subject).where(CRMActivity.crm_record_id == rid))).scalars().all()
        return sorted(rows)

    async def tick(at):
        async with AsyncSessionLocal() as db:
            return await wfs.process(db, now=at)

    # tick 1: step A done, run parked for a day
    await tick(now + timedelta(seconds=1))
    async with AsyncSessionLocal() as db:
        run = await db.get(CRMWorkflowRun, run_ids[0])
        assert run.status == "WAITING" and run.waiting_node == "w" and run.resume_at > now + timedelta(hours=23)
        assert await subjects(db, rec_ids[0]) == ["POVU step A"]

    # tick 2 after the wait is killed while executing step B
    after = now + timedelta(days=2)
    real_act = wfs.auto._act

    async def dying_act(db, rule, record, at):
        out = await real_act(db, rule, record, at)
        if (rule.action_payload or {}).get("subject") == "POVU step B" and record.id == rec_ids[0]:
            raise Crash("worker killed after step B was added, before commit")
        return out

    monkeypatch.setattr(wfs.auto, "_act", dying_act)
    async with AsyncSessionLocal() as db:
        with pytest.raises(Crash):
            await wfs.process(db, now=after)
        await db.rollback()                                              # the dead worker's connection is gone: nothing committed
    monkeypatch.setattr(wfs.auto, "_act", real_act)

    async with AsyncSessionLocal() as db:
        run = await db.get(CRMWorkflowRun, run_ids[0])
        assert run.status == "WAITING" and run.waiting_node == "w" and run.finished_at is None   # as committed by tick 1
        assert await subjects(db, rec_ids[0]) == ["POVU step A"]                                  # step B left no trace

    # a worker that still holds the run's row lock: the next tick skips the run instead of running it a second time
    async with AsyncSessionLocal() as holder, AsyncSessionLocal() as other:
        await holder.execute(select(CRMWorkflowRun.id).where(CRMWorkflowRun.id == run_ids[0]).with_for_update())
        await wfs.process(other, now=after)
        async with AsyncSessionLocal() as check:
            run = await check.get(CRMWorkflowRun, run_ids[0])
            assert run.status == "WAITING" and await subjects(check, rec_ids[0]) == ["POVU step A"]
        await holder.rollback()                                          # the hung worker finally dies

    # the next tick resumes the run exactly once
    await tick(after)
    async with AsyncSessionLocal() as db:
        run = await db.get(CRMWorkflowRun, run_ids[0])
        assert run.status == "DONE" and run.finished_at is not None and run.current_node is None
        assert await subjects(db, rec_ids[0]) == ["POVU step A", "POVU step B"]
        notes = [e.get("note") for e in run.log]
        assert sum(1 for n in notes if isinstance(n, str) and n.startswith("task 'POVU step B'")) == 1
    await tick(after + timedelta(minutes=1))                             # nothing left to do, nothing repeats
    async with AsyncSessionLocal() as db:
        assert await subjects(db, rec_ids[0]) == ["POVU step A", "POVU step B"]

    # two workers ticking at the same moment on two more runs: each step still exactly once
    later = after + timedelta(minutes=5)
    async with AsyncSessionLocal() as db:
        ver = await db.get(CRMWorkflowVersion, ver_id)
        more = [CRMRecord(record_type=CRMRecordType.LEAD, company_name=f"POVU AllClean 5 L duka {i} {s}") for i in range(2)]
        db.add_all(more)
        await db.flush()
        more_runs = [await wfs.start_run(db, ver, r.id, f"test:{s}:more{i}", later) for i, r in enumerate(more)]
        await db.commit()
        more_ids = [r.id for r in more]
    await tick(later + timedelta(seconds=1))                             # step A, parked for a day
    await asyncio.gather(tick(later + timedelta(days=3)), tick(later + timedelta(days=3)))
    async with AsyncSessionLocal() as db:
        for run_id, rid in zip(more_runs, more_ids):
            assert (await db.get(CRMWorkflowRun, run_id)).status == "DONE"
            assert await subjects(db, rid) == ["POVU step A", "POVU step B"]

    async with AsyncSessionLocal() as db:                                # tidy: the workflow stops being published
        (await db.get(CRMWorkflowVersion, ver_id)).status = "ARCHIVED"
        (await db.get(CRMWorkflow, wf_id)).published_version_id = None
        await db.commit()
