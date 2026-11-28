"""M52 RF CRM-5: POST /crm/records/bulk-edit is all-or-nothing (no database; the endpoint runs through the real router).

* success path: every record changes and the batch is committed once;
* one record outside the caller's team scope in the batch -> 403 naming it, NOTHING changed, nothing committed;
* a missing id -> 404, nothing changed; a record whose status forbids an edit -> 403 (422 inside) and nothing changed;
* moving records into a team the caller has no edit right in is refused for the whole batch;
* a field outside the whitelist (stage, company_name) -> 422, nothing changed.
Synthetic POVU data only.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import crm_pipeline
from app.core.deps import get_current_user, get_db
from app.models.crm import (CRMAccountType, CRMRecord, CRMRecordType, CRMSourceType, CRMStatus, CRMTemperature)

TEAM_A, TEAM_B = "POVU-TEAM-NAIROBI", "POVU-TEAM-MOMBASA"


def _rec(name, team, status=CRMStatus.OPEN):
    return CRMRecord(id=uuid.uuid4(), record_type=CRMRecordType.OPPORTUNITY, account_type=CRMAccountType.RETAILER,
                     company_name=name, source_type=CRMSourceType.MANUAL, currency="KES", lead_score=0,
                     temperature=CRMTemperature.COLD, status=status, qualified_flag=False, sales_team_id=team,
                     assigned_rep_id="rep-old")


def _user(*teams):
    perms = [SimpleNamespace(code=c, module="crm", action=c.split(".", 1)[1], is_active=True)
             for c in ("crm.view_own_team", "crm.edit_own_team")]
    scopes = [SimpleNamespace(scope_type="sales_team", scope_id=t, scope_name=None, is_active=True, can_view=True, can_edit=True)
              for t in teams]
    role = SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])
    return SimpleNamespace(id=uuid.uuid4(), is_superuser=False, roles=[role], access_scopes=scopes, full_name="u",
                           username="u", email="u@povu-demo.test")


class _DB:
    def __init__(self):
        self.commits = self.rollbacks = 0

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def env(monkeypatch):
    recs = {r.id: r for r in (_rec("POVU AllClean 1 L - A1", TEAM_A), _rec("POVU AllClean 1 L - A2", TEAM_A),
                              _rec("POVU AllClean 5 L - B1", TEAM_B), _rec("POVU AllClean 1 L - A won", TEAM_A, CRMStatus.WON))}
    a1, a2, b1, won = list(recs.values())
    db = _DB()

    async def get_locked(_db, ids):
        return [recs[i] for i in ids if i in recs]

    monkeypatch.setattr(crm_pipeline.svc, "get_records_locked", get_locked)
    app = FastAPI()
    app.include_router(crm_pipeline.router, prefix="/crm")

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db

    def post(user, ids, changes):
        app.dependency_overrides[get_current_user] = lambda: user
        return TestClient(app).post("/crm/records/bulk-edit", json={"ids": [str(i) for i in ids], "changes": changes})

    return SimpleNamespace(post=post, db=db, a1=a1, a2=a2, b1=b1, won=won, recs=recs)


def _unchanged(*recs):
    return all(r.temperature == CRMTemperature.COLD and r.assigned_rep_id == "rep-old" for r in recs)


def test_success_changes_every_record_and_commits_once(env):
    r = env.post(_user(TEAM_A), [env.a1.id, env.a2.id], {"temperature": "HOT", "assigned_rep_id": "rep-new"})
    assert r.status_code == 200 and r.json()["updated"] == 2 and sorted(r.json()["ids"]) == sorted([str(env.a1.id), str(env.a2.id)])
    assert env.a1.temperature == env.a2.temperature == CRMTemperature.HOT
    assert env.a1.assigned_rep_id == env.a2.assigned_rep_id == "rep-new"
    assert env.db.commits == 1 and env.b1.temperature == CRMTemperature.COLD          # untouched record stays untouched


def test_one_out_of_scope_record_refuses_the_whole_batch(env):
    r = env.post(_user(TEAM_A), [env.a1.id, env.b1.id, env.a2.id], {"temperature": "HOT", "assigned_rep_id": "rep-new"})
    assert r.status_code == 403
    denied = r.json()["detail"]["records"]
    assert [d["id"] for d in denied] == [str(env.b1.id)]
    assert _unchanged(env.a1, env.a2, env.b1) and env.db.commits == 0 and env.db.rollbacks >= 1


def test_missing_id_is_404_and_nothing_changes(env):
    ghost = uuid.uuid4()
    r = env.post(_user(TEAM_A), [env.a1.id, ghost], {"temperature": "HOT"})
    assert r.status_code == 404 and r.json()["detail"]["ids"] == [str(ghost)]
    assert _unchanged(env.a1) and env.db.commits == 0


def test_record_status_that_forbids_edit_refuses_the_batch(env):
    r = env.post(_user(TEAM_A), [env.a1.id, env.won.id], {"temperature": "HOT"})
    assert r.status_code == 403 and [d["id"] for d in r.json()["detail"]["records"]] == [str(env.won.id)]
    assert env.a1.temperature == CRMTemperature.COLD and env.db.commits == 0


def test_moving_into_a_team_without_the_right_is_refused(env):
    r = env.post(_user(TEAM_A), [env.a1.id, env.a2.id], {"sales_team_id": TEAM_B})
    assert r.status_code == 403 and len(r.json()["detail"]["records"]) == 2
    assert env.a1.sales_team_id == env.a2.sales_team_id == TEAM_A and env.db.commits == 0
    ok = env.post(_user(TEAM_A, TEAM_B), [env.a1.id, env.a2.id], {"sales_team_id": TEAM_B})
    assert ok.status_code == 200 and env.a1.sales_team_id == env.a2.sales_team_id == TEAM_B and env.db.commits == 1


@pytest.mark.parametrize("changes", [{"stage_id": str(uuid.uuid4())}, {"company_name": "Renamed"}, {"temperature": "HOT", "notes": "x"}, {}])
def test_field_outside_the_whitelist_is_422(env, changes):
    r = env.post(_user(TEAM_A), [env.a1.id], changes)
    assert r.status_code == 422
    assert env.a1.temperature == CRMTemperature.COLD and env.a1.company_name == "POVU AllClean 1 L - A1" and env.db.commits == 0


def test_invalid_value_is_422_and_nothing_changes(env):
    r = env.post(_user(TEAM_A), [env.a1.id, env.a2.id], {"temperature": "BOILING"})
    assert r.status_code == 422 and _unchanged(env.a1, env.a2) and env.db.commits == 0
