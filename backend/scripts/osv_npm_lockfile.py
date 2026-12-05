"""OSV querybatch over every installed package in frontend/package-lock.json (lockfile v2/v3). Sends only name+version."""
import json
import sys
import urllib.request
from datetime import date

lock = json.load(open(sys.argv[1], encoding="utf-8"))
pkgs = {}
for path, meta in lock.get("packages", {}).items():
    if not path or "version" not in meta or meta.get("link"):
        continue
    name = meta.get("name") or path.split("node_modules/")[-1]
    pkgs[(name, meta["version"])] = bool(meta.get("dev"))
items = sorted(pkgs)
vuln = {}
for i in range(0, len(items), 500):
    chunk = items[i:i + 500]
    body = json.dumps({"queries": [{"package": {"name": n, "ecosystem": "npm"}, "version": v} for n, v in chunk]}).encode()
    req = urllib.request.Request("https://api.osv.dev/v1/querybatch", data=body, headers={"Content-Type": "application/json"})
    res = json.load(urllib.request.urlopen(req, timeout=60))
    for (n, v), r in zip(chunk, res["results"]):
        if r.get("vulns"):
            vuln[f"{n}@{v}"] = {"dev": pkgs[(n, v)], "ids": [x["id"] for x in r["vulns"]]}
sev = {}
for key, info in vuln.items():
    for vid in info["ids"]:
        d = json.load(urllib.request.urlopen(f"https://api.osv.dev/v1/vulns/{vid}", timeout=60))
        s = (d.get("database_specific") or {}).get("severity") or "UNKNOWN"
        sev.setdefault(key, []).append({"id": vid, "severity": s, "summary": (d.get("summary") or "")[:160]})
out = {"source": "api.osv.dev querybatch on frontend/package-lock.json (every installed package, prod and dev)",
       "scanned_on": date.today().isoformat(), "packages": len(items), "vulnerable": sorted(vuln),
       "high_or_critical": sorted(k for k, v in sev.items() if any(x["severity"] in ("HIGH", "CRITICAL") for x in v)),
       "details": {k: {"dev_only": vuln[k]["dev"], "advisories": v} for k, v in sev.items()}}
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), indent=1)
print(len(items), "packages;", len(vuln), "vulnerable;", len(out["high_or_critical"]), "high/critical")
