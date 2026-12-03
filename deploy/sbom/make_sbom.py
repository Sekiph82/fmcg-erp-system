"""M57.S03.T010: a CycloneDX 1.5 JSON SBOM of one release from what is actually installed (no network, no extra tool).

    python make_sbom.py --pip pip-list.json --npm frontend/package-lock.json --version <release> > sbom.cdx.json

`pip-list.json` is `python -m pip list --format=json` run INSIDE the backend image of the release (the offline bundle script does
that); `package-lock.json` is the frontend lock file the image was built from. Every component carries a package URL.
"""
from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime, timezone


def components(pip_list: list[dict], lock: dict) -> list[dict]:
    out = [{"type": "library", "name": p["name"], "version": p["version"], "purl": f"pkg:pypi/{p['name'].lower()}@{p['version']}",
            "properties": [{"name": "povu:layer", "value": "backend"}]} for p in pip_list]
    for path, meta in sorted((lock.get("packages") or {}).items()):
        if not path or "node_modules/" not in path or not meta.get("version"):
            continue
        name = path.rsplit("node_modules/", 1)[1]
        purl_name = name.replace("@", "%40", 1) if name.startswith("@") else name
        out.append({"type": "library", "name": name, "version": meta["version"], "purl": f"pkg:npm/{purl_name}@{meta['version']}",
                    "scope": "excluded" if meta.get("dev") else "required",
                    "properties": [{"name": "povu:layer", "value": "frontend"}]})
    return out


def sbom(pip_list: list[dict], lock: dict, version: str) -> dict:
    return {"bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
            "metadata": {"timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "component": {"type": "application", "name": "povu-fmcg-erp", "version": version}},
            "components": components(pip_list, lock)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pip", required=True)
    ap.add_argument("--npm", required=True)
    ap.add_argument("--version", required=True)
    a = ap.parse_args()
    doc = sbom(json.load(open(a.pip, encoding="utf-8")), json.load(open(a.npm, encoding="utf-8")), a.version)
    print(json.dumps(doc, indent=1))
