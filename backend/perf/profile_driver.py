"""Server perf kit: mixed-profile capacity driver (field reps / factory / HQ users, each with its own token and think time).

    python perf/profile_driver.py --base http://127.0.0.1:8252 --tokens tokens.json --out profile.json \
        [--steps 60,120,240,360,480,600] [--mix field=300,factory=50,hq=10] [--step-duration 180] [--warmup 60] \
        [--think field=20-60,factory=10-40,hq=15-60] [--poll-s 60] [--containers m49-gate-pg] [--walk-all-first]

Model: "users on site". Every virtual user (VU) belongs to a class (field / factory / hq) and a persona (its seeded role),
and loops: pick a screen allowed for its persona (weighted), issue that screen's API calls in sequence exactly as the page
does on load / on the action, then think for uniform(lo, hi) seconds. While a user is signed in, the notification bell polls
its unread count every --poll-s seconds (NotificationBell.tsx POLL_MS = 60 s). With think times of 10-60 s the server sees
roughly users / (think + screen time) screens per second, so the request rate follows the user count, not the server's
speed (close to an open arrival model as long as responses stay well under the think time).

Ramp: --steps is the TOTAL number of users per step, split over the classes in --mix proportions (largest remainder).
Users are added on top of the previous step (new ones start staggered over their think range); every step measures
--step-duration seconds after --warmup seconds. Budgets: load_driver.BUDGETS at tier multiplier 1.0 (nominal budgets:
these are normal working-day loads). "max_users_within_budget" = the largest step size up to which every step passed.

Tokens: perf/seed_field_reps.py --tokens-out (one token per seeded user). When a step needs more users of a class than
tokens exist, tokens are reused (reported in the output; field reps then share a route).
Writes: field check-ins (POST /field/visits) and orders (POST /field/orders, client_ref prefix "pfk-", DRAFT orders with
offline_id 'field:pfk-...') and factory production plans (POST /production/plans/, plan_no PERF-PP-...). Pass the reported
field_orders_ok to integrity_check.py --field-orders.
"""
import argparse, asyncio, json, os, platform, random, subprocess, sys, threading, time, uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import httpx
import psutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from load_driver import BUDGETS, _git, _tree_dirty, pct  # noqa: E402  (single source of the budgets)

P = "/api/v1"
TIER_MULT = 1.0
DEFAULT_THINK = {"field": (20.0, 60.0), "factory": (10.0, 40.0), "hq": (15.0, 60.0)}
DEFAULT_MIX = {"field": 300, "factory": 50, "hq": 10}
SEARCHES = ("", "Detergent", "Dish", "Soap", "Hand Wash", "Bleach", "Floor")   # POVU home-care catalogue words


def parse_kv(text: str) -> dict:
    out = {}
    for kv in filter(None, (x.strip() for x in text.split(","))):
        k, v = kv.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def parse_mix(text: str) -> dict:
    mix = {k: float(v) for k, v in parse_kv(text).items()}
    bad = set(mix) - set(DEFAULT_MIX)
    if bad or not mix or any(v < 0 for v in mix.values()) or not sum(mix.values()):
        raise ValueError(f"bad --mix {text!r}: classes are field/factory/hq with non-negative weights")
    return mix


def parse_think(text: str) -> dict:
    think = dict(DEFAULT_THINK)
    for k, v in parse_kv(text).items():
        if k not in DEFAULT_THINK:
            raise ValueError(f"bad --think class {k!r}")
        lo, hi = (float(x) for x in v.split("-", 1))
        if not 0 <= lo <= hi:
            raise ValueError(f"bad --think range {v!r}")
        think[k] = (lo, hi)
    return think


def split_users(total: int, mix: dict) -> dict:
    """Largest-remainder split of total users over the classes in proportion to mix."""
    s = sum(mix.values())
    raw = {k: total * v / s for k, v in mix.items()}
    out = {k: int(x) for k, x in raw.items()}
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), k))[: total - sum(out.values())]:
        out[k] += 1
    return out


# ── screens ──────────────────────────────────────────────────────────────────
# Each screen issues the API calls of one real page / action, in the page's order. `call(cls, method, path, ...)` records one
# request; it returns the httpx response when the status was the expected one, else None. Budget classes as in load_driver.

class VU:
    def __init__(self, klass: str, persona: str, token: str, n: int):
        self.klass, self.persona, self.n = klass, persona, n
        self.headers = {"Cookie": f"erp_access_token={token}"}   # the API authenticates by HttpOnly cookie
        self.stops: list = []        # /field/today stops
        self.at = -1                 # index of the stop the rep checked in at last
        self.visits: dict = {}       # customer_id -> visit id (POST /field/visits)
        self.stop = False


def _stop(vu):
    if not vu.stops:
        return None
    return vu.stops[max(vu.at, 0) % len(vu.stops)]


# field reps / moto riders: frontend/src/app/dashboard/field/page.tsx (lib/field.ts fx -> /api/v1/field/...)
async def f_open_app(vu, call):      # FieldApp mount: /field/me (page.tsx:25), then RouteTab load /field/today (page.tsx:84)
    await call("list", "GET", "/field/me")
    await f_route(vu, call)


async def f_route(vu, call):         # RouteTab load / reload: /field/today (page.tsx:84)
    r = await call("list", "GET", "/field/today")
    if r is not None:
        vu.stops = r.json().get("stops") or []


async def f_check_in(vu, call):      # VisitForm.save: POST /field/visits (page.tsx:141), then reload() -> /field/today
    if not vu.stops:
        return await f_route(vu, call)
    vu.at += 1
    s = _stop(vu)
    body = {"client_ref": f"pfk-{uuid.uuid4().hex}", "customer_id": s["customer_id"], "outcome": "NO_ORDER", "notes": None,
            "lat": -1.2864 + random.uniform(-0.05, 0.05), "lng": 36.8172 + random.uniform(-0.05, 0.05)}
    r = await call("write", "POST", "/field/visits", json=body, ok=(201,))
    if r is not None:
        vu.visits[s["customer_id"]] = r.json()["id"]
    await f_route(vu, call)


async def f_search(vu, call):        # OrderForm search box: /field/catalog?customer_id&search (page.tsx:167, debounced)
    s = _stop(vu)
    if s is None:
        return await f_route(vu, call)
    await call("search", "GET", "/field/catalog", params={"customer_id": s["customer_id"], "search": random.choice(SEARCHES)})


async def f_order(vu, call):   # OrderForm: catalog (page.tsx:167), place POST /field/orders (page.tsx:175), reload
    s = _stop(vu)
    if s is None:
        return await f_route(vu, call)
    r = await call("list", "GET", "/field/catalog", params={"customer_id": s["customer_id"], "search": ""})
    items = (r.json().get("items") or []) if r is not None else []
    if not items:
        return
    lines = [{"product_id": i["product_id"], "quantity": str(random.randint(1, 24))} for i in random.sample(items, k=min(len(items), random.randint(1, 4)))]
    body = {"client_ref": f"pfk-{uuid.uuid4().hex}", "customer_id": s["customer_id"],
            "requested_delivery_date": (date.today() + timedelta(days=1)).isoformat(), "payment_method": random.choice(["cash", "mpesa", "credit"]),
            "visit_id": vu.visits.get(s["customer_id"]), "lines": lines}
    await call("write", "POST", "/field/orders", json=body, ok=(201,))
    await f_route(vu, call)


async def f_collect(vu, call):       # CollectForm mount: /field/customers/{id}/invoices (page.tsx:236)
    s = _stop(vu)
    if s is None:
        return await f_route(vu, call)
    await call("list", "GET", f"/field/customers/{s['customer_id']}/invoices", key="GET /field/customers/{id}/invoices")


def _calls(*specs):
    """A read-only screen: a fixed list of (class, path, params)."""
    async def screen(vu, call):
        for cls, path, params in specs:
            await call(cls, "GET", path, params=params)
    return screen


async def p_create_plan(vu, call):   # production/page.tsx:51-60: list, createPlan POST /production/plans/, invalidate -> list again
    await call("list", "GET", "/production/plans/", params={"limit": 100})
    body = {"plan_no": f"PERF-PP-{uuid.uuid4().hex[:10].upper()}", "name": "POVU dish liquid line plan (perf)",
            "planned_date": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
    await call("write", "POST", "/production/plans/", json=body, ok=(201,))
    await call("list", "GET", "/production/plans/", params={"limit": 100})


async def hq_finance(vu, call):      # finance/page.tsx:18-42 (cash position + M-Pesa summary need finance.export: cfo and ceo hold it)
    today = date.today().isoformat()
    await call("report", "GET", "/finance/reports/cash-position")
    await call("report", "GET", "/finance/reports/receivables", params={"skip": 0, "limit": 5000})   # lib/finance.ts receivables(): first page
    await call("report", "GET", "/finance/reports/reconciliation-exceptions")
    await call("report", "GET", "/finance/reports/mpesa-summary", params={"from_date": today[:8] + "01", "to_date": today})


async def hq_reports(vu, call):      # reports/page.tsx:82-85, each gated by a permission (production.view: ceo only)
    await call("report", "GET", "/analytics/sales", params={"days": 7})
    await call("report", "GET", "/analytics/inventory", params={"days": 7})
    await call("report", "GET", "/analytics/payments/mpesa", params={"days": 7})
    if vu.persona == "ceo":
        await call("report", "GET", "/analytics/production", params={"days": 7})


FS, PS, QO, WO, CFO, CEO = "field_rep", "production_supervisor", "quality_officer", "warehouse_operator", "cfo", "ceo"
# (class, screen name, weight, personas, coroutine)
SCREENS = [
    ("field", "field_open_app", 4, {FS}, f_open_app),
    ("field", "field_route", 25, {FS}, f_route),
    ("field", "field_check_in", 15, {FS}, f_check_in),
    ("field", "field_catalog_search", 25, {FS}, f_search),
    ("field", "field_order", 12, {FS}, f_order),
    ("field", "field_collect_invoices", 8, {FS}, f_collect),
    # factory
    ("factory", "production_plans", 10, {PS}, _calls(("list", "/production/plans/", {"limit": 100}))),          # production/page.tsx:54
    ("factory", "production_plan_create", 2, {PS}, p_create_plan),                                              # production/page.tsx:56
    ("factory", "production_execution", 10, {PS}, _calls(("dashboard", "/production-execution/dashboard", None),
                                                          ("list", "/production-execution", None))),           # production-execution/page.tsx:30,35
    ("factory", "shop_floor", 10, {PS}, _calls(("dashboard", "/shop-floor/dashboard", None),
                                                ("dashboard", "/shop-floor/alerts", None))),                   # shop-floor/page.tsx:17,23
    ("factory", "quality_inspections", 10, {PS, QO}, _calls(("list", "/quality/inspections/", None))),           # quality/page.tsx:72
    ("factory", "quality_reports", 5, {QO}, _calls(("list", "/quality/inspections/", None),
                                                    ("report", "/quality/reports/rejections", None))),         # quality/reports/page.tsx:49,62
    ("factory", "inventory_overview", 10, {WO}, _calls(("list", "/products/", {"skip": 0, "limit": 200}),
                                                       ("list", "/warehouses/", {"skip": 0, "limit": 200}),
                                                       ("warehouse", "/inventory/stock/summary", None))),      # inventory/page.tsx:67-71
    ("factory", "stock_movements", 8, {WO}, _calls(("list", "/products/", {"skip": 0, "limit": 200}),
                                                   ("list", "/warehouses/", {"skip": 0, "limit": 200}),
                                                   ("warehouse", "/inventory/movements/detail", None))),       # movements/page.tsx:42-47
    # HQ (Turkey): dashboards, finance, reports, including the heavy ones (receivables, valuation)
    ("hq", "home_dashboard", 10, {CFO, CEO}, _calls(("dashboard", "/dashboard/summary", None),
                                                    ("dashboard", "/dashboard/my-work", None))),               # dashboard/page.tsx:27,33
    ("hq", "finance_overview", 8, {CFO, CEO}, hq_finance),
    ("hq", "receivables", 4, {CFO, CEO}, _calls(("report", "/finance/reports/receivables", {"skip": 0, "limit": 5000}))),  # finance/receivables/page.tsx:11
    ("hq", "reports", 6, {CFO, CEO}, hq_reports),
    ("hq", "sales_invoices", 6, {CFO, CEO}, _calls(("list", "/sales/invoices/", None),
                                                   ("report", "/sales/reports/outstanding", None),
                                                   ("report", "/sales/reports/summary", None))),               # sales/invoices/page.tsx:42-52
    ("hq", "inventory_valuation", 4, {CFO, CEO}, _calls(("warehouse", "/inventory/valuation", None),
                                                        ("warehouse", "/inventory/aging", None))),             # inventory/valuation/page.tsx:31,37
    ("hq", "kpi_daily", 5, {CFO, CEO}, _calls(("dashboard", "/analytics/kpi/daily", None))),                     # analytics/page.tsx:163
]
BELL = ("list", "GET", "/notifications/me/unread-count")   # NotificationBell.tsx:58, every POLL_MS (:76) on every staff page


def screens_for(klass: str, persona: str) -> list:
    return [s for s in SCREENS if s[0] == klass and persona in s[3]]


# ── recording ────────────────────────────────────────────────────────────────

class Recorder:
    def __init__(self):
        self.calls = []     # (t_end, klass, screen, cls, key, ms, status, ok)
        self.screens = []   # (t_end, klass, screen, ms, ok)
        self.writes = defaultdict(int)   # key -> successful writes (whole run, warm-up included)
        self.started_calls = 0

    def call_fn(self, client, vu, screen, timeout):
        """A `call` for one screen instance; call.oks collects the ok flags of its requests."""
        async def call(cls, method, path, params=None, json=None, ok=(200,), key=None):
            key = key or f"{method} {path}"
            t = time.perf_counter(); status = 0; good = False; r = None
            try:
                r = await client.request(method, P + path, params=params, json=json, headers=vu.headers, timeout=timeout)
                status = r.status_code; good = status in ok
            except Exception as e:   # timeouts, connection errors: counted as errors with the exception name
                status = type(e).__name__
            self.calls.append((time.time(), vu.klass, screen, cls, key, (time.perf_counter() - t) * 1000, status, good))
            call.oks.append(good)
            if good and method != "GET":
                self.writes[key] += 1
            return r if good else None
        call.oks = []
        return call


def summarize(rec: Recorder, t0: float, t1: float, duration: float) -> dict:
    calls = [c for c in rec.calls if t0 <= c[0] < t1]
    scr = [s for s in rec.screens if t0 <= s[0] < t1]
    per_class, per_ep, per_screen, per_klass = {}, {}, {}, {}
    by_cls = defaultdict(list)
    for c in calls:
        by_cls[c[3]].append(c)
    for cls, cs in by_cls.items():
        xs = [c[5] for c in cs if c[7]]; e = sum(1 for c in cs if not c[7]); n = len(cs)
        b = BUDGETS[cls]
        verdict = None
        if xs:
            verdict = {"p50": pct(xs, 50) <= b[0] * TIER_MULT, "p95": pct(xs, 95) <= b[1] * TIER_MULT,
                       "p99": pct(xs, 99) <= b[2] * TIER_MULT, "errors": e / n <= b[3]}
        else:
            verdict = {"errors": False}
        verdict["pass"] = all(verdict.values())
        per_class[cls] = {"n": n, "errors": e, "error_rate": round(e / n, 5), "p50": pct(xs, 50), "p95": pct(xs, 95), "p99": pct(xs, 99),
                          "budget_ms": [round(x * TIER_MULT) for x in b[:3]], "budget_error_rate": b[3], "verdict": verdict}
    groups = defaultdict(list)
    for c in calls:
        groups[c[4]].append(c)
    for key, cs in sorted(groups.items()):
        xs = [c[5] for c in cs if c[7]]; st = defaultdict(int)
        for c in cs:
            st[str(c[6])] += 1
        per_ep[key] = {"class": cs[0][3], "n": len(cs), "errors": sum(1 for c in cs if not c[7]), "p50": pct(xs, 50), "p95": pct(xs, 95),
                       "p99": pct(xs, 99), "statuses": dict(st)}
    sg = defaultdict(list)
    for s in scr:
        sg[(s[1], s[2])].append(s)
    cg = defaultdict(lambda: defaultdict(int))
    for c in calls:
        cg[(c[1], c[2])][str(c[6])] += 1
    for (klass, name), ss in sorted(sg.items()):
        xs = [s[3] for s in ss]
        per_screen[f"{klass}/{name}"] = {"klass": klass, "screen": name, "screens": len(ss), "screens_with_error": sum(1 for s in ss if not s[4]),
                            "p50": pct(xs, 50), "p95": pct(xs, 95), "p99": pct(xs, 99), "call_statuses": dict(cg[(klass, name)])}
    for klass in DEFAULT_MIX:
        cs = [c for c in calls if c[1] == klass]
        if cs:
            xs = [c[5] for c in cs if c[7]]
            per_klass[klass] = {"requests": len(cs), "errors": sum(1 for c in cs if not c[7]), "p50": pct(xs, 50), "p95": pct(xs, 95),
                                "p99": pct(xs, 99), "screens": sum(1 for s in scr if s[1] == klass)}
    err = defaultdict(int)
    for c in calls:
        if not c[7]:
            err[f"{c[4]}|{c[6]}"] += 1
    return {"requests": len(calls), "rps": round(len(calls) / duration, 2), "screens": len(scr),
            "screens_per_min": round(len(scr) * 60 / duration, 1), "errors": sum(1 for c in calls if not c[7]),
            "error_breakdown": dict(sorted(err.items(), key=lambda kv: -kv[1])), "classes": per_class, "by_user_class": per_klass,
            "screens_detail": per_screen, "endpoints": per_ep}


def capacity(steps: list) -> tuple:
    """(max users within budget, first failing step or None): steps are checked in order; the first failure ends the curve."""
    best = 0
    for s in steps:
        if not s["pass"]:
            return best, s
        best = s["users"]
    return best, None


# ── resources ────────────────────────────────────────────────────────────────

def sample_resources(port, containers, stop, out):
    """Host CPU/RAM, the local backend process tree listening on `port` (if any; a dockerised backend shows up through
    `containers` instead) and `docker stats` of the named containers, every 5 s."""
    proc = None
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == "LISTEN" and c.laddr.port == port and c.pid:
                proc = psutil.Process(c.pid)
                if proc.name().lower().startswith(("docker-proxy", "com.docker", "rootlessport")):
                    proc = None   # a published container port: the backend is measured through `containers`
                break
    except (psutil.Error, OSError):
        pass
    seen = {}

    def cpu_rss():
        cpu = rss = 0.0
        try:
            tree = [proc] + proc.children(recursive=True)
        except psutil.Error:
            tree = []
        for q in tree:
            q = seen.setdefault(q.pid, q)
            try:
                cpu += q.cpu_percent(None); rss += q.memory_info().rss
            except psutil.Error:
                pass
        return cpu, rss
    if proc:
        cpu_rss()
    psutil.cpu_percent(None)
    while not stop.wait(5):
        s = {"t": round(time.time(), 1), "host_cpu_pct": psutil.cpu_percent(None), "host_ram_pct": psutil.virtual_memory().percent}
        if proc and proc.is_running():
            cpu, rss = cpu_rss(); s["backend_cpu_pct"] = round(cpu, 1); s["backend_rss_mb"] = round(rss / 1e6, 1)
        if containers:
            try:
                lines = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", *containers],
                                       capture_output=True, text=True, timeout=15).stdout.strip().splitlines()
                for ln in lines:
                    name, cpu, mem = ln.split("|")
                    s[f"docker:{name}"] = {"cpu_pct": float(cpu.rstrip("%") or 0), "mem": mem.strip()}
            except Exception:
                pass
        out.append(s)


def resource_summary(samples: list, t0: float, t1: float) -> dict:
    ss = [s for s in samples if t0 <= s["t"] < t1]
    def mx(k): return max([s[k] for s in ss if k in s] or [0])
    def avg(k):
        v = [s[k] for s in ss if k in s]
        return round(sum(v) / len(v), 1) if v else 0
    out = {"samples": len(ss), "host_cpu_pct_avg": avg("host_cpu_pct"), "host_cpu_pct_max": mx("host_cpu_pct"),
           "host_ram_pct_max": mx("host_ram_pct"), "backend_cpu_pct_max": mx("backend_cpu_pct"), "backend_rss_mb_max": mx("backend_rss_mb")}
    for k in sorted({k for s in ss for k in s if k.startswith("docker:")}):
        v = [s[k]["cpu_pct"] for s in ss if k in s]
        out[k] = {"cpu_pct_avg": round(sum(v) / len(v), 1), "cpu_pct_max": max(v), "mem_last": [s[k]["mem"] for s in ss if k in s][-1]}
    return out


# ── driver ───────────────────────────────────────────────────────────────────

async def run_screen(vu, client, rec, s, timeout):
    call = rec.call_fn(client, vu, s[1], timeout)
    t = time.perf_counter()
    try:
        await s[4](vu, call)
    except Exception as e:   # a malformed answer (e.g. a missing key) must not kill the user: counted as a failed request
        rec.calls.append((time.time(), vu.klass, s[1], "list", f"{s[1]} driver error", 0.0, type(e).__name__, False)); call.oks.append(False)
    rec.screens.append((time.time(), vu.klass, s[1], (time.perf_counter() - t) * 1000, all(call.oks)))


async def run_bell(vu, client, rec, poll_s, timeout):
    """The notification bell of a signed-in user: first poll at a random point of the period, then every poll_s."""
    await asyncio.sleep(random.uniform(0, poll_s))
    while not vu.stop:
        await run_screen(vu, client, rec, ("", "bell_poll", 0, None, lambda v, call: call(*BELL)), timeout)
        await asyncio.sleep(poll_s)


async def run_vu(vu, client, rec, think, poll_s, timeout, walk_all):
    lo, hi = think[vu.klass]
    await asyncio.sleep(random.uniform(0, hi))   # stagger arrivals over one think period
    mine = screens_for(vu.klass, vu.persona)
    if not mine or vu.stop:
        return
    bell = asyncio.create_task(run_bell(vu, client, rec, poll_s, timeout)) if poll_s else None
    weights = [s[2] for s in mine]
    queue = list(mine) if walk_all else []
    if vu.klass == "field":
        queue.insert(0, next(s for s in mine if s[1] == "field_open_app"))   # a rep opens the app first
    try:
        while not vu.stop:
            await run_screen(vu, client, rec, queue.pop(0) if queue else random.choices(mine, weights)[0], timeout)
            await asyncio.sleep(random.uniform(lo, hi))
    finally:
        if bell:
            bell.cancel()


async def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--base", default="http://127.0.0.1:8252"); ap.add_argument("--tokens", required=True)
    ap.add_argument("--steps", default="60,120,240,360,480,600"); ap.add_argument("--mix", default="field=300,factory=50,hq=10")
    ap.add_argument("--step-duration", type=int, default=180); ap.add_argument("--warmup", type=int, default=60)
    ap.add_argument("--think", default="", help="e.g. field=20-60,factory=10-40,hq=15-60 (seconds)")
    ap.add_argument("--poll-s", type=float, default=60, help="notification bell poll period per user (0 = off)")
    ap.add_argument("--timeout", type=float, default=30); ap.add_argument("--containers", default="m49-gate-pg",
                    help="comma list of docker containers to sample (postgres, dockerised backend/worker); '' = none")
    ap.add_argument("--walk-all-first", action="store_true", help="each user first opens every screen of its persona once (smoke)")
    ap.add_argument("--stop-after-fail", action="store_true", help="end the ramp at the first step outside budget")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    mix, think = parse_mix(a.mix), parse_think(a.think)
    steps = [int(x) for x in a.steps.split(",") if x.strip()]
    toks = json.load(open(a.tokens))["users"]
    pool = defaultdict(list)
    for t in toks:
        pool[t["klass"]].append((t["persona"], t["token"]))
    for k in mix:
        if mix[k] and not pool[k]:
            raise SystemExit(f"no tokens for class {k}: run perf/seed_field_reps.py --tokens-out")
    containers = [c for c in a.containers.split(",") if c.strip()]
    port = int(a.base.rsplit(":", 1)[1].split("/")[0]) if a.base.count(":") >= 2 else 80
    res = {"kind": "profile", "base": a.base, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "code_sha": _git("rev-parse", "HEAD"),
           "tree_dirty": _tree_dirty(),
           "host": {"logical_cpus": psutil.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 1e9, 1),
                    "ram_used_pct_at_start": psutil.virtual_memory().percent, "platform": platform.platform()},
           "config": {"steps": steps, "mix": mix, "think_s": {k: list(v) for k, v in think.items()}, "step_duration_s": a.step_duration,
                      "warmup_s": a.warmup, "poll_s": a.poll_s, "tier_mult": TIER_MULT, "budgets": BUDGETS,
                      "tokens": {k: len(v) for k, v in pool.items()}, "walk_all_first": a.walk_all_first}, "steps": []}
    rec = Recorder(); samples = []; stop = threading.Event()
    th = threading.Thread(target=sample_resources, args=(port, containers, stop, samples), daemon=True); th.start()
    limits = httpx.Limits(max_connections=max(steps) + 20, max_keepalive_connections=max(steps) + 20)
    vus = defaultdict(list); tasks = []
    async with httpx.AsyncClient(base_url=a.base, limits=limits) as client:
        for total in steps:
            want = split_users(total, mix)
            reused = {}
            for k, n in want.items():
                while len(vus[k]) > n:   # a smaller step: sign the newest users out
                    vus[k].pop().stop = True
                while len(vus[k]) < n:
                    i = len(vus[k]); persona, token = pool[k][i % len(pool[k])]
                    vu = VU(k, persona, token, i); vus[k].append(vu)
                    tasks.append(asyncio.create_task(run_vu(vu, client, rec, think, a.poll_s, a.timeout, a.walk_all_first)))
                if n > len(pool[k]):
                    reused[k] = n - len(pool[k])
            print(f"step {total} users {dict(want)}: warm-up {a.warmup}s, measure {a.step_duration}s", flush=True)
            await asyncio.sleep(a.warmup)
            t0 = time.time(); await asyncio.sleep(a.step_duration); t1 = time.time()
            st = summarize(rec, t0, t1, t1 - t0)
            st.update({"users": total, "by_class_users": want, "tokens_reused": reused, "resources": resource_summary(samples, t0, t1)})
            st["pass"] = bool(st["classes"]) and all(c["verdict"]["pass"] for c in st["classes"].values())
            st["failing_classes"] = [c for c, v in st["classes"].items() if not v["verdict"]["pass"]]
            res["steps"].append(st)
            res["max_users_within_budget"], first = capacity(res["steps"])
            res["first_failure"] = {"users": first["users"], "classes": first["failing_classes"]} if first else None
            res["writes_ok"] = dict(rec.writes); res["field_orders_ok"] = rec.writes.get("POST /field/orders", 0)
            json.dump(res, open(a.out, "w"), indent=1)
            print(f"  rps={st['rps']} screens/min={st['screens_per_min']} errors={st['errors']} pass={st['pass']} "
                  + " ".join(f"{k}:p95={v['p95']}" for k, v in st["classes"].items()), flush=True)
            if a.stop_after_fail and not st["pass"]:
                break
        for v in (x for vs in vus.values() for x in vs):
            v.stop = True
        for t in tasks:   # users that are thinking would sleep up to a minute: stop them now, a screen in flight is cut off too
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    stop.set(); th.join(timeout=10)
    res["writes_ok"] = dict(rec.writes); res["field_orders_ok"] = rec.writes.get("POST /field/orders", 0)
    json.dump(res, open(a.out, "w"), indent=1)
    print(f"max_users_within_budget={res['max_users_within_budget']} first_failure={res['first_failure']} writes={res['writes_ok']}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
