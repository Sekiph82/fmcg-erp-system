"""M52 G30: NPD project creation and stage-gate approval.
* create_project added the IDEA gates before the project had an id, so every create failed with a NOT NULL error on npd_stage_gates.project_id.
* approve_gate stored a name typed in the page; the approver is now the signed-in user."""
import uuid
from types import SimpleNamespace

import pytest

from app.api.v1.endpoints import npd_workflow as npd
from app.models.npd import NPDProject, NPDStageGate


class FakeDB:
    """Assigns ids at flush like the ORM, and refuses a commit of gates without a project id like the database."""
    def __init__(self, result=None):
        self.added, self.result = [], result

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for o in self.added:
            if getattr(o, "id", None) is None:
                o.id = uuid.uuid4()

    async def commit(self):
        await self.flush()
        bad = [g for g in self.added if isinstance(g, NPDStageGate) and g.project_id is None]
        assert not bad, f"{len(bad)} stage gate(s) without project_id"

    async def refresh(self, obj):
        return None

    async def execute(self, _stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: self.result)


USER = SimpleNamespace(id=uuid.uuid4(), username="m52_quality_manager", full_name="POVU Quality Lead")


@pytest.mark.asyncio
async def test_create_project_links_every_seeded_gate_to_the_project():
    db = FakeDB()
    out = await npd.create_project(npd.ProjectIn(name="POVU stain remover 500ml"), db=db, current_user=USER)
    proj = next(o for o in db.added if isinstance(o, NPDProject))
    gates = [o for o in db.added if isinstance(o, NPDStageGate)]
    assert gates and all(g.project_id == proj.id for g in gates)
    assert out["id"] == str(proj.id)


@pytest.mark.asyncio
async def test_gate_approver_is_the_signed_in_user_not_the_typed_name():
    gate = NPDStageGate(id=uuid.uuid4(), project_id=uuid.uuid4(), department="QA")
    out = await npd.approve_gate(str(gate.project_id), str(gate.id), npd.GateApproveIn(approved_by="Somebody Else"), db=FakeDB(gate), current_user=USER)
    assert gate.approved_flag is True
    assert gate.approved_by == "POVU Quality Lead (m52_quality_manager)" == out["approved_by"]
