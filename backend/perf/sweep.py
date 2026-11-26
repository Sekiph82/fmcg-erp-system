"""One-shot sequential sweep of the load mix: status, size and cold/warm latency per endpoint (python perf/sweep.py)."""
import os, sys, time, httpx
sys.argv = sys.argv[:1]
from importlib import util
src = open(os.path.join(os.path.dirname(__file__), "load_driver.py")).read().split("def pct")[0]
ns = {}; exec(src, ns)
h = {"Cookie": "erp_access_token=" + os.environ["M52_TOKEN"]}
cl = httpx.Client(headers=h, timeout=float(os.environ.get("M52_SWEEP_TIMEOUT", "120")))
base = os.environ.get("M52_BASE", "http://127.0.0.1:8252") + ns["P"]
for cls, _, m, path, params in ns["MIX"] + ns["HEAVY"]:
    if m != "GET": continue
    t = []
    for _ in range(2):
        t0 = time.time(); r = cl.get(base + path, params=params); t.append(round((time.time() - t0) * 1000))
    print(f"{r.status_code} cold={t[0]}ms warm={t[1]}ms {len(r.content)}B {cls:9} {path} {params}", flush=True)
