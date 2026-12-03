#!/usr/bin/env bash
# Downloads the pinned upstream source archives into connect/.upstream/ (gitignored) and checks them against UPSTREAM.lock.json.
# These archives are the corresponding source for the AGPL/GPL components we run (README "Source offer").
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .upstream
python - <<'EOF'
import hashlib, json, pathlib, sys, urllib.request
lock = json.load(open("UPSTREAM.lock.json"))["components"]
bad = 0
for name, c in lock.items():
    if "source_sha256" not in c:
        continue
    repo = c["repo"].removeprefix("https://github.com/")
    out = pathlib.Path(".upstream") / f"{repo.split('/')[1]}-{c['tag']}.tar.gz"
    if not out.exists():
        urllib.request.urlretrieve(f"https://github.com/{repo}/archive/refs/tags/{c['tag']}.tar.gz", out)
    got = hashlib.sha256(out.read_bytes()).hexdigest()
    ok = got == c["source_sha256"]
    bad += not ok
    print(("ok  " if ok else "BAD ") + f"{name} {c['tag']} {got}")
sys.exit(1 if bad else 0)
EOF
