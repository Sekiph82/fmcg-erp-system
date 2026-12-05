"""M56.S05.T001 monitoring sidecar: the seed list covers every /ready component and every job heartbeat, holds no literal secret,
the dry-run plan masks secrets and reports missing values; the compose service is pinned by digest, profile-gated, loopback only.
No database, no Kuma."""
import importlib.util
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MON = ROOT / "ops" / "monitoring"


def seed():
    spec = importlib.util.spec_from_file_location("seed_kuma", MON / "seed_kuma.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_seed_list_covers_every_heartbeat_job_and_ready_component():
    from app.services import hub_tick
    cfg = json.loads((MON / "monitors.json").read_text(encoding="utf-8"))
    src = (ROOT / "backend/app/services/crm_automation_service.py").read_text(encoding="utf-8")
    stages = re.findall(r'await stage\("([a-z_]+)"', src)
    want = {f"crm.{s}" for s in stages} | {"hub." + j.__name__.lstrip("_") for j in hub_tick.JOBS}
    assert len(stages) >= 9 and set(cfg["heartbeat_jobs"]) == want
    hb = [m for m in cfg["monitors"] if m.get("url", "").endswith("/api/v1/ops/job-heartbeats")]
    assert hb and hb[0]["type"] == "json-query" and hb[0]["jsonPath"] == "stale_count" and hb[0]["expectedValue"] == "0"
    main_src = (ROOT / "backend/app/main.py").read_text(encoding="utf-8")
    ready = main_src[main_src.index("async def readiness"):main_src.index('@app.get("/health")')]
    assert set(re.findall(r'"(database)":', ready)) == set(cfg["ready_components"])
    urls = {m["url"] for m in cfg["monitors"] if "url" in m}
    assert {"http://backend:8000/ready", "http://backend:8000/health", "http://backend:8000/metrics"} <= urls
    types = {m["type"] for m in cfg["monitors"]}
    assert {"http", "keyword", "json-query", "port", "sip-options"} <= types


def test_no_literal_secret_in_the_seed_list():
    cfg = json.loads((MON / "monitors.json").read_text(encoding="utf-8"))

    def walk(o, key=""):
        if isinstance(o, dict):
            for k, v in o.items():
                yield from walk(v, k)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v, key)
        else:
            yield key, o
    for k, v in walk(cfg):
        if re.search(r"token|password|authorization|secret|apikey|privatekey", k.lower()):
            assert re.fullmatch(r"(Bearer )?\$\{[A-Z0-9_]+\}", str(v)), (k, v)


def test_dry_run_plan_masks_secrets_and_reports_missing():
    s = seed()
    cfg = s.load()
    env = {"OPS_HEARTBEAT_TOKEN": "hb-secret-value-1", "METRICS_TOKEN": "metrics-secret-2", "ERP_PUBLIC_URL": "https://erp.povu-demo.test",
           "KUMA_MATRIX_HOMESERVER_URL": "https://connect.povu-demo.test", "KUMA_MATRIX_ROOM_ID": "!ops:povu-demo.test",
           "KUMA_MATRIX_ACCESS_TOKEN": "matrix-secret-3"}
    notes, mons, problems = s.plan(cfg, env)
    assert [p for p in problems if p.startswith("notification 'Ops e-mail'")] and not [p for p in problems if p.startswith("monitor")]
    names = {m["name"] for m in mons}
    assert "ERP job heartbeats" in names and "SIP trunk OPTIONS" not in names     # optional, no SIP host: skipped
    hb = next(m for m in mons if m["name"] == "ERP job heartbeats")
    assert hb["headers"]["Authorization"] == "Bearer hb-secret-value-1" and "covers" not in hb
    shown = json.dumps([s.masked(x) for x in notes + mons])
    assert "secret" not in shown and "***" in shown
    env["SIP_TRUNK_HOST"] = "sip.povu-demo.test"
    assert "SIP trunk OPTIONS" in {m["name"] for m in s.plan(cfg, env)[1]}


def test_compose_service_is_pinned_profiled_and_loopback_only():
    doc = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    k = doc["services"]["uptime-kuma"]
    assert re.fullmatch(r"louislam/uptime-kuma:2@sha256:[0-9a-f]{64}", k["image"])
    assert k["profiles"] == ["monitoring"] and k["ports"] == ["127.0.0.1:3001:3001"]
    assert "uptime_kuma_data" in doc["volumes"] and "environment" not in k
