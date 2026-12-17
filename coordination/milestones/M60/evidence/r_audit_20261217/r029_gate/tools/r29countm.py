"""Like r29count, but merges into an existing $R29_COUNT_OUT so many pytest sessions add up."""
import collections
import json
import os

import r29count as base


def pytest_warning_recorded(warning_message, when, nodeid, location):
    base.pytest_warning_recorded(warning_message, when, nodeid, location)


def pytest_runtest_logreport(report):
    base.pytest_runtest_logreport(report)


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("R29_COUNT_OUT")
    if not out:
        return
    w = collections.Counter(base._W)
    s = collections.Counter(base._S)
    sf = collections.defaultdict(set, {k: set(v) for k, v in base._SF.items()})
    files = 1
    if os.path.exists(out):
        old = json.load(open(out, encoding="utf-8"))
        files += old.get("sessions", 0)
        for r in old["warnings"]:
            w[(r["category"], r["origin"], r["message"])] += r["count"]
        for r in old["skips"]:
            s[r["reason"]] += r["count"]
            sf[r["reason"]].update(r["files"])
    ws = sorted(([*k, n] for k, n in w.items()), key=lambda r: -r[3])
    ss = sorted(([k, n, sorted(sf[k])] for k, n in s.items()), key=lambda r: -r[1])
    json.dump({"sessions": files, "warnings_total": sum(w.values()), "skips_total": sum(s.values()),
               "warnings": [{"category": c, "origin": o, "message": m, "count": n} for c, o, m, n in ws],
               "skips": [{"reason": r, "count": n, "files": f} for r, n, f in ss]},
              open(out, "w", encoding="utf-8"), indent=1)
