"""M52 RF CRM-4: team scope on CRM list, detail and export (no database; the endpoint functions run through the real router).

A user holding crm.view_own_team (+ crm.export_own_team) and a sales_team access scope sees, opens and exports only the
records of their own team. Two synthetic POVU teams, one record without a team. Synthetic data only.
"""
from __future__ import annotations

import csv
import io
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import crm_pipeline
from app.core.access_control import can_modify_record, can_view_record
from app.core.deps import get_current_user, get_db
from app.models.crm import (CRMAccountType, CRMRecord, CRMRecordType, CRMSourceType, CRMStatus, CRMTemperature)

TEAM_A, TEAM_B = "POVU-TEAM-NAIROBI", "POVU-TEAM-MOMBASA"


def _rec(name, team):
    return CRMRecord(id=uuid.uuid4(), record_type=CRMRecordType.OPPORTUNITY, account_type=CRMAccountType.RETAILER,
                     company_name=name, source_type=CRMSourceType.MANUAL, currency="KES", lead_score=0,
                     temperature=CRMTemperature.COLD, status=CRMStatus.OPEN, qualified_flag=False, sales_team_id=team)


REC_A1, REC_A2 = _rec("POVU AllClean 1 L - Mama Mboga A1", TEAM_A), _rec("POVU AllClean 1 L - Duka A2", TEAM_A)
REC_B1, REC_NONE = _rec("POVU AllClean 5 L - Kiosk B1", TEAM_B), _rec("POVU AllClean 1 L - No team", None)
ALL = [REC_A1, REC_A2, REC_B1, REC_NONE]


def _scope(team, can_export=True):
    return SimpleNamespace(scope_type="sales_team", scope_id=team, scope_name=None, is_active=True, can_view=True,
                           can_edit=True, can_create=True, can_export=can_export, can_delete=False, can_approve=False,
                           can_cancel=False)


def _user(*codes, team=None, can_export=True, superuser=False):
    perms = [SimpleNamespace(code=c, module=c.split(".")[0], action=c.split(".", 1)[1], is_active=True) for c in codes]
    role = SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])
    scopes = [_scope(team, can_export)] if team else []
    return SimpleNamespace(id=uuid.uuid4(), is_superuser=superuser, roles=[role], access_scopes=scopes,
                           full_name="u", username="u", email="u@povu-demo.test")


@pytest.fixture
def client(monkeypatch):
    by_id = {str(r.id): r for r in ALL}

    async def get_records(_db, record_type=None, **_k):
        return list(ALL)

    async def get_record(_db, record_id):
        return by_id.get(str(record_id))

    monkeypatch.setattr(crm_pipeline.svc, "get_records", get_records)
    monkeypatch.setattr(crm_pipeline.svc, "get_record", get_record)
    app = FastAPI()
    app.include_router(crm_pipeline.router, prefix="/crm")

    async def _db():
        yield object()

    app.dependency_overrides[get_db] = _db

    def as_(user):
        app.dependency_overrides[get_current_user] = lambda: user
        return TestClient(app)

    return as_


def _exported_names(resp):
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    return sorted(row["company_name"] for row in csv.DictReader(io.StringIO(resp.text)))


def test_team_user_lists_only_own_team(client):
    c = client(_user("crm.view_own_team", team=TEAM_A))
    r = c.get("/crm/records")
    assert r.status_code == 200
    assert sorted(x["company_name"] for x in r.json()) == sorted([REC_A1.company_name, REC_A2.company_name])
    other = client(_user("crm.view_own_team", team=TEAM_B)).get("/crm/records").json()
    assert [x["company_name"] for x in other] == [REC_B1.company_name]


def test_team_user_detail_other_team_is_403(client):
    c = client(_user("crm.view_own_team", team=TEAM_A))
    assert c.get(f"/crm/records/{REC_A1.id}").status_code == 200
    assert c.get(f"/crm/records/{REC_B1.id}").status_code == 403
    assert c.get(f"/crm/records/{REC_NONE.id}").status_code == 403       # a record without a team is not anyone's team record


def test_team_user_export_has_only_own_team_rows(client):
    c = client(_user("crm.view_own_team", "crm.export_own_team", team=TEAM_A))
    resp = c.get("/crm/records/export")
    assert _exported_names(resp) == sorted([REC_A1.company_name, REC_A2.company_name])
    assert REC_B1.company_name not in resp.text and TEAM_B not in resp.text
    assert "attachment" in resp.headers["content-disposition"]


def test_export_needs_the_export_right_in_the_scope(client):
    assert client(_user("crm.view_own_team", team=TEAM_A)).get("/crm/records/export").status_code == 403   # no export permission
    # permission but the team scope row does not carry can_export: header only, no data rows
    c = client(_user("crm.view_own_team", "crm.export_own_team", team=TEAM_A, can_export=False))
    assert _exported_names(c.get("/crm/records/export")) == []


def test_company_wide_viewer_and_superuser_see_everything(client):
    wide = client(_user("crm.view_all", "crm.export_all"))
    assert len(wide.get("/crm/records").json()) == 4
    assert len(_exported_names(wide.get("/crm/records/export"))) == 4
    assert len(_exported_names(client(_user(superuser=True)).get("/crm/records/export"))) == 4


def test_record_helpers_agree_with_the_endpoints():
    u = _user("crm.view_own_team", "crm.edit_own_team", team=TEAM_A)
    assert can_view_record(u, "crm", REC_A1) and not can_view_record(u, "crm", REC_B1)
    assert can_modify_record(u, "crm", "edit", REC_A1) and not can_modify_record(u, "crm", "edit", REC_B1)
    assert not can_modify_record(u, "crm", "export", REC_A1)          # export permission not held
