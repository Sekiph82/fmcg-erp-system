"""pytest plugin: count warnings by (category, origin) and skips by reason; writes JSON to $R29_COUNT_OUT."""
import collections
import json
import os
import re

_W = collections.Counter()
_S = collections.Counter()
_SF = collections.defaultdict(set)


def _origin(filename: str) -> str:
    f = filename.replace("\\", "/")
    if "site-packages/" in f:
        return "lib:" + f.split("site-packages/", 1)[1].split("/", 1)[0]
    m = re.search(r"/backend/(app|tests)/(.*)$", f)
    if m:
        return f"{m.group(1)}:" + m.group(2).split("/", 1)[0] if m.group(1) == "app" else "tests"
    return "other"


def pytest_warning_recorded(warning_message, when, nodeid, location):
    cat = warning_message.category.__name__
    msg = str(warning_message.message).split("\n", 1)[0][:90]
    if "Deprecat" not in cat and "InsecureKey" not in cat:   # rare kinds: keep the test that raised it, so it can be traced
        msg += f" @ {nodeid.split('::', 1)[0] or '(collection)'}"
    _W[(cat, _origin(warning_message.filename), msg)] += 1


def pytest_runtest_logreport(report):
    if report.skipped:
        if isinstance(report.longrepr, tuple):
            reason = re.sub(r"[0-9a-f]{8,}", "<id>", str(report.longrepr[2]))[:160]
        else:
            reason = f"<no reason tuple, when={report.when}, xfail={hasattr(report, 'wasxfail')}> {report.nodeid}"[:160]
        _S[reason] += 1
        _SF[reason].add(report.nodeid.split("::", 1)[0])


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("R29_COUNT_OUT")
    if not out:
        return
    w = sorted(([*k, n] for k, n in _W.items()), key=lambda r: -r[3])
    s = sorted(([k, n, sorted(_SF[k])] for k, n in _S.items()), key=lambda r: -r[1])
    json.dump({"warnings_total": sum(_W.values()), "skips_total": sum(_S.values()),
               "warnings": [{"category": c, "origin": o, "message": m, "count": n} for c, o, m, n in w],
               "skips": [{"reason": r, "count": n, "files": f} for r, n, f in s]}, open(out, "w", encoding="utf-8"), indent=1)


def pytest_collectreport(report):
    """Module-level skips (pytest.skip(..., allow_module_level=True)) are reported at collection, not per test."""
    if report.skipped and isinstance(report.longrepr, tuple):
        reason = "[module] " + re.sub(r"[0-9a-f]{8,}", "<id>", str(report.longrepr[2]))[:150]
        _S[reason] += 1
        _SF[reason].add(report.nodeid)
