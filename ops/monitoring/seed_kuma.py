"""M56.S05.T001 seed the Uptime Kuma sidecar from ops/monitoring/monitors.json.

    python ops/monitoring/seed_kuma.py --dry-run            # check the list and the environment, print the plan (secrets masked)
    KUMA_URL=http://127.0.0.1:3001 KUMA_USER=.. KUMA_PASSWORD=.. python ops/monitoring/seed_kuma.py

${NAME} placeholders are filled from the environment at seed time (nothing secret is kept in the JSON). Monitors and notifications
marked "optional" are skipped when one of their placeholders is unset. Existing monitors with the same name are left alone, so
re-running is safe. Talking to Kuma needs the `uptime-kuma-api` package (MIT, Kuma's socket API client) in the operator's own venv;
it is not an ERP dependency. --dry-run needs nothing but Python.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VAR = re.compile(r"\$\{([A-Z0-9_]+)\}")
SECRET_KEYS = ("token", "password", "authorization")


def load(path: Path = HERE / "monitors.json") -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def placeholders(obj) -> set[str]:
    return set(VAR.findall(json.dumps(obj)))


def fill(obj, env: dict):
    """Replace ${NAME} from env; returns None when a placeholder is unset."""
    missing = [v for v in placeholders(obj) if not env.get(v)]
    if missing:
        return None
    return json.loads(VAR.sub(lambda m: json.dumps(env[m.group(1)])[1:-1], json.dumps(obj)))


def plan(cfg: dict, env: dict) -> tuple[list, list, list]:
    """(notifications, monitors, problems). A required item with an unset placeholder is a problem."""
    out_n, out_m, problems = [], [], []
    for kind, items, out in (("notification", cfg["notifications"], out_n), ("monitor", cfg["monitors"], out_m)):
        for it in items:
            done = fill(it, env)
            if done is None:
                if not it.get("optional"):
                    problems.append(f"{kind} '{it['name']}': set {', '.join(sorted(v for v in placeholders(it) if not env.get(v)))}")
                continue
            out.append({k: v for k, v in done.items() if k not in ("optional", "when", "covers")})
    return out_n, out_m, problems


def masked(item: dict) -> dict:
    def m(k, v):
        if isinstance(v, dict):
            return {kk: m(kk, vv) for kk, vv in v.items()}
        return "***" if any(s in k.lower() for s in SECRET_KEYS) and v else v
    return {k: m(k, v) for k, v in item.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    notes, monitors, problems = plan(load(), dict(os.environ))
    for p in problems:
        print("MISSING", p, file=sys.stderr)
    if args.dry_run:
        print(json.dumps({"notifications": [masked(n) for n in notes], "monitors": [masked(m) for m in monitors]}, indent=1))
        return 1 if problems else 0
    if problems:
        return 1
    from uptime_kuma_api import UptimeKumaApi   # operator venv only
    with UptimeKumaApi(os.environ["KUMA_URL"]) as api:
        api.login(os.environ["KUMA_USER"], os.environ["KUMA_PASSWORD"])
        have_n = {n["name"]: n["id"] for n in api.get_notifications()}
        ids = []
        for n in notes:
            ids.append(have_n.get(n["name"]) or api.add_notification(isDefault=True, applyExisting=True, **n)["id"])
        have_m = {m["name"] for m in api.get_monitors()}
        for m in monitors:
            if m["name"] not in have_m:
                m = {**m, "headers": json.dumps(m["headers"])} if "headers" in m else m
                api.add_monitor(notificationIDList=ids, **m)
                print("added", m["name"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
