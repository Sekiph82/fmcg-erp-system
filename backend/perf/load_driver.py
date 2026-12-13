"""M52.S01.T001 load driver: closed-loop virtual users (httpx asyncio) against a local backend.

python perf/load_driver.py --base http://127.0.0.1:8252 --user admin --password-env M52_ADMIN_PASSWORD   (or M52_TOKEN from perf/mint_token.py) \
       --phases nominal,peak,stress,recovery --duration 60 --out run.json [--backend-pid-port 8252]

Phases: nominal=25 users, peak=100, stress=250, recovery=25 (default sizes, override with --users nominal=25,...).
Budgets mirror docs/PERFORMANCE_BUDGETS.md (class -> p50/p95/p99 ms, error fraction); tier multipliers x1 / x2.5.
Samples backend process CPU/RSS (psutil, process listening on --backend-pid-port), host CPU/RAM and the postgres
container (docker stats). Output: JSON with per-class and per-endpoint percentiles, errors, resource samples, verdicts.
"""
import argparse, asyncio, json, os, random, subprocess, time, uuid
from collections import defaultdict
import httpx
import psutil

# class -> (p50, p95, p99 in ms, error fraction)   -- fixed before measuring, see docs/PERFORMANCE_BUDGETS.md
BUDGETS = {
    "auth": (500, 1200, 2000, 0.001), "list": (150, 500, 1000, 0.001), "crm": (200, 600, 1200, 0.001),
    "search": (300, 800, 1500, 0.001), "warehouse": (400, 1200, 2500, 0.005), "dashboard": (500, 1500, 3000, 0.005),
    "report": (800, 2500, 5000, 0.005), "sync": (400, 1500, 3000, 0.005), "write": (250, 800, 1500, 0.001),
}
TIER_MULT = {"nominal": 1.0, "peak": 2.5, "recovery": 1.5}
PHASE_USERS = {"nominal": 25, "peak": 100, "stress": 250, "recovery": 25}
P = "/api/v1"
# (class, weight, method, path, params)
MIX = [
    ("list", 10, "GET", "/sales/orders/", {"limit": 50}),
    ("list", 6, "GET", "/sales/invoices/", {"limit": 50}),
    ("list", 6, "GET", "/sales/customers/", {"limit": 50}),
    ("crm", 8, "GET", "/crm/records", {"limit": 50}),
    ("crm", 4, "GET", "/crm/leads", {"limit": 50, "status": "OPEN"}),
    ("crm", 6, "GET", "/crm/activities", {"limit": 50}),
    ("crm", 6, "GET", "/crm-contacts", {"limit": 50}),
    ("search", 6, "GET", "/search/", {"q": "Perf"}),
    ("search", 4, "GET", "/crm-contacts", {"q": "Contact 4", "limit": 50}),
    ("warehouse", 5, "GET", "/inventory/stock", {"limit": 50}),
    ("warehouse", 5, "GET", "/inventory/movements", {"limit": 50}),
    ("warehouse", 3, "GET", "/inventory/stock/summary", {}),
    ("warehouse", 2, "GET", "/inventory/aging", {}),
    ("dashboard", 6, "GET", "/dashboard/summary", {}),
    ("dashboard", 3, "GET", "/analytics/sales", {}),
    ("dashboard", 3, "GET", "/crm/dashboard", {}),
    ("dashboard", 2, "GET", "/crm/forecast", {}),
    ("report", 3, "GET", "/sales/reports/summary", {}),
    ("report", 2, "GET", "/crm/reports/pipeline", {}),
    ("report", 2, "GET", "/web-analytics/summary", {}),
    ("sync", 2, "GET", "/data-sync", {}),
    ("sync", 1, "GET", "/data-sync/reconcile/stock", {}),
    ("write", 3, "POST", "/crm-contacts", None),
]
# Endpoints that the T001 baseline found unbounded / N+1 (10-60+ s per call at seed scale; see QUERY_TUNING.md). Excluded from the
# baseline mix so they do not starve the rest of the run; --include-heavy adds them back for the after-T005 run.
HEAVY = [
    ("warehouse", 2, "GET", "/inventory/valuation", {}),
    ("report", 2, "GET", "/finance/reports/receivables", {}),
    ("sync", 1, "GET", "/data-sync/reconcile/invoices", {}),
]
WEIGHTS = [m[1] for m in MIX]


def _git(*args):
    # Stamp results with the code under test; "" when git is unavailable.
    try:
        # cwd is this file's directory so the answer does not depend on where the driver was started from
        return subprocess.run(["git", *args], capture_output=True, text=True, timeout=10,
                              cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _tree_dirty():
    # True when backend/app has uncommitted changes. Uses the repository root, not the current directory, so the result is the
    # same whether the driver is started from the repo root or from backend/. None when git is unavailable.
    root = _git("rev-parse", "--show-toplevel")
    if not root:
        return None
    return bool(_git("-C", root, "status", "--porcelain", "--", "backend/app"))


def pct(xs, q):
    if not xs: return None
    xs = sorted(xs); k = min(len(xs) - 1, int(round(q / 100 * (len(xs) - 1))))
    return round(xs[k], 1)


class Stats:
    def __init__(self):
        self.lat = defaultdict(list); self.err = defaultdict(int); self.n = defaultdict(int); self.status = defaultdict(lambda: defaultdict(int))
        self.writes_ok = 0; self.err_samples = {}

    def add(self, cls, key, ms, status, ok, warm):
        if warm: return
        self.n[(cls, key)] += 1; self.status[(cls, key)][status] += 1
        if ok: self.lat[(cls, key)].append(ms)
        else:
            self.err[(cls, key)] += 1
            self.err_samples.setdefault((cls, key, status), 0); self.err_samples[(cls, key, status)] += 1


async def user(client, token, st, stop_at, warm_until, tag):
    h = {"Cookie": f"erp_access_token={token}"}   # the API authenticates by HttpOnly cookie
    while time.time() < stop_at:
        cls, _, method, path, params = random.choices(MIX, WEIGHTS)[0]
        t = time.perf_counter(); status = 0; ok = False
        try:
            if method == "POST":
                body = {"full_name": f"Perf Writer {tag}", "email": f"w-{uuid.uuid4().hex[:12]}@example.com", "notes": "m52-perf-write"}
                r = await client.post(P + path, json=body, headers=h)
                ok = r.status_code == 201
                if ok and time.time() >= warm_until: st.writes_ok += 1
                elif ok: st.writes_warm = getattr(st, "writes_warm", 0) + 1
            else:
                r = await client.get(P + path, params=params, headers=h)
                ok = r.status_code == 200
            status = r.status_code
        except Exception as e:
            status = type(e).__name__
        st.add(cls, f"{method} {path}", (time.perf_counter() - t) * 1000, status, ok, time.time() < warm_until)
        await asyncio.sleep(random.uniform(0.3, 1.0))


def sample_resources(port, stop, out):
    proc = None
    for c in psutil.net_connections(kind="tcp"):
        if c.status == "LISTEN" and c.laddr.port == port: proc = psutil.Process(c.pid); break
    def tree():   # with --workers the listening process is only the supervisor: measure it and every worker under it
        try: return [proc] + proc.children(recursive=True)
        except psutil.Error: return []
    seen = {}
    def cpu_rss():
        cpu = rss = 0.0
        for q in tree():
            q = seen.setdefault(q.pid, q)   # cpu_percent needs the same Process object between calls
            try: cpu += q.cpu_percent(None); rss += q.memory_info().rss
            except psutil.Error: pass
        return cpu, rss
    if proc: cpu_rss()
    psutil.cpu_percent(None)
    while not stop.is_set():
        time.sleep(3)
        s = {"t": round(time.time(), 1), "host_cpu_pct": psutil.cpu_percent(None), "host_ram_pct": psutil.virtual_memory().percent}
        if proc and proc.is_running():
            cpu, rss = cpu_rss(); s["backend_cpu_pct"] = round(cpu, 1); s["backend_rss_mb"] = round(rss / 1e6, 1)   # sum over the process tree; 100% = one full core
        try:
            r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}", "m49-gate-pg"],
                               capture_output=True, text=True, timeout=10).stdout.strip().split("|")
            s["pg_cpu_pct"] = r[0]; s["pg_mem"] = r[1]
        except Exception: pass
        out.append(s)


async def run_phase(base, token, name, users, duration, warm):
    st = Stats(); samples = []; stop = __import__("threading").Event()
    th = __import__("threading").Thread(target=sample_resources, args=(int(base.rsplit(":", 1)[1]), stop, samples), daemon=True); th.start()
    limits = httpx.Limits(max_connections=users + 10, max_keepalive_connections=users + 10)
    async with httpx.AsyncClient(base_url=base, timeout=30.0, limits=limits) as client:
        now = time.time(); stop_at = now + warm + duration; warm_until = now + warm
        await asyncio.gather(*(user(client, token, st, stop_at, warm_until, f"{name}-{i}") for i in range(users)))
    stop.set(); th.join(timeout=5)
    per_class, per_ep = {}, {}
    for (cls, key), n in st.n.items():
        xs = st.lat[(cls, key)]; e = st.err[(cls, key)]
        per_ep[key] = {"class": cls, "n": n, "errors": e, "p50": pct(xs, 50), "p95": pct(xs, 95), "p99": pct(xs, 99),
                       "statuses": {str(k): v for k, v in st.status[(cls, key)].items()}}
    for cls in BUDGETS:
        xs = [x for (c, _), v in st.lat.items() if c == cls for x in v]; n = sum(v for (c, _), v in st.n.items() if c == cls)
        e = sum(v for (c, _), v in st.err.items() if c == cls)
        if not n: continue
        b = BUDGETS[cls]; m = TIER_MULT.get(name)
        verdict = None
        if m is not None and xs:
            verdict = {"p50": pct(xs, 50) <= b[0] * m, "p95": pct(xs, 95) <= b[1] * m, "p99": pct(xs, 99) <= b[2] * m, "errors": e / n <= b[3]}
            verdict["pass"] = all(verdict.values())
        per_class[cls] = {"n": n, "errors": e, "error_rate": round(e / n, 5), "p50": pct(xs, 50), "p95": pct(xs, 95), "p99": pct(xs, 99),
                          "budget_ms": [round(b[0] * (m or 1)), round(b[1] * (m or 1)), round(b[2] * (m or 1))] if m else None, "verdict": verdict}
    total = sum(st.n.values())
    return {"phase": name, "users": users, "duration_s": duration, "warmup_s": warm, "requests": total,
            "rps": round(total / duration, 1), "errors": sum(st.err.values()), "writes_ok": st.writes_ok,
            "writes_ok_warmup": getattr(st, "writes_warm", 0),
            "error_breakdown": {f"{k[0]}|{k[1]}|{k[2]}": v for k, v in st.err_samples.items()},
            "classes": per_class, "endpoints": per_ep,
            "resources": {"samples": len(samples),
                          "backend_cpu_pct_max": max([s.get("backend_cpu_pct", 0) for s in samples] or [0]),
                          "backend_rss_mb_max": max([s.get("backend_rss_mb", 0) for s in samples] or [0]),
                          "host_cpu_pct_max": max([s["host_cpu_pct"] for s in samples] or [0]),
                          "host_ram_pct_max": max([s["host_ram_pct"] for s in samples] or [0]), "raw": samples}}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8252"); ap.add_argument("--user", required=True)
    ap.add_argument("--password-env", default="M52_ADMIN_PASSWORD"); ap.add_argument("--phases", default="nominal,peak,stress,recovery")
    ap.add_argument("--duration", type=int, default=60); ap.add_argument("--warmup", type=int, default=8)
    ap.add_argument("--include-heavy", action="store_true")
    ap.add_argument("--users", default="", help="override e.g. nominal=10,peak=40"); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    for kv in filter(None, a.users.split(",")):
        k, v = kv.split("="); PHASE_USERS[k] = int(v)
    if a.include_heavy:
        MIX.extend(HEAVY); WEIGHTS[:] = [m[1] for m in MIX]
    login_ms = None
    if os.environ.get("M52_TOKEN"):   # superusers must enrol TOTP on real login; perf/mint_token.py mints a token for the disposable DB
        token = os.environ["M52_TOKEN"]
    else:
        async with httpx.AsyncClient(base_url=a.base, timeout=30) as c:
            t = time.perf_counter()
            r = await c.post(P + "/auth/login", data={"username": a.user, "password": os.environ[a.password_env]})
            login_ms = round((time.perf_counter() - t) * 1000, 1)
            r.raise_for_status(); token = r.json()["access_token"]
    results = {"base": a.base, "include_heavy": a.include_heavy, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "login_ms": login_ms,
               "code_sha": _git("rev-parse", "HEAD"), "tree_dirty": _tree_dirty(),
               "host": {"logical_cpus": psutil.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 1e9, 1),
                        "ram_used_pct_at_start": psutil.virtual_memory().percent}, "phases": []}
    for ph in a.phases.split(","):
        print(f"phase {ph}: {PHASE_USERS[ph]} users, {a.duration}s", flush=True)
        res = await run_phase(a.base, token, ph, PHASE_USERS[ph], a.duration, a.warmup)
        results["phases"].append(res)
        print(f"  rps={res['rps']} errors={res['errors']} " + " ".join(f"{k}:p95={v['p95']}" for k, v in res["classes"].items()), flush=True)
        json.dump(results, open(a.out, "w"), indent=1)
        if ph == "stress":
            # The server keeps executing requests whose clients timed out, so measure how long the backlog takes to drain: probe a cheap
            # authenticated endpoint once a second until 3 consecutive answers are under 1 s (max 300 s).
            t0, good = time.time(), 0
            async with httpx.AsyncClient(base_url=a.base, timeout=30) as pc:
                while time.time() - t0 < 300 and good < 3:
                    t = time.perf_counter()
                    try:
                        r = await pc.get(P + "/inventory/stock", params={"limit": 1}, headers={"Cookie": f"erp_access_token={token}"})
                        good = good + 1 if r.status_code == 200 and time.perf_counter() - t < 1.0 else 0
                    except Exception:
                        good = 0
                    await asyncio.sleep(1)
            results["backlog_drain_seconds_after_stress"] = round(time.time() - t0, 1)
            print(f"  backlog drained after {results['backlog_drain_seconds_after_stress']}s", flush=True)
    json.dump(results, open(a.out, "w"), indent=1)


if __name__ == "__main__":   # profile_driver.py imports BUDGETS / pct / _git / _tree_dirty from here
    asyncio.run(main())
