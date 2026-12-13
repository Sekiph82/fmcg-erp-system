"""Server perf kit (backend/perf/profile_driver.py, seed_field_reps.py, profile_report.py): pure helpers only, no database, no server."""
import importlib.util
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "perf"))
if importlib.util.find_spec("psutil") is None:   # psutil is a driver-host tool, not a backend requirement; the helpers tested here never call it
    sys.modules["psutil"] = types.ModuleType("psutil")

import profile_driver as pd  # noqa: E402
import profile_report  # noqa: E402
import seed_field_reps as sfr  # noqa: E402


def test_split_users_follows_the_mix_and_sums_to_total():
    mix = pd.parse_mix("field=300,factory=50,hq=10")
    assert pd.split_users(360, mix) == {"field": 300, "factory": 50, "hq": 10}
    for total in (1, 6, 60, 120, 240, 359, 600, 1000):
        assert sum(pd.split_users(total, mix).values()) == total
    assert pd.split_users(600, mix) == {"field": 500, "factory": 83, "hq": 17}


def test_parse_mix_and_think_reject_bad_input():
    assert pd.parse_think("field=1-3")["field"] == (1.0, 3.0)
    assert pd.parse_think("")["hq"] == (15.0, 60.0)
    for bad in ("shop=1", "field=-1", "field=0,factory=0,hq=0"):
        with pytest.raises(ValueError):
            pd.parse_mix(bad)
    for bad in ("field=5-1", "office=1-2"):
        with pytest.raises(ValueError):
            pd.parse_think(bad)


def test_capacity_stops_at_the_first_failing_step():
    steps = [{"users": 60, "pass": True}, {"users": 120, "pass": True}, {"users": 240, "pass": False, "failing_classes": ["report"]},
             {"users": 360, "pass": True}]
    best, first = pd.capacity(steps)
    assert best == 120 and first["users"] == 240
    assert pd.capacity([{"users": 60, "pass": True}]) == (60, None)


def test_every_seeded_persona_has_screens_and_screens_name_known_personas():
    personas = {u["persona"] for u in sfr.plan_users(3, 3, 2)}
    assert personas == {"field_rep", *sfr.FACTORY_PERSONAS, *sfr.HQ_PERSONAS}
    for u in sfr.plan_users(1, 3, 2):
        assert pd.screens_for(u["klass"], u["persona"]), u
    for klass, name, weight, who, fn in pd.SCREENS:
        assert who <= personas and weight > 0 and callable(fn), name
        assert all(pd.BUDGETS.get(c) for c in ("list", "write", "report", "dashboard", "warehouse", "search"))
    assert any(s[1] == "field_open_app" for s in pd.screens_for("field", "field_rep"))


def test_plan_users_order_puts_every_factory_persona_first():
    users = sfr.plan_users(2, 5, 3)
    assert [u["username"] for u in users[:2]] == ["perf_field_0001", "perf_field_0002"]
    factory = [u["persona"] for u in users if u["klass"] == "factory"]
    assert set(factory[:3]) == set(sfr.FACTORY_PERSONAS)
    assert [u["persona"] for u in users if u["klass"] == "hq"] == ["cfo", "ceo", "cfo"]
    assert sfr.db_name("postgresql://postgres@h:1/m52_perf?sslmode=disable") == "m52_perf"


def test_summarize_verdicts_and_report_render():
    rec = pd.Recorder()
    now = 1000.0
    for i in range(20):   # list calls well inside budget, one report call far outside
        rec.calls.append((now + i, "field", "field_route", "list", "GET /field/today", 50.0, 200, True))
        rec.screens.append((now + i, "field", "field_route", 50.0, True))
    rec.calls.append((now + 5, "hq", "receivables", "report", "GET /finance/reports/receivables", 9000.0, 200, True))
    rec.calls.append((now + 6, "hq", "receivables", "report", "GET /finance/reports/receivables", 0.0, 500, False))
    st = pd.summarize(rec, now, now + 30, 30)
    assert st["classes"]["list"]["verdict"]["pass"] is True
    assert st["classes"]["report"]["verdict"]["pass"] is False and st["errors"] == 1
    assert st["screens_detail"]["field/field_route"]["screens"] == 20
    st.update({"users": 6, "by_class_users": {"field": 5, "factory": 1, "hq": 0}, "tokens_reused": {},
               "resources": pd.resource_summary([], now, now + 30), "pass": False, "failing_classes": ["report"]})
    d = {"kind": "profile", "started": "x", "code_sha": "abc", "tree_dirty": False, "host": {"logical_cpus": 4, "ram_gb": 8},
         "config": {"mix": {}, "think_s": {}, "poll_s": 60, "step_duration_s": 30, "warmup_s": 5, "tier_mult": 1.0},
         "steps": [st], "max_users_within_budget": 0, "first_failure": {"users": 6, "classes": ["report"]}, "writes_ok": {}}
    md = profile_report.render(json.loads(json.dumps(d)), "t.json")
    assert "max users within budget: 0" in md and "| 6 | 5/1/0 |" in md and "FAIL" in md


def test_tokens_file_is_written_private(tmp_path):
    p = tmp_path / "tokens.json"
    sfr.write_private(str(p), {"users": [{"username": "perf_field_0001", "token": "t"}]})
    assert json.loads(p.read_text())["users"][0]["username"] == "perf_field_0001"
    if os.name == "posix":
        assert (p.stat().st_mode & 0o777) == 0o600
