#!/usr/bin/env python
"""M52.S02.T002 - generate the role x screen x action x viewport x locale matrix.

Static analysis only (no DB, no server). Inputs:
  * backend/app/db/seed.py            ROLE_DEFINITIONS + permission universe (imported)
  * frontend/src/components/nav-config.tsx   sidebar entries + permissions
  * frontend/src/app/dashboard/**/page.tsx   workspace tabs, RequirePermission / PermissionGuard
  * frontend/src/context/AuthContext.tsx    hasPermission semantics (re-implemented below)
  * frontend/src/lib/routeRedirectMap.ts + middleware.ts   old route -> workspace tab redirects
  * TASKS.md                          M43-M52 feature rows -> screens
  * coordination/milestones/M40/role_menus/summary.json   historical sidebar (cross-check)

Outputs (in coordination/milestones/M52/personas/):
  matrix.json, MATRIX.md, role_inventory.json (staff part is generated here, the external part is
  merged from external_personas.json when it exists).

Run:  python backend/scripts/persona_matrix.py            (from the repo root)
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
FE = ROOT / "frontend" / "src"
OUT = ROOT / "coordination" / "milestones" / "M52" / "personas"
sys.path.insert(0, str(ROOT / "backend"))

VIEWPORTS = {"desktop": "desktop (>=1280 px)", "mobile": "phone 390x844 (emulated, touch; no physical device)"}
LOCALES = ["en", "sw", "tr"]
STATUSES = ["PENDING", "PASS", "FAIL", "BLOCKED", "NOT_APPLICABLE"]
CELL_KEYS = [f"{v}.{l}" for v in VIEWPORTS for l in LOCALES]

# what each cell must check (kept in the header, not repeated per cell)
CHECKLISTS = {
    "route": ["navigation reaches the route (menu click, then direct URL)", "no clipped controls / sideways button rows",
              "keyboard and touch targets", "loading, empty and error states", "all system text in the cell's locale",
              "backend result matches the UI (no API-only evidence)"],
    "denied": ["direct URL shows the access-denied state or redirects", "no data flashes before the denial",
               "denial text is localized", "backend refuses the same call (403)", "menu item is absent"],
    "action": ["control visible/enabled only with the permission", "action completes and the backend state changes",
               "refusal path (missing right, validation) shows a localized message", "audit/notification side effect where applicable"],
    "action_denied": ["control is hidden or disabled with a reason", "the API call made by hand is refused (403)"],
    "global": ["works with the persona's own login (not owner's session)", "text in the cell's locale", "no clipped controls"],
}

# ------------------------------------------------------------------ permission engine (AuthContext.tsx)
UNSCOPED = {"hr", "employees", "payroll", "payroll_ke", "maintenance", "utilities"}
SCOPE_SUFFIX = ["own_scope", "own_region", "own_company", "own_branch", "own_warehouse", "own_factory",
                "own_line", "own_department", "own_category"]


def has_perm(perms: set, flags: dict, code: str) -> bool:
    if "|" in code:
        return any(has_perm(perms, flags, c) for c in code.split("|"))
    if "&" in code:
        return all(has_perm(perms, flags, c) for c in code.split("&"))
    if code.startswith("self."):
        return bool(flags.get(code[5:]))
    if code in perms or f"{code}_all" in perms:
        return True
    parts = code.split(".")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return False
    mod, action = parts[0], parts[1]
    if mod in UNSCOPED:
        return False
    return any(f"{mod}.{action}_{s}" in perms for s in SCOPE_SUFFIX)


def has_exact(perms: set, code: str) -> bool:
    if "|" in code:   # hasExactPermission("a") || hasExactPermission("b"): one exact guard, either code
        return any(has_exact(perms, c) for c in code.split("|"))
    if "&" in code:
        return all(has_exact(perms, c) for c in code.split("&"))
    return code in perms or f"{code}_all" in perms


# ------------------------------------------------------------------ backend roles
def load_roles():
    from app.db import seed  # noqa
    from app.db.seed import ROLE_DEFINITIONS, PERMISSIONS
    codes = {f"{m}.{a}" for (m, a, *_r) in PERMISSIONS}
    try:
        from app.core.module_registry import MODULE_DEFINITIONS
    except Exception:
        MODULE_DEFINITIONS = getattr(seed, "MODULE_DEFINITIONS", [])
    for mod in MODULE_DEFINITIONS:
        for a in mod.permission_actions:
            codes.add(f"{mod.key}.{a}")
    roles = {}
    for name, d in ROLE_DEFINITIONS.items():
        perms = set(codes) if d["permissions"] == "*" else {p for p in d["permissions"] if p in codes}
        missing = [] if d["permissions"] == "*" else [p for p in d["permissions"] if p not in codes]
        roles[name] = {"description": d["description"], "perms": perms, "undefined_perms": missing}
    scopes = {k: v for k, v in getattr(seed, "DEFAULT_ROLE_ACCESS_SCOPES", {}).items()}
    return roles, codes, scopes


def work_link_flags(role_perms: set) -> dict:
    """Mirror of auth._work_links for a login that is NOT linked to a rep/driver/employee/technician record."""
    from app.services import approval_inbox_service as inbox
    perm_objs = [SimpleNamespace(code=c, is_active=True) for c in role_perms]
    role = SimpleNamespace(is_active=True, permissions=perm_objs)
    user = SimpleNamespace(is_superuser=False, roles=[role], access_scopes=[], id=None)
    try:
        approvals = bool(inbox.can_decide_any(user))
    except Exception as exc:  # pragma: no cover
        approvals = False
        print("can_decide_any failed:", exc, file=sys.stderr)
    return {"field_app": has_perm(role_perms, {}, "field.audit") or has_perm(role_perms, {}, "field.supervise"),
            "my_hr": False, "van_driver": False,
            "my_jobs": has_perm(role_perms, {}, "maintenance.edit"),
            "my_approvals": approvals, "superuser": False}


# ------------------------------------------------------------------ frontend parsing helpers
def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def route_of(page: Path) -> str:
    rel = page.relative_to(FE / "app").parent.as_posix()
    return "/" + rel if rel != "." else "/"


TX = r'(?:tx\(\s*"((?:[^"\\]|\\.)*)"[^)]*\)|"((?:[^"\\]|\\.)*)")'


def lab(m, i=1):
    return (m.group(i) or m.group(i + 1) or "").strip()


def parse_nav():
    text = read(FE / "components" / "nav-config.tsx")
    body = text[text.index("export const NAV_CONFIG"):]
    body = body[:body.index("// ── Active path helpers")] if "// ── Active path helpers" in body else body
    entries, cluster = [], None
    pos = 0
    tok = re.compile(r'cluster\(\s*"[^"]+"\s*,\s*' + TX + r'\s*\)|\bws\(\s*"([^"]+)"\s*,\s*' + TX + r'\s*,\s*"([^"]+)"|type:\s*"link"')
    marks = [(m.start(), m) for m in tok.finditer(body)]
    for idx, (s, m) in enumerate(marks):
        e = marks[idx + 1][0] if idx + 1 < len(marks) else len(body)
        blk = body[s:e]
        if m.group(0).startswith("cluster("):
            cluster = lab(m, 1)
        elif m.group(0).startswith("ws("):
            wid, label, href = m.group(3), lab(m, 4), m.group(6)
            pm = re.search(r'permission:\s*"([^"]+)"', blk.split("searchHints")[0])
            hints = []
            for h in re.finditer(r'\{\s*label:\s*' + TX + r'((?:\s*,\s*(?:tab|href|permission):\s*"[^"]*")*)\s*\}', blk):
                extra = dict(re.findall(r'(tab|href|permission):\s*"([^"]*)"', h.group(3)))
                hints.append({"label": lab(h, 1), **extra})
            entries.append({"type": "workspace", "id": wid, "label": label, "href": href, "cluster": cluster,
                            "permission": pm.group(1) if pm else None, "hints": hints})
        else:
            blk = blk[:700]
            idm = re.search(r'id:\s*"([^"]+)"', blk)
            lm = re.search(r'label:\s*' + TX, blk)
            hm = re.search(r'href:\s*"([^"]+)"', blk)
            pm = re.search(r'permission:\s*"([^"]+)"', blk)
            entries.append({"type": "link", "id": idm.group(1), "label": lab(lm, 1), "href": hm.group(1), "cluster": "Main",
                            "permission": pm.group(1) if pm else None, "hints": []})
    return entries


def parse_redirects():
    out = {}
    t1 = read(FE / "lib" / "routeRedirectMap.ts")
    for m in re.finditer(r'"(/dashboard/[^"]+)":\s*\{\s*pathname:\s*"([^"]+)"(?:\s*,\s*tab:\s*"([^"]+)")?', t1):
        out[m.group(1)] = (m.group(2), m.group(3))
    t2 = read(FE / "middleware.ts")
    for m in re.finditer(r'"(/dashboard/[^"]+)":\s*\{\s*p:\s*"([^"]+)"(?:\s*,\s*t:\s*"([^"]+)")?', t2):
        out.setdefault(m.group(1), (m.group(2), m.group(3)))
    return out


def parse_bypass():
    t = read(FE / "middleware.ts")
    m = re.search(r'BYPASS_PREFIX_REDIRECT\s*=\s*new Set\(\[(.*?)\]\)', t, re.S)
    return set(re.findall(r'"(/dashboard/[^"]*)"', m.group(1))) if m else set()


BYPASS: set = set()


def redirected(route: str, redirects: dict):
    """middleware.ts matchRedirect semantics: bypass set, exact, bypassed parent ([id] child), longest prefix."""
    if route in BYPASS:
        return None
    if route in redirects:
        return redirects[route]
    if route.rsplit("/", 1)[0] in BYPASS:
        return None
    parts = route.split("/")
    for i in range(len(parts) - 1, 1, -1):
        pref = "/".join(parts[:i])
        if pref in redirects:
            return redirects[pref]
    return None


def resolve_import(frm: Path, spec: str):
    if spec.startswith("@/"):
        base = FE / spec[2:]
    elif spec.startswith("."):
        base = (frm.parent / spec).resolve()
    else:
        return None
    for cand in (base.with_suffix(".tsx"), base.with_suffix(".ts"), base / "index.tsx", base / "page.tsx", base):
        if cand.is_file():
            return cand
    return None


IMPORT_RE = re.compile(r'(?:import\s+(?:[\w*{}\s,]+?)\s+from\s+|import\(\s*)"([^"]+)"')
SKIP_FOLLOW = ("components/ui/", "components/workspace/", "components/PermissionGuard", "components/Sidebar",
               "components/nav-config", "components/DashboardShell", "components/CommandPalette", "lib/", "context/",
               "hooks/")


# (screen, component file) pairs where the screen imports the file but never renders the guarded part (import scanning follows whole files):
# crm/workspace imports only ContractImport and QuoteDraftFromDeal from CPQPanel, whose ProviderSignature panel it never shows; the documents
# e-sign tab shows provider envelopes, not the quote panel. Reviewed 2026-12-01 (G31, gate/rerun_blocked/README.md).
NOT_RENDERED = {
    ("nav:crm#workspace", "components/esign/ProviderSignature.tsx"),
}


# Same, one permission only: sales#quotes renders ProviderSignaturePanel (esign.view / esign.request) inside a quote, but ProviderConfig
# (esign.admin) only exists on the e-signature page's provider tab (documents#esign), so the quotes screen has no esign.admin control.
NOT_RENDERED_PERM = {
    ("nav:sales#quotes", "components/esign/ProviderSignature.tsx", "esign.admin"),
}

# A control inside nested guards shows only for a persona holding EVERY one of them (testid -> permissions). A persona holding just one
# of them has the control hidden by design, so it is not an ALLOW sighting for either permission alone.
AND_GATED = {
    ("app/dashboard/maintenance/predictive/page.tsx", "m52-maintenance-create"): {"maintenance.review_prediction", "maintenance.create"},
}


# Controls that also need a scope row (inventory page: hasPermission && canPerformInScope("warehouse", id, "delete")). The seed gives only
# these roles a warehouse scope with can_delete (seed_personas.py WAREHOUSE_DELETE_ROLES); every other holder of the right has the control hidden.
SCOPE_GATED = {("nav:inventory", "inventory.delete")}
SCOPE_DELETE_GRANTED = {"owner"}


def guards_in(text: str):
    """(kind, permission-or-expr, line, label hint)"""
    res = []
    for m in re.finditer(r'<(RequirePermission|PermissionGuard)\b[^>]*?permission=(?:"([^"]+)"|\{([^}]*)\})', text):
        res.append((m.group(1), m.group(2) or m.group(3).strip(), text.count("\n", 0, m.start()) + 1, m.end()))
    ors = list(re.finditer(r'hasExactPermission\(\s*"([^"]+)"\s*\)(?:\s*\|\|\s*hasExactPermission\(\s*"([^"]+)"\s*\))+', text))
    for m in ors:   # an OR of exact rights is one guard (the screen shows the control for either), like hasAnyPermission without the aliases
        res.append(("fn:hasExactPermission", "|".join(re.findall(r'"([^"]+)"', m.group(0))), text.count("\n", 0, m.start()) + 1, m.end()))
    for m in re.finditer(r'\b(hasPermission|hasExactPermission|can|hasPerm)\(\s*"([^"]+)"\s*\)', text):
        if any(o.start() <= m.start() < o.end() for o in ors):
            continue
        res.append(("fn:" + m.group(1), m.group(2), text.count("\n", 0, m.start()) + 1, m.end()))
    for m in re.finditer(r'hasAnyPermission\(\s*\[([^\]]*)\]\s*\)', text):
        res.append(("fn:hasAnyPermission", "|".join(re.findall(r'"([^"]+)"', m.group(1))), text.count("\n", 0, m.start()) + 1, m.end()))
    out = []
    for kind, perm, line, end in res:
        src_line = text.split(chr(10))[line - 1]
        if "enabled:" in src_line or re.match(r"\s*can[A-Z]\w*:\s*has", src_line):
            continue   # a data-fetch gate or a permission-hook property: there is no control to look for
        slug = "m52-" + re.sub(r"[^a-z0-9]+", "-", perm.lower()).strip("-")   # added by add_testids for guards that gate a flag
        window = text[end:end + 500]
        if re.match(r"\s*(?:const|let|var)\s+\w+\s*=", src_line):
            window = ""   # `const canX = hasPermission(..)`: the control that uses it is elsewhere, the next tx() is an unrelated heading
        hint = None   # the first label that names a control: not a pending text ("Running AI…"), not a heading, label, paragraph or placeholder
        for hm in re.finditer(r'tx\(\s*"((?:[^"\\]|\\.)*)"', window):
            tag = re.search(r"<(\w+)[^<>]*$", window[:hm.start()])
            if hm.group(1).strip() in ("Cancel", "Close", "Back") or hm.group(1).rstrip().endswith(("…", "...")) or (tag and tag.group(1) in ("h1", "h2", "h3", "h4", "label", "p")) or re.search(r"placeholder=\{\s*$", window[:hm.start()]):
                continue
            if window[:hm.start()].rstrip().endswith(","):
                continue   # a later argument of a call, e.g. the success message of run(() => post(..), tx("Sync finished.")): not the control's label
            hint = hm
            break
        tid = re.search(r'data-testid="([^"]+)"', window)   # a stable id needs no translation
        use_tid = tid and (not hint or tid.start() < hint.start())
        if not use_tid and f'data-testid="{slug}"' in text:
            out.append({"kind": kind, "permission": perm, "line": line, "hint": "testid:" + slug})
            continue
        out.append({"kind": kind, "permission": perm, "line": line, "hint": ("testid:" + tid.group(1)) if use_tid else (hint.group(1) if hint else None)})
    return out


def scan_tree(start: Path, depth=3, seen=None):
    """guards in a page and the components it imports (depth-limited)."""
    seen = seen if seen is not None else set()
    if start in seen or not start.is_file():
        return []
    seen.add(start)
    text = read(start)
    rel = start.relative_to(FE).as_posix()
    found = [{**g, "file": rel} for g in guards_in(text)]
    if depth > 0:
        for spec in IMPORT_RE.findall(text):
            tgt = resolve_import(start, spec)
            if not tgt:
                continue
            r = tgt.relative_to(FE).as_posix()
            if any(r.startswith(s) or ("/" + s) in ("/" + r) for s in SKIP_FOLLOW):
                continue
            if r.startswith("app/") and tgt.name == "page.tsx" and tgt != start and depth < 3:
                continue
            found += scan_tree(tgt, depth - 1, seen)
    return found


def parse_workspace(page: Path):
    text = read(page)
    mm = re.search(r'<ModuleWorkspace\b(.*?)/>', text, re.S)
    ws_perm = None
    if mm:
        pm = re.search(r'\bpermission=(?:"([^"]+)"|\{([^}]*)\})', mm.group(1))
        ws_perm = (pm.group(1) or pm.group(2)) if pm else None
    # local name -> imported file
    comp = {}
    for m in re.finditer(r'const\s+(\w+)\s*=\s*dynamic\(\s*\(\)\s*=>\s*import\(\s*"([^"]+)"', text):
        comp[m.group(1)] = m.group(2)
    for m in re.finditer(r'import\s+(\w+)\s+from\s+"([^"]+)"', text):
        comp.setdefault(m.group(1), m.group(2))
    tabs = []
    for m in re.finditer(r'\bkey:\s*"([^"]+)"', text):
        s = text.rfind("{", 0, m.start())
        e = text.find("content:", m.end())
        if e < 0 or s < 0 or e - s > 700:
            continue
        seg = text[s:e]
        if "label" not in seg:
            continue
        lm = re.search(r'label:\s*' + TX, seg)
        pm = re.search(r'permission:\s*"([^"]+)"', seg)
        ex = bool(re.search(r'exact:\s*true', seg))
        cm = re.match(r'content:\s*<\s*(\w+)', text[e:e + 120])
        cname = cm.group(1) if cm else None
        spec = comp.get(cname) if cname else None
        tabs.append({"key": m.group(1), "label": lab(lm, 1) if lm else m.group(1), "permission": pm.group(1) if pm else None,
                     "exact": ex, "component": cname, "content_import": spec})
    return ws_perm, tabs, bool(mm)


# ------------------------------------------------------------------ feature mapping (TASKS.md)
def parse_features():
    lines = read(ROOT / "TASKS.md").split("\n")
    blocks, cur = {}, None
    for l in lines:
        m = re.match(r'^- \[(.)\] (M(?:4[3-9]|5[0-2])\.S\d+\.T\d+) [\u2014-] (.*)', l)
        if m and re.match(r'M(?:4[3-9]|5[0-2])\.S(?:00|02|03)\.', m.group(2)):
            cur = None   # baseline, gate and persona-acceptance rows are not features
            continue
        if m:
            cur = m.group(2)
            blocks[cur] = {"status": m.group(1), "title": m.group(3)[:140], "text": [l]}
            continue
        if re.match(r'^(## |- \[)', l):
            cur = None
            continue
        if cur:
            blocks[cur]["text"].append(l)
    for b in blocks.values():
        b["text"] = "\n".join(b["text"])
    return blocks


GENERIC_LABELS = {"overview", "orders", "reports", "settings", "list", "dashboard", "invoices", "customers", "products",
                  "documents", "analytics", "inventory", "quality", "planning", "production", "finance", "help", "ai", "history",
                  "logs", "users", "roles", "templates", "approvals", "audit", "notifications", "calendar", "search", "security"}


WS_WORDS = {"CRM", "Marketing", "Finance", "Sales", "Procurement", "Logistics", "HR", "Kenya Payroll", "Helpdesk", "Integrations",
            "Maintenance", "Utilities", "POS", "NPD", "Communication", "Shop Floor", "Field App", "Warehouses & WMS", "Analytics"}


# Hand mapping for features the text heuristics miss or mis-map (T047 closure item 8). A list = the screens that carry the feature (replaces the
# heuristic hits); a string = the task is not bound to a screen, with the reason.
FEATURE_MANUAL_MAP = {
    "M45.S01.T002": ["nav:crm#data-hub", "nav:crm#prospecting"],   # the heuristic hit was inventory#traceability (a label match); research is POST /customer-data/research on the CRM data hub
    "M45.S01.T016": ["nav:admin#security"],                        # staff SSO settings: /dashboard/security/sso, a sub-page of Admin > Security; the sign-in button is on /login
    "M46.S01.T005": ["nav:marketing#website", "nav:marketing#seo-pro"],
    "M47.S01.T006": ["nav:marketing#website"],                     # public CMS rate limits, sitemap, experiments
    "M47.S01.T007": ["nav:marketing#content-studio"],
    "M48.S01.T015": "review-evidence task: independent review reports stored at the gate, no screen",
    "M48.S01.T017": "test-harness defect (M20 test files hit the dev DB): backend tests only, no screen",
    "M48.S01.T020": ["nav:marketing#ads", "nav:crm#ads"],           # TikTok minimum budget refused in the ads UI
    "M48.S01.T021": ["nav:sales#quotes", "nav:my-approvals"],
    "M49.S01.T014": ["nav:marketing#studio", "nav:my-approvals"],
    "M50.S01.T013": ["nav:admin#security", "nav:integrations#sync", "nav:my-approvals"],
    "M50.S01.T014": ["nav:crm#prospecting"],
}


def map_features(screens: dict, features: dict, ws_index: dict):
    """feature id -> list of (screen_id, basis). Bases: route (explicit /dashboard path), tab_ref (tab=key or quoted tab label
    next to an arrow), path (frontend/src path), label (a non-generic tab label appears as text)."""
    by_route = defaultdict(list)
    for sid, s in screens.items():
        by_route[s["route"]].append(sid)
    label_idx = []
    for sid, s in screens.items():
        if s["kind"] == "tab":
            lbl = s["label"].lower()
            if len(lbl) >= 7 and lbl not in GENERIC_LABELS:
                label_idx.append((re.compile(r'(?<![A-Za-z])' + re.escape(lbl) + r'(?![A-Za-z])', re.I), sid))
    for sid, s in screens.items():
        s["features"] = []
    fmap = {}
    for fid, f in features.items():
        t = f["text"]
        hits = {}
        for r in re.findall(r'/dashboard/[A-Za-z0-9_\-/\[\]]+', t):
            r = r.rstrip("/")
            for sid in by_route.get(r, []):
                hits.setdefault(sid, "route")
            if r not in by_route:
                for pref_route, sids in by_route.items():
                    if r.startswith(pref_route + "/") and pref_route != "/dashboard":
                        for sid in sids:
                            if screens[sid]["kind"] in ("workspace", "standalone", "link"):
                                hits.setdefault(sid, "route_prefix")
        for m in re.finditer(r'[?&]tab=([a-z0-9\-]+)', t):
            pass
        for m in re.finditer(r'(?:frontend/src/|\b)app/dashboard/([a-z0-9\-/\[\]]+?)/page\.tsx', t):
            for sid in by_route.get("/dashboard/" + m.group(1), []):
                hits.setdefault(sid, "path")
        for rx, sid in label_idx:
            if rx.search(t):
                hits.setdefault(sid, "label")
        head = "\n".join(t.split("\n")[:8])
        for sid, s in screens.items():
            if s["kind"] == "workspace" and s["label"] in WS_WORDS and re.search(r'(?<![A-Za-z/])' + re.escape(s["label"]) + r'(?![A-Za-z])', head):
                hits.setdefault(sid, "workspace_word")
        man = FEATURE_MANUAL_MAP.get(fid)
        if isinstance(man, list):
            hits = {sid: "manual" for sid in man if sid in screens}
        fmap[fid] = hits
        for sid, basis in hits.items():
            screens[sid]["features"].append({"id": fid, "basis": basis})
    return fmap


# ------------------------------------------------------------------ catalog build
def build_catalog():
    nav = parse_nav()
    redirects = parse_redirects()
    BYPASS.update(parse_bypass())
    screens: dict[str, dict] = {}
    pages = sorted((FE / "app" / "dashboard").rglob("page.tsx"))
    page_by_route = {route_of(p): p for p in pages}

    ws_routes = {}
    tab_pages = set()

    def add(sid, **kw):
        screens[sid] = {"id": sid, **kw}
        return screens[sid]

    # navigation entries
    for e in nav:
        sid = f"nav:{e['id']}"
        pg = page_by_route.get(e["href"])
        ws_perm, tabs, is_ws = (None, [], False)
        if pg and e["type"] == "workspace":
            ws_perm, tabs, is_ws = parse_workspace(pg)
        actions = []
        if pg:
            actions = [g for g in scan_tree(pg, depth=2) if g["kind"] != "RequirePermission"]
        page_gate = [g for g in (scan_tree(pg, depth=0) if pg else []) if g["kind"] == "RequirePermission"]
        s = add(sid, kind="workspace" if e["type"] == "workspace" else "link", route=e["href"], label=e["label"], cluster=e["cluster"],
                nav_permission=e["permission"], page_permission=ws_perm or (page_gate[0]["permission"] if page_gate else None),
                page_file=pg.relative_to(FE).as_posix() if pg else None, is_module_workspace=is_ws, tab_key=None,
                exact=False, search_hints=e["hints"], parent=None, actions=[])
        s["_actions_raw"] = actions
        ws_routes[e["href"]] = sid
        for t in tabs:
            tid = f"{sid}#{t['key']}"
            content = resolve_import(pg, t["content_import"]) if t["content_import"] else None
            acts = []
            if content:
                tab_pages.add(content)
                acts = [g for g in scan_tree(content, depth=2) if g["kind"] != "RequirePermission"]
                inner_gate = [g for g in scan_tree(content, depth=0) if g["kind"] == "RequirePermission"]
            else:
                inner_gate = []
            ts = add(tid, kind="tab", route=e["href"], label=t["label"], cluster=e["cluster"], nav_permission=None,
                     page_permission=t["permission"], inner_page_permission=inner_gate[0]["permission"] if inner_gate else None,
                     page_file=content.relative_to(FE).as_posix() if content else (pg.relative_to(FE).as_posix() if pg else None),
                     tab_key=t["key"], exact=t["exact"], parent=sid, actions=[], search_hints=[],
                     content_local=not bool(content))
            ts["_actions_raw"] = acts

    nav_routes = {e["href"] for e in nav}
    # remaining pages
    unguarded, standalone_guarded, redirected_pages, child_pages = [], [], [], []
    for p in pages:
        r = route_of(p)
        if r in ws_routes or p in tab_pages:
            continue
        gates = [g for g in scan_tree(p, depth=0) if g["kind"] == "RequirePermission"]
        fnguards = [g for g in scan_tree(p, depth=0) if g["kind"].startswith("fn:")]
        rd = redirected(r, redirects)
        code = read(p)
        only_redirect = bool(re.search(r'\bredirect\(|router\.(?:replace|push)\(', code)) and len(code.splitlines()) < 40
        info = {"route": r, "file": p.relative_to(FE).as_posix(), "gates": [g["permission"] for g in gates],
                "fn_guards": sorted({g["permission"] for g in fnguards})[:6], "redirect_to": rd, "only_redirect": only_redirect,
                "dynamic": "[" in r}
        if rd or only_redirect:
            redirected_pages.append(info)
        elif gates:
            standalone_guarded.append((p, info, gates))
        else:
            unguarded.append(info)
    for p, info, gates in standalone_guarded:
        r = info["route"]
        sid = f"page:{r}"
        acts = [g for g in scan_tree(p, depth=2) if g["kind"] != "RequirePermission"]
        s = add(sid, kind="standalone", route=r, label=r.split("/")[-1] or r, cluster=None, nav_permission=None,
                page_permission=gates[0]["permission"], page_file=info["file"], tab_key=None, exact=False, parent=None,
                actions=[], search_hints=[], extra_gates=[g["permission"] for g in gates[1:]])
        s["_actions_raw"] = acts
    return nav, screens, unguarded, redirected_pages, redirects, ws_routes


# ------------------------------------------------------------------ ancestor workspace policy (for unguarded pages)
def ancestor_permission(route: str, nav, screens):
    best = None
    for e in nav:
        if e["permission"] and (route == e["href"] or route.startswith(e["href"] + "/")):
            if not best or len(e["href"]) > len(best[0]):
                best = (e["href"], e["permission"])
    return best


# ====================================================================== external / operational personas
# One entry per persona that is NOT one of the 42 seeded staff roles.  ``id`` is the proposed stable
# subtask id under M52.S02.T045.  ``login`` tells seed_personas.py what to create.
#   caps  = capabilities the persona holds (drives the expected allow/deny of the rows in EXT_SCREENS below)
#   staff = a staff-shell login (role-less + linked record, or a small explicit permission list)
PORTAL_ROLES = {  # from backend/app/api/v1/endpoints/portal_self.py ORDERING_ROLES / CLAIM_ROLES / pay-mpesa
    "OWNER": {"order", "claim", "pay"}, "BUYER": {"order", "claim", "pay"}, "FINANCE": {"pay"},
    "LOGISTICS": {"claim"}, "VIEWER": set(), "CUSTOM": set()}
SUPPLIER_ROLES = {  # supplier_self.py RESPOND/UPLOAD/PAYMENT roles
    "OWNER": {"respond", "upload", "payments"}, "SALES": {"respond", "upload"}, "LOGISTICS": {"respond", "upload"},
    "FINANCE": {"upload", "payments"}, "QUALITY": {"upload"}, "VIEWER": set(), "CUSTOM": set()}


def _ext():
    P = []

    def add(key, name, realm, group, caps, login, evidence, covered_by=None, dedupe=None, notes=None, staff=None):
        P.append({"key": key, "name": name, "realm": realm, "group": group, "caps": sorted(caps), "login": login,
                  "evidence": evidence, "covered_by": covered_by, "dedupe_evidence": dedupe, "notes": notes, "staff": staff})

    # --- field / operational (staff shell, role-less login + a linked record) -------------------
    add("field_rep_foot", "Sales rep / pre-seller (on foot)", "field", "field", {"rep", "offline"},
        {"kind": "staff_link", "link": "sales_rep", "vehicle": "FOOT"},
        ["backend/app/api/v1/endpoints/field_app.py:113", "backend/app/models/field_sales.py:17"], staff={"flags": ["field_app"]})
    add("field_moto_rider", "Moto rider (motorbike sales, M-Pesa STK)", "field", "field", {"rep", "moto", "offline"},
        {"kind": "staff_link", "link": "sales_rep", "vehicle": "MOTORBIKE"},
        ["backend/app/models/field_sales.py:14", "backend/app/api/v1/endpoints/moto_sales.py:62"], staff={"flags": ["field_app"]})
    add("field_van_seller", "Van seller (van stock, van sales)", "field", "field", {"rep", "van", "offline"},
        {"kind": "staff_link", "link": "sales_rep", "vehicle": "VAN"},
        ["backend/app/models/van_sales.py:98", "backend/app/api/v1/endpoints/van_sales.py:35"], staff={"flags": ["field_app", "van_driver"]})
    add("delivery_driver", "Delivery driver (my trip, proof of delivery)", "field", "field", {"driver", "offline"},
        {"kind": "staff_link", "link": "driver_trip"},
        ["backend/app/models/delivery.py:43", "backend/app/api/v1/endpoints/field_app.py:220"], staff={"flags": ["field_app"]})
    add("fleet_driver", "Fleet driver (fleet register record linked to a driver login)", "field", "field", {"driver", "offline"},
        {"kind": "staff_link", "link": "driver_trip", "fleet_record": True},
        ["backend/app/models/fleet.py:102"],
        dedupe="Same screens as delivery_driver once linked (field app Trips tab); the fleet record is what staff Logistics > Fleet "
               "shows. Kept as its own login so the fleet_drivers.employee_id -> login link is verified; its field-app click log may "
               "be shared with delivery_driver.", staff={"flags": ["field_app", "my_hr"]})   # seed_personas links an Employee to this login: /auth/me then reports my_hr too
    add("collector", "Collector (open balances: cash, M-Pesa, cheque)", "field", "field", {"collector", "offline"},
        {"kind": "staff_link", "link": "dunning_collector"},
        ["backend/app/api/v1/endpoints/field_app.py:405", "backend/app/models/dunning.py:147"], staff={"flags": ["field_app"]})
    add("merchandiser", "Merchandiser (shelf check after check-in)", "field", "field", {"rep", "offline"},
        {"kind": "staff_link", "link": "sales_rep", "vehicle": "FOOT", "route_kind": "merchandising"},
        ["backend/app/api/v1/endpoints/field_app.py:824"],
        dedupe="Shelf check is a stop mode (Check in / Shelf / Order / Collect) of every rep, so the screens equal field_rep_foot. "
               "There is no merchandiser role (M48 inventory gap 3). Own login kept for a merchandising-only route fixture.",
        staff={"flags": ["field_app"]})
    add("till_cashier", "POS cashier (till session)", "special", "field", {"pos"},
        {"kind": "staff_perms"}, ["backend/app/api/v1/endpoints/pos.py:116"],
        notes="Least-privilege till login (sales.view/sales.create only); the seeded pos_cashier role is covered by S.pos_cashier. "
              "Key differs from that role so the two logins (m52_<key>) never share a user.", staff={"perms": ["sales.view", "sales.create"]})
    add("ess_employee", "Employee self-service (My HR, payslips, leave, business card)", "ess", "ess", {"employee"},
        {"kind": "staff_link", "link": "employee"}, ["backend/app/api/v1/endpoints/ess_self.py:99"], staff={"flags": ["my_hr"]})
    # --- staff special identities --------------------------------------------------------------
    add("impersonating_admin", "Support admin impersonating another user (audited, time-boxed)", "special", "special", {"impersonate"},
        {"kind": "staff_perms"}, ["backend/app/api/v1/endpoints/impersonation.py:29"], staff={"perms": ["users.view", "users.impersonate"]})
    add("sso_user", "SSO user (SAML against the M50 simulator IdP)", "special", "special", {"sso"},
        {"kind": "staff_role", "role": "crm_manager"},
        ["backend/app/api/v1/endpoints/sso.py:27", "backend/tests/provider_sim/saml_idp_m50_app.py"],
        notes="Non-privileged CRM user whose e-mail the IdP asserts. Start the simulator IdP before seeding (the seed copies its certificate into the SAML config).",
        staff={"perms": []})
    add("api_client_pat", "API client (personal access token) and API portal user", "special", "special", {"pat"},
        {"kind": "staff_perms", "then": "create the token in Integrations > Developer"},
        ["backend/app/api/v1/endpoints/access_tokens.py:31"], staff={"perms": ["integrations.view"]})
    add("mcp_client", "MCP server client (AI agent)", "special", "special", {"mcp"},
        {"kind": "walkthrough_fixture", "what": "token created in the UI by a staff persona"},
        ["backend/app/api/v1/endpoints/mcp_server.py:22"], staff={"perms": []})
    for r, rights in (("ADMIN", "company_admin"), ("USER", "company_user"), ("VIEWER", "company_viewer")):
        add(f"company_member_{r.lower()}", f"Company membership {r} (narrows a staff role inside one company)", "special", "special",
            {rights}, {"kind": "company_access", "role": r}, ["backend/app/models/company.py:14"],
            staff={"perms": ["company.view", "company.edit", "company.manage"]},
            notes="Identical permission codes for all three; only the membership role differs (ADMIN manages access, USER writes, VIEWER reads). A second company has no members.")
    add("addin_user", "Outlook / Gmail CRM add-in user", "special", "special", {"addin"},
        {"kind": "staff_perms"}, ["backend/app/api/v1/endpoints/crm_addin.py"], staff={"perms": ["crm.view", "crm.create"]})
    # --- customer / distributor / retailer portal ----------------------------------------------
    for role in PORTAL_ROLES:
        add(f"portal_customer_{role.lower()}", f"Portal CUSTOMER account, user role {role}", "portal", "portal",
            {f"p_{c}" for c in PORTAL_ROLES[role]}, {"kind": "portal", "account_type": "CUSTOMER", "role": role},
            ["backend/app/models/portal.py:31", "backend/app/api/v1/endpoints/portal_self.py:32-33"],
            dedupe=("No endpoint or screen branches on CUSTOM; it holds exactly the VIEWER rights (no order, claim or payment). "
                    "Own login kept so the claim 'identical' is proven by its denied cells.") if role == "CUSTOM" else None)
    for at in ("DISTRIBUTOR", "KEY_ACCOUNT", "RETAILER", "INSTITUTIONAL", "MIXED"):
        add(f"portal_{at.lower()}_buyer", f"Portal {at} account, BUYER (distributor / dealer / retailer ordering)", "portal", "portal",
            {"p_order", "p_claim", "p_pay"}, {"kind": "portal", "account_type": at, "role": "BUYER"},
            ["backend/app/models/portal.py:15", "backend/app/services/customer_pricing.py"],
            notes="Account type changes pricing (distributor price list), promotions flag and credit terms, not screens; the "
                  "pairing is kept because those values are acceptance-checked.")
    add("shop_signup_applicant", "Shop sign-up applicant (before approval)", "public", "portal", {"anon"},
        {"kind": "anonymous"}, ["backend/app/api/v1/endpoints/portal_self.py:157"])
    # --- supplier portal -------------------------------------------------------------------------
    for role in SUPPLIER_ROLES:
        add(f"supplier_{role.lower()}", f"Supplier portal user, role {role}", "supplier", "supplier",
            {f"s_{c}" for c in SUPPLIER_ROLES[role]}, {"kind": "supplier", "role": role},
            ["backend/app/models/supplier_portal.py:22", "backend/app/api/v1/endpoints/supplier_self.py:27-29"],
            dedupe=("No endpoint branches on CUSTOM; rights equal VIEWER (no respond, upload or payments)." if role == "CUSTOM" else None))
    # --- public visitors / token holders ---------------------------------------------------------
    pub = [("website_visitor", "Website visitor (analytics consent and collection)", "web_analytics_public.py:77"),
           ("known_web_identity", "Known web identity (verified portal visitor)", "portal_self.py:215"),
           ("chat_visitor", "Website chat visitor", "chat_public.py:47"),
           ("lead_form_submitter", "Lead-form submitter / landing-page visitor", "crm_lead_forms_public.py:32"),
           ("cms_reader_member", "CMS site reader and members-only member", "cms_public.py:64"),
           ("kb_reader", "Knowledge-base / help-centre reader", "kb_public.py:28"),
           ("document_signer", "Quote or document link recipient / customer signer", "documents_public.py:40"),
           ("deal_plan_buyer", "Deal-plan (mutual action plan) buyer", "deal_plans_public.py:21"),
           ("payer", "Payer (payment link or card checkout)", "payment_links_public.py"),
           ("survey_respondent", "NPS / survey respondent", "nps_public.py:21"),
           ("booking_guest", "Meeting invitee / booking-page guest", "booking_public.py:48"),
           ("email_recipient", "E-mail recipient (unsubscribe, preferences, consent confirm, verify e-mail)", "crm_unsubscribe_public.py:27"),
           ("pack_qr_consumer", "Consumer scanning a pack QR code / business-card viewer", "traceability.py:529")]
    for key, name, ev in pub:
        add(key, name, "public", "public", {"anon"}, {"kind": "anonymous"}, [f"backend/app/api/v1/endpoints/{ev}"],
            notes="No password login: acceptance uses the token/link produced by the staff flow (seed_personas.py lists the flow).")
    return P


EXTERNAL_PERSONAS = _ext()
for _i, _p in enumerate(EXTERNAL_PERSONAS, 1):
    _p["id"] = f"M52.S02.T045.P{_i:02d}"
    _p["username"] = "m52_" + _p["key"]
    _p["email"] = _p["key"].replace("_", "-") + "@povu-demo.example.com"

# screens per external realm: (id, route, label, required capability or None = any persona of the realm, kind)
# kind: route | action | denied.   capability "never" = the persona must be refused.
EXT_SCREENS = {
    "portal": [
        ("login", "/portal/login", "Portal sign-in", None, "route"), ("activate", "/portal/activate", "Set password from invitation", None, "route"),
        ("home:order", "/portal", "Order tab (catalog, cart)", None, "route"), ("tab:promotions", "/portal?tab=promotions", "Promotions tab", None, "route"),
        ("tab:orders", "/portal?tab=orders", "Orders tab (list, detail, tracking)", None, "route"), ("tab:statement", "/portal?tab=statement", "Statement tab", None, "route"),
        ("tab:claims", "/portal?tab=claims", "Claims tab", None, "route"), ("tab:support", "/portal?tab=support", "Support tab (tickets, reply, attachments, rate)", None, "route"),
        ("tab:feedback", "/portal?tab=feedback", "Feedback tab", None, "route"), ("tab:points", "/portal?tab=points", "Points (loyalty) tab", None, "route"),
        ("act:place_order", "/portal", "Place order", "p_order", "action"), ("act:reorder", "/portal?tab=orders", "Order again", "p_order", "action"),
        ("act:pay_mpesa", "/portal?tab=orders", "Pay open order with M-Pesa (simulator)", "p_pay", "action"),
        ("act:submit_claim", "/portal?tab=claims", "Submit claim", "p_claim", "action"),
        ("act:create_ticket", "/portal?tab=support", "Create support ticket", None, "action"), ("act:change_password", "/portal", "Change password", None, "action"),
        ("act:sign_out", "/portal", "Sign out and session expiry", None, "action"),
        ("deny:staff_dashboard", "/dashboard", "Direct staff route with a portal session", "never", "denied"),
        ("deny:supplier_portal", "/supplier", "Direct supplier route with a portal session", "never", "denied"),
        ("deny:other_account_order", "/api/v1/portal-self/orders/<other account>", "Another account's order (404)", "never", "denied")],
    "supplier": [
        ("login", "/supplier/login", "Supplier sign-in", None, "route"), ("activate", "/supplier/activate", "Set password from invitation", None, "route"),
        ("tab:pos", "/supplier", "Purchase orders tab (list, detail)", None, "route"), ("tab:docs", "/supplier?tab=docs", "Documents tab", None, "route"),
        ("tab:payments", "/supplier?tab=payments", "Payments tab (hidden without the right)", "s_payments", "route"),
        ("act:acknowledge_po", "/supplier", "Confirm / reject purchase order", "s_respond", "action"),
        ("act:propose_eta", "/supplier", "Propose new delivery date", "s_respond", "action"),
        ("act:upload_document", "/supplier?tab=docs", "Upload invoice / certificate", "s_upload", "action"),
        ("act:sign_out", "/supplier", "Sign out and session expiry", None, "action"),
        ("deny:staff_dashboard", "/dashboard", "Direct staff route with a supplier session", "never", "denied"),
        ("deny:portal", "/portal", "Direct customer-portal route with a supplier session", "never", "denied"),
        ("deny:other_supplier_po", "/api/v1/supplier-self/purchase-orders/<other supplier>", "Another supplier's PO (404)", "never", "denied")],
    "field": [   # staff shell, route /dashboard/field
        ("home", "/dashboard/field", "Field app home (set-up state)", None, "route"),
        ("tab:route", "/dashboard/field", "My route tab (moto label for motorbike)", "rep", "route"),
        ("act:check_in", "/dashboard/field", "Check in at stop (GPS)", "rep", "action"), ("act:shelf_check", "/dashboard/field", "Shelf check", "rep", "action"),
        ("act:take_order", "/dashboard/field", "Take order at stop", "rep", "action"), ("act:collect_at_stop", "/dashboard/field", "Collect payment at stop", "rep", "action"),
        ("act:mpesa_stk", "/dashboard/field", "M-Pesa STK push from the collection form (at a route stop or in the collect tab)", "rep|collector", "action"), ("act:van_stock", "/dashboard/van-sales", "Van stock load / sell", "van", "action"),
        ("tab:collect", "/dashboard/field?tab=collect", "Collect tab (open balances)", "collector", "route"),
        ("act:record_collection", "/dashboard/field", "Record cash / M-Pesa / cheque collection", "collector", "action"),
        ("tab:trips", "/dashboard/field?tab=trips", "My deliveries tab", "driver", "route"),
        ("act:start_trip", "/dashboard/field", "Start trip", "driver", "action"), ("act:pod", "/dashboard/field", "Proof of delivery (signature/photo) or failed delivery", "driver", "action"),
        ("act:offline_reconnect", "/dashboard/field", "Offline queue and reconnect replay (client_ref idempotent)", "offline", "action"),
        ("deny:supervisor", "/dashboard/field/supervisor", "Team compliance view (needs field.supervise)", "never", "denied"),
        ("deny:sales", "/dashboard/sales", "Sales workspace (no sales.view)", "never", "denied"),
        ("deny:finance", "/dashboard/finance", "Finance workspace", "never", "denied")],
    "ess": [
        ("home", "/dashboard/ess", "My HR home", "employee", "route"), ("profile", "/dashboard/ess/profile", "My profile", "employee", "route"),
        ("card", "/dashboard/ess/card", "My business card", "employee", "route"), ("leave", "/dashboard/ess/leave", "Leave (balance, history)", "employee", "route"),
        ("attendance", "/dashboard/ess/attendance", "Attendance", "employee", "route"), ("documents", "/dashboard/ess/documents", "Documents", "employee", "route"),
        ("payslips", "/dashboard/ess/payslips", "Payslips (download)", "employee", "route"), ("requests", "/dashboard/ess/requests", "My requests", "employee", "route"),
        ("notifications", "/dashboard/ess/notifications", "Notifications", "employee", "route"),
        ("act:apply_leave", "/dashboard/ess/leave", "Submit leave request", "employee", "action"),
        ("act:submit_request", "/dashboard/ess/requests", "Submit employee request", "employee", "action"),
        ("deny:hr_admin", "/dashboard/ess/admin", "HR admin page (needs hr.view)", "never", "denied"),
        ("deny:hr_workspace", "/dashboard/hr", "HR workspace", "never", "denied"),
        ("deny:other_payslip", "/api/v1/ess-self/payslips/<other employee>", "Another employee's payslip", "never", "denied")],
}
# extra rows for staff-special personas, on top of the staff engine rows: (id, route, label, expect)
SPECIAL_ROWS = {
    "impersonating_admin": [("act:start_impersonation", "/dashboard/admin?tab=users", "Start audited support session", "ALLOW"), ("act:end_impersonation", "banner", "End session; audit entries exist", "ALLOW"),
                            ("deny:impersonate_superuser", "/api/v1/impersonation", "Impersonating a superuser is refused", "DENY")],
    "sso_user": [("act:sso_login", "/login", "SAML sign-in through the simulator IdP (signed assertion posted to /sso/saml/acs)", "ALLOW"),
                 ("deny:privileged_via_sso", "/api/v1/sso/saml/acs", "A privileged (finance/admin) account is refused by SSO and must use password + authenticator", "DENY"),
                 ("act:privileged_password_2fa", "/login", "The same privileged account signs in with password and TOTP", "ALLOW")],
    "api_client_pat": [("act:create_pat", "/dashboard/integrations?tab=developer", "Create / revoke personal access token", "ALLOW"), ("act:api_call_with_pat", "/api/v1/...", "Call the API with the token (scopes honoured)", "ALLOW"),
                       ("deny:pat_outside_scope", "/api/v1/...", "Token cannot exceed its owner's permissions", "DENY")],
    "mcp_client": [("act:mcp_session", "/api/v1/mcp", "MCP session with token", "ALLOW"), ("deny:mcp_without_token", "/api/v1/mcp", "No or invalid token refused", "DENY")],
    "company_member_admin": [("act:manage_company_access", "/dashboard/admin?tab=companies", "Grant / revoke company access", "ALLOW"), ("act:write_in_company", "any", "Write inside own company", "ALLOW"), ("deny:other_company", "any", "Other company's records refused", "DENY")],
    "company_member_user": [("act:write_in_company", "any", "Write inside own company", "ALLOW"), ("deny:manage_company_access", "/dashboard/admin?tab=companies", "Cannot grant access", "DENY"), ("deny:other_company", "any", "Other company's records refused", "DENY")],
    "company_member_viewer": [("act:view_in_company", "any", "Read inside own company", "ALLOW"), ("deny:write_in_company", "any", "Write refused (VIEWER)", "DENY"), ("deny:other_company", "any", "Other company's records refused", "DENY")],
    "addin_user": [("route:authorize", "/addin/authorize", "Add-in authorize page", "ALLOW"), ("act:log_email_to_crm", "add-in task pane", "Log an e-mail to a CRM record", "ALLOW"), ("deny:no_crm_right", "/api/v1/crm-addin", "Refused without crm rights", "DENY")],
    "till_cashier": [("route:pos", "/dashboard/pos", "POS workspace (nav needs sales.view)", "ALLOW"), ("act:open_session", "/dashboard/pos", "Open till session", "ALLOW"), ("act:sell_and_close", "/dashboard/pos", "Sell, take payment, close session", "ALLOW"),
                    ("deny:finance", "/dashboard/finance", "Finance workspace", "DENY")],
}
# public personas: persona key -> [(route, label, expect, note)]
PUBLIC_SCREENS = {
    "website_visitor": [("/site/[key]", "Public site with consent banner", "ALLOW", "non-essential cookies declined by default"), ("/site/[key]/[locale]/blog", "Blog", "ALLOW", ""), ("/dashboard", "Staff route", "DENY", "login redirect")],
    "known_web_identity": [("/portal", "Signed-in shop user verifies the browser id (marketing consent only)", "ALLOW", ""), ("/portal/login", "Sign-in", "ALLOW", "")],
    "chat_visitor": [("/chat", "Chat widget page", "ALLOW", ""), ("/dashboard/crm", "Staff CRM", "DENY", "")],
    "lead_form_submitter": [("/forms/[slug]", "Lead form (submit, consent)", "ALLOW", ""), ("/lp/[slug]", "Landing page", "ALLOW", ""), ("/forms/<unknown>", "Unknown slug is not found", "DENY", "")],
    "cms_reader_member": [("/site/[key]/[locale]/[[...path]]", "CMS page", "ALLOW", ""), ("/kb/members", "Members-only page (portal account on the access list)", "ALLOW", "member only"), ("/kb/members (anonymous)", "Members page without login", "DENY", "")],
    "kb_reader": [("/kb", "Help centre home", "ALLOW", ""), ("/kb/[slug]", "Article", "ALLOW", ""), ("/kb/<draft>", "Unpublished article", "DENY", "")],
    "document_signer": [("/d/[token]", "Quote/document link (view, accept, sign with e-mail code)", "ALLOW", ""), ("/docs/[token]", "Document viewer", "ALLOW", ""), ("/d/<expired token>", "Expired or used token", "DENY", "")],
    "deal_plan_buyer": [("/plan/[token]", "Mutual action plan (view, tick own steps)", "ALLOW", ""), ("/plan/<bad token>", "Invalid token", "DENY", "")],
    "payer": [("/pay/[token]", "Payment link / card checkout (Pesapal simulator)", "ALLOW", ""), ("/pay/<paid token>", "Already paid link", "DENY", "")],
    "survey_respondent": [("/nps/[token]", "NPS response", "ALLOW", ""), ("/survey/[token]", "Survey response", "ALLOW", ""), ("/nps/<used token>", "Second submission refused", "DENY", "")],
    "booking_guest": [("/book/[slug]", "Booking page (pick slot, confirm)", "ALLOW", ""), ("/book/manage/[token]", "Reschedule / cancel", "ALLOW", ""), ("/book/manage/<bad token>", "Invalid token", "DENY", "")],
    "email_recipient": [("/unsubscribe", "Unsubscribe and preferences", "ALLOW", ""), ("/consent-confirm", "Double opt-in confirm", "ALLOW", ""), ("/verify-email", "Verify e-mail", "ALLOW", ""), ("/unsubscribe (bad token)", "Invalid token", "DENY", "")],
    "pack_qr_consumer": [("/verify/[token]", "Pack QR trace result", "ALLOW", ""), ("/v/[token]", "Visitor verify", "ALLOW", ""), ("/kartvizit/[slug]", "Business card", "ALLOW", ""), ("/verify/<unknown>", "Unknown code", "DENY", "")],
    "shop_signup_applicant": [("/portal/signup", "Request an ordering account", "ALLOW", ""), ("/portal", "Ordering before approval", "DENY", "")],
}


# M48/PERSONA_INVENTORY.md lists 92 identities (42 staff roles + 50); this matrix has 91 personas (42 + 49 external). Net difference: one identity.
# How each differing inventory entry maps (T047 closure item 8).
INVENTORY_RECONCILIATION = {
    "inventory_identities": 92, "matrix_personas": 91, "difference": 1,
    "explanation": "50 external inventory identities vs 49 external personas. P07 (account type CUSTOMER) is not its own persona: it is the account type of "
                   "the six role personas portal_customer_* (P18-P23), so its screens and actions are covered there. X05 (company membership) is one "
                   "inventory identity but three personas (ADMIN, USER, VIEWER); X06 (line-scoped production operator) and X07 (approver in My Approvals) "
                   "have no persona of their own (see folded). 50 - 1 (P07 folded) - 2 (X06, X07 folded) + 2 (X05 split) = 49.",
    "folded": {
        "D P07 account type CUSTOMER": "portal_customer_owner..portal_customer_custom (M52.S02.T045.P18-P23)",
        "X06 line-scoped production operator": "S.shop_floor_operator staff persona (menu, routes) + the --actions flow MF-3 (line scope refusal) in coordination/milestones/M52/gate/actions",
        "X07 approver in My Approvals": "every staff persona with the my_approvals flag (row nav:my-approvals) + the --actions flows SA-4 / FI-4 (approver is not the creator)",
        "X05 company membership": "split into company_member_admin / _user / _viewer (P14-P16)",
    },
    "unresolved": [],
}


# ====================================================================== rows
def cells(status="PENDING"):
    return {k: status for k in CELL_KEYS}


class Persona:
    def __init__(self, pid, kind, perms, flags, label):
        self.pid, self.kind, self.perms, self.flags, self.label = pid, kind, perms, flags, label
        self.rows = []

    def add(self, rid, screen, rtype, expect, reason, extra=None, status="PENDING"):
        r = {"id": f"{self.pid}|{rid}", "screen": screen, "type": rtype, "expect": expect, "reason": reason}
        if extra:
            r.update(extra)
        r["cells"] = cells("NOT_APPLICABLE" if expect == "NOT_APPLICABLE" else status)
        self.rows.append(r)


def needs_two_fa(perms):
    return any(p.startswith("finance.") for p in perms)


# controls the page guards with hasExactPermission and the backend with the plain right: an _own_scope grant does not open them
EXACT_ACTIONS = {("nav:shop-floor#terminal", "production.view")}


def add_action_row(p, sid, perm, acts, hp):
    exact = (sid, perm) in EXACT_ACTIONS or any((a.get("via") or a.get("kind")) == "fn:hasExactPermission" for a in acts or [])   # the page itself asks for the exact right
    ok = (has_exact(p.perms, perm) if exact else hp(perm)) if "expr:" not in perm else None
    ex = "ALLOW" if ok else ("DENY" if ok is False else "CHECK")
    why = ("holds " if ok else "lacks ") + perm
    if ok and (sid, perm) in SCOPE_GATED and p.label not in SCOPE_DELETE_GRANTED:
        ex, why = "DENY", f"holds {perm} but the control also needs a warehouse scope row with can_delete, which the seed gives this role none of; hidden by design"
    need = lambda c: AND_GATED.get((c["file"], (c.get("hint") or "").removeprefix("testid:")), set())
    gated = [c for c in acts or [] if not all(hp(x) for x in need(c))]
    if ok and gated:   # the control needs a sibling right this persona lacks: drop it from the ALLOW row, or expect it hidden when it was the only control
        acts = [c for c in acts if c not in gated]
        if not acts:
            miss = sorted(x for x in need(gated[0]) if not hp(x))
            ex, why, acts = "DENY", f"holds {perm} but the control sits inside nested guards that also need {', '.join(miss)}; hidden by design", gated
    if ex == "DENY" and or_group_member(perm, p.perms, p.flags):
        ex, why = "NOT_APPLICABLE", f"lacks {perm} but holds a sibling right that the same flag ORs in (the control is rightly shown)"
    p.add(f"{sid}::{perm}", sid, "action", ex, why, {"permission": perm, "controls": acts})


def staff_rows(p: Persona, catalog, defects):
    perms, flags = p.perms, p.flags
    hp = lambda c: has_perm(perms, flags, c)
    # ---- global rows ----
    g = [("login", "Sign in with the persona's own login (/login)", "ALLOW", "every staff persona"),
         ("home", "Home /dashboard after login", "ALLOW", "every staff persona"),
         ("menu", "Sidebar shows exactly the expected entries, nothing else", "ALLOW", "computed below"),
         ("logout_session", "Sign out; session expiry sends back to /login; back button shows no data", "ALLOW", "every staff persona"),
         ("notifications", "Notification bell and list", "ALLOW", "every staff persona"),
         ("global_search", "Command palette: only permitted entries are found", "ALLOW", "search hints are filtered by permission"),
         ("locale_switch", "Switch EN/SW/TR; choice persists across reload", "ALLOW", "every staff persona"),
         ("change_password", "Change password screen", "ALLOW", "every staff persona")]
    for rid, label, ex, why in g:
        p.add(f"global:{rid}", f"global:{rid}", "global", ex, why, {"label": label})
    tfa = needs_two_fa(perms) or p.label in ("owner", "admin")
    p.add("global:two_factor", "global:two_factor", "global", "ALLOW" if tfa else "NOT_APPLICABLE",
          "owner/admin or a finance permission requires TOTP at login (auth_2fa_policy)" if tfa else "role holds no finance permission and is not owner/admin: no 2FA challenge",
          {"label": "TOTP challenge at login"})
    p.add("global:offline", "global:offline", "global", "ALLOW" if flags.get("field_app") else "NOT_APPLICABLE",
          "field app queues and replays offline" if flags.get("field_app") else "offline queue exists only in the field / shop-floor apps",
          {"label": "Offline and reconnect"})
    expected_menu = []
    ws_ok = {}
    for sid, s in catalog.items():
        if s["kind"] not in ("workspace", "link"):
            continue
        nav_ok = hp(s["nav_permission"]) if s["nav_permission"] else True
        pg = s.get("page_permission")
        page_ok = hp(pg) if pg else True
        policy_ok = nav_ok
        ws_ok[sid] = policy_ok
        if nav_ok:
            expected_menu.append(s["label"])
        flag = None
        if nav_ok and not page_ok:
            flag = "NAV_ITEM_NOT_OPENABLE"
            defects["nav_unopenable"].append({"persona": p.pid, "screen": sid, "nav": s["nav_permission"], "page": pg})
        elif (not nav_ok) and page_ok and pg:
            flag = "PAGE_OPEN_MENU_HIDDEN"
            defects["page_open_menu_hidden"].append({"persona": p.pid, "screen": sid, "nav": s["nav_permission"], "page": pg})
        elif (not nav_ok) and not pg and s["kind"] == "workspace" and s["nav_permission"]:
            flag = "PAGE_HAS_NO_UI_GUARD"
        extra = {"static_flag": flag} if flag else {}
        if s["route"] == "/dashboard" and sid == "nav:dashboard":
            p.add(f"{sid}", sid, "route", "ALLOW", "dashboard home: every staff persona", extra)
        elif policy_ok:
            p.add(f"{sid}", sid, "route", "ALLOW", f"holds {s['nav_permission'] or 'no permission needed'}", extra)
        else:
            p.add(f"{sid}", sid, "denied", "DENY", f"lacks {s['nav_permission']}", extra)
    p.rows[2]["expected_menu"] = expected_menu  # global:menu row
    p.expected_menu = expected_menu
    # ---- tabs + actions of allowed workspaces ----
    n_tabs = Counter()
    for sid, s in catalog.items():
        if s["kind"] == "tab" and ws_ok.get(s["parent"]):
            tp = s["page_permission"]
            if (has_exact(perms, tp) if s["exact"] else hp(tp)) if tp else True:
                n_tabs[s["parent"]] += 1
    for sid, s in catalog.items():
        if s["kind"] == "workspace" and ws_ok.get(sid) and s["is_module_workspace"] and n_tabs[sid] == 0:
            defects["workspace_without_visible_tab"].append({"persona": p.pid, "screen": sid, "nav": s["nav_permission"]})
    for sid, s in catalog.items():
        if s["kind"] == "tab":
            if not ws_ok.get(s["parent"]):
                continue
            tp = s["page_permission"]
            tab_ok = (has_exact(perms, tp) if s["exact"] else hp(tp)) if tp else True
            inner = s.get("inner_page_permission")
            extra = {}
            if tab_ok and inner and not hp(inner):
                extra["static_flag"] = "TAB_VISIBLE_CONTENT_DENIED"
                defects["tab_visible_content_denied"].append({"persona": p.pid, "screen": sid, "tab": tp, "inner_gate": inner})
            if tab_ok:
                p.add(sid, sid, "route", "ALLOW", f"holds {tp or 'no tab permission'}" + (" (exact grant)" if s["exact"] else ""), extra)
                for perm, acts in group_actions(s).items():
                    add_action_row(p, sid, perm, acts, hp)
            else:
                p.add(sid, sid, "denied", "DENY", f"tab hidden: lacks {tp}" + (" as an exact (non-scoped) grant" if s["exact"] and hp(tp) else ""),
                      {"fallback": "?tab=<key> falls back to the first visible tab"})
        elif s["kind"] in ("workspace", "link") and ws_ok.get(sid):
            for perm, acts in group_actions(s).items():
                add_action_row(p, sid, perm, acts, hp)
        elif s["kind"] == "standalone":
            gp = s["page_permission"]
            ok = has_exact(perms, gp) if s["route"] in EXACT_PAGES else hp(gp)
            p.add(sid, sid, "route" if ok else "denied", "ALLOW" if ok else "DENY", f"{'holds' if ok else 'lacks'} {gp}",
                  {"dynamic_route": "[" in s["route"]} if "[" in s["route"] else None)
            if ok:
                for perm, acts in group_actions(s).items():
                    add_action_row(p, sid, perm, acts, hp)


# Guards that only gate a data fetch or a data-dependent area: no control is hidden, so a DENY row cannot be asserted by a control's
# absence. The driver asserts them through the API the page calls (200 with the right, 401/403 without). (file, permission) -> GET path.
DATA_GATES = {
    ("app/dashboard/crm/landing/page.tsx", "crm.view"): "/api/v1/crm/lead-forms",
    ("app/dashboard/crm/landing/page.tsx", "crm.view_all"): "/api/v1/crm/lead-forms",
    ("app/dashboard/crm/landing/page.tsx", "crm.view|crm.view_all"): "/api/v1/crm/lead-forms",   # guards_in joins an OR of exact checks
    ("app/dashboard/security/ecosystem-sync/page.tsx", "users.view"): "/api/v1/identity/sync-health",
    ("app/dashboard/pos/sessions/page.tsx", "pos.cashup_approve"): "/api/v1/pos/reports/pending",
    ("app/dashboard/crm/messaging-channels/page.tsx", "crm.edit_all"): "/api/v1/crm-channels/custom-channels",
    ("app/dashboard/finance/page.tsx", "finance.export"): "/api/v1/finance/reports/cash-position",
    ("app/dashboard/payroll/profiles/page.tsx", "hr.view"): "/api/v1/hr/employees/?limit=1",
    ("app/dashboard/procurement/rfq/page.tsx", "suppliers.view"): "/api/v1/suppliers/?limit=1",
    ("app/dashboard/shop-floor/terminal/page.tsx", "production.view"): "/api/v1/machine-ops/operators",
    ("app/dashboard/van-sales/page.tsx", "field.supervise"): "/api/v1/van-sales/ai/recommendations?status=PENDING",
    ("app/dashboard/van-sales/page.tsx", "logistics.edit"): "/api/v1/van-sales/ai/recommendations?status=PENDING",
}
# Permissions that one flag ORs together (or that alias each other, e.g. x.adjust / x.adjust_all): a persona that holds ANY member
# can still see the control, so a DENY row for another member is not applicable (the UI and API rightly allow it).
GATE_GROUPS = [
    {"crm.view", "crm.view_all"}, {"field.supervise", "logistics.edit"}, {"inventory.adjust", "inventory.adjust_all"},
    {"quality.view", "quality.view_all"}, {"quality.create", "quality.create_all"},
    {"quality.view", "quality.view_all", "quality.gate_configure"}, {"quality.view_all", "quality.gate_configure"},
]


def group_actions(s):
    out = defaultdict(list)
    for a in s.get("actions", []):
        perm = a["permission"]
        if not re.fullmatch(r'[a-z0-9_.|]+', perm):
            perm = "expr:" + perm
        c = {"file": a["file"], "line": a["line"], "hint": a["hint"], "via": a["kind"]}
        gate = DATA_GATES.get((a["file"], perm))
        if gate and not a["hint"]:
            c["probe"] = gate
        out[perm].append(c)
    return out


def or_group_member(perm, perms, flags):
    """a persona holding another member of an OR group still reaches the control, so a DENY row for `perm` is not applicable"""
    parts = set(perm.split("|"))
    for g in GATE_GROUPS:
        if parts & g and any(has_perm(perms, flags, x) for x in g if x not in parts):
            return True
    return False


def ext_rows(p: Persona, ep, realm_screens):
    caps = set(ep["caps"])
    realm = ep["realm"]
    if realm in ("portal", "supplier", "field", "ess"):
        for sid, route, label, need, kind in EXT_SCREENS[realm]:
            if need in (None,):
                ex, why = "ALLOW", "any persona of the realm"
            elif need == "never":
                ex, why = "DENY", "outside the persona's rights"
            elif any(n in caps for n in need.split("|")):   # "a|b": either capability
                ex, why = "ALLOW", f"holds {need}"
            else:
                ex, why = "DENY", f"lacks {need}"
            if realm in ("portal", "supplier") and sid in ("login", "activate"):
                ex, why = "ALLOW", "anonymous entry page"
            if kind == "route":
                rt = "route" if ex == "ALLOW" else "denied"
            elif kind == "action":
                rt = "action" if ex == "ALLOW" else "action_denied"
            else:
                rt = "denied"
            p.add(f"ext:{realm}:{sid}", f"ext:{realm}:{sid}", rt, ex, why, {"route": route, "label": label})
    if ep["key"] in PUBLIC_SCREENS:
        for route, label, ex, note in PUBLIC_SCREENS[ep["key"]]:
            p.add(f"pub:{route}", f"pub:{route}", "route" if ex == "ALLOW" else "denied", ex, note or "public/token route",
                  {"route": route, "label": label})
    for sid, route, label, ex in SPECIAL_ROWS.get(ep["key"], []):
        p.add(f"special:{sid}", f"special:{sid}", "route" if ex == "ALLOW" else "denied", ex, "persona-specific", {"route": route, "label": label})


# ====================================================================== defects (role independent)
def static_defects(nav, screens, unguarded, codes, roles):
    d = defaultdict(list)
    # 1. permission codes the frontend asks for but the seed never defines
    seen = defaultdict(list)
    for p in sorted(FE.rglob("*.tsx")) + sorted(FE.rglob("*.ts")):
        t = read(p)
        for g in guards_in(t):
            for c in re.split(r'[|&]', g["permission"]):
                if re.fullmatch(r'[a-z0-9_]+\.[a-z0-9_]+', c) and not c.startswith("self."):
                    seen[c].append(f"{p.relative_to(FE).as_posix()}:{g['line']}")
    for e in nav:
        for c in re.split(r'[|&]', e["permission"] or ""):
            if c and not c.startswith("self."):
                seen[c].append(f"components/nav-config.tsx ({e['id']})")
    for s in screens.values():
        for c in re.split(r'[|&]', s.get("page_permission") or ""):
            if c and not c.startswith("self.") and re.fullmatch(r'[a-z0-9_]+\.[a-z0-9_]+', c):
                seen[c].append(f"{s.get('page_file')} ({s['id']})")
    def grantable(c):
        """a code the seed can give a user: itself, its _all grant, or (scoped modules) an own_* alias"""
        if c in codes or f"{c}_all" in codes:
            return True
        m, a = c.split(".", 1)
        return m not in UNSCOPED and any(f"{m}.{a}_{x}" in codes for x in SCOPE_SUFFIX)

    for c, where in sorted(seen.items()):
        if not grantable(c):
            d["undefined_permission_codes"].append({"code": c, "used_at": sorted(set(where))[:6]})
    # 2. role definitions naming permission codes that do not exist (dropped silently by the seed)
    for r, v in roles.items():
        if v["undefined_perms"]:
            d["role_undefined_permissions"].append({"role": r, "codes": v["undefined_perms"]})
    # 3. nav vs page permission (role independent)
    for sid, s in screens.items():
        if s["kind"] == "workspace":
            if s["nav_permission"] and s["page_permission"] and s["nav_permission"] != s["page_permission"]:
                d["nav_page_permission_differ"].append({"screen": sid, "nav": s["nav_permission"], "page": s["page_permission"]})
            if s["nav_permission"] and not s["page_permission"] and s["page_file"] and not s["nav_permission"].startswith("self."):
                d["nav_gated_page_without_guard"].append({"screen": sid, "nav": s["nav_permission"], "file": s["page_file"]})
            if s["nav_permission"] and s["nav_permission"].startswith("self.") and not s["page_permission"]:
                d["self_screen_without_page_guard"].append({"screen": sid, "nav": s["nav_permission"], "file": s["page_file"],
                                                            "note": "route is reachable by URL for any logged-in staff persona; relies on API 403/empty state"})
            if not s["nav_permission"] and s["kind"] == "workspace":
                d["nav_without_permission"].append({"screen": sid, "page": s["page_permission"]})
        if s["kind"] == "tab" and not s["page_permission"]:
            d["tab_without_permission"].append({"screen": sid, "file": s["page_file"]})
    return d


def attach_subpages(screens, nav, unguarded):
    """Unguarded pages are attached to their nearest tab (route prefix of the tab's content page) or workspace."""
    tabroutes = {}
    for sid, s in screens.items():
        if s["kind"] == "tab" and s.get("page_file", "") and s["page_file"].startswith("app/dashboard") and s["page_file"].endswith("page.tsx"):
            tabroutes.setdefault("/" + s["page_file"][4:-9], []).append(sid)
    navr = {e["href"]: f"nav:{e['id']}" for e in nav if e["href"] != "/dashboard"}
    for s in screens.values():
        s["subpages"] = []
    orphan = []
    for u in unguarded:
        r = u["route"]
        cands = [k for k in tabroutes if r == k or r.startswith(k + "/")]
        tgt = None
        if cands:
            tgt = tabroutes[max(cands, key=len)][0]
        else:
            wc = [k for k in navr if r == k or r.startswith(k + "/")]
            if wc:
                tgt = navr[max(wc, key=len)]
        if tgt:
            screens[tgt]["subpages"].append({"route": r, "file": u["file"], "dynamic": u["dynamic"], "ui_guard": None})
        else:
            orphan.append(u)
    return orphan


# ====================================================================== generated route guards (frontend RouteGuard)
# standalone pages whose backend takes the plain right (require_permission: the code or its _all grant, never an _own_scope alias): the guard is exact
EXACT_PAGES = {"/dashboard/reports/finance", "/dashboard/reports/inventory", "/dashboard/reports/procurement", "/dashboard/reports/production",
               "/dashboard/reports/sales", "/dashboard/qms/calibration"}
GUARD_OVERRIDES = {"/dashboard/landed-cost/[id]": "procurement.view|finance.view", "/dashboard/procurement/orders/[id]": "procurement.view|finance.post",  # finance posts/approves these (RouteGuard regression check)
                   "/dashboard/field/supervisor": "field.supervise", "/dashboard/ess/admin": "hr.view", "/dashboard/ess/ai": "hr.view"}


def route_guards(screens):
    """pages without their own guard -> the permission of the tab / menu entry they belong to"""
    out = {}
    for sid, s in screens.items():
        if s["kind"] in ("tab", "workspace", "link"):
            parent = screens.get(s.get("parent") or "", {})
            perm = s.get("page_permission") or parent.get("page_permission") or s.get("nav_permission") or parent.get("nav_permission")
            for sp in s.get("subpages", []):
                if perm or sp["route"] in GUARD_OVERRIDES:
                    out[sp["route"]] = (GUARD_OVERRIDES.get(sp["route"], perm), bool(s.get("exact")) and sp["route"] not in GUARD_OVERRIDES)
            if s["kind"] in ("workspace", "link") and not s.get("page_permission") and s.get("nav_permission") and s["route"] != "/dashboard":
                out[s["route"]] = (s["nav_permission"], False)
    for sid, s in screens.items():   # pages with their own RequirePermission: the same right, but checked before the page loads its data
        if s["kind"] == "standalone" and s.get("page_permission") and s["route"] not in out:
            out[s["route"]] = (GUARD_OVERRIDES.get(s["route"], s["page_permission"]), s["route"] in EXACT_PAGES)
    return out


def write_route_guards(guards):
    lines = ["// GENERATED by backend/scripts/persona_matrix.py (M52.S02.T002) - do not edit; re-run the script after changing a tab permission.",
             "// [route pattern, permission, exact]: dashboard pages without their own RequirePermission take their tab's / menu entry's right.",
             "export const ROUTE_GUARDS: ReadonlyArray<readonly [string, string, boolean]> = ["]
    for r in sorted(guards):
        p, ex = guards[r]
        lines.append(f'  [{json.dumps(r)}, {json.dumps(p)}, {"true" if ex else "false"}],')
    lines.append("];")
    (FE / "lib" / "routeGuards.generated.ts").write_text(chr(10).join(lines) + chr(10), encoding="utf-8")


# ====================================================================== M40 cross-check
def m40_check(roles_nav):
    p = ROOT / "coordination" / "milestones" / "M40" / "role_menus" / "summary.json"
    data = json.loads(read(p))
    res = {}
    for role, groups in data.items():
        hist = sorted({i for g in groups for i in g["items"]})
        cur = sorted(roles_nav.get(role, []))
        res[role] = {"historical_only": [i for i in hist if i not in cur], "current_only": [i for i in cur if i not in hist]}
    return res


# ====================================================================== driver
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    roles, codes, scopes = load_roles()
    nav, screens, unguarded, redirected_pages, redirects, ws_routes = build_catalog()
    orphan = attach_subpages(screens, nav, unguarded)
    for s in screens.values():
        s["actions"] = [a for a in s.pop("_actions_raw", []) if (s["id"], a["file"]) not in NOT_RENDERED and (s["id"], a["file"], a["permission"]) not in NOT_RENDERED_PERM]
    guards = route_guards(screens)
    write_route_guards(guards)
    # features
    features = parse_features()
    fmap = map_features(screens, features, ws_routes)

    defects = defaultdict(list)
    sd = static_defects(nav, screens, unguarded, codes, roles)
    for k, v in sd.items():
        defects[k] = v
    # fixed by the generated RouteGuard table (frontend/src/components/RouteGuard.tsx)
    for k in ("nav_gated_page_without_guard", "self_screen_without_page_guard"):
        defects[k] = [i for i in defects[k] if screens[i["screen"]]["route"] not in guards]
    defects["unguarded_not_in_route_guard"] = [u for u in unguarded if u["route"] not in guards]

    # ---- staff personas ----
    personas = {}
    roles_nav = {}
    for rname, r in roles.items():
        flags = work_link_flags(r["perms"])
        p = Persona(f"S.{rname}", "staff_role", r["perms"], flags, rname)
        staff_rows(p, screens, defects)
        personas[p.pid] = p
        roles_nav[rname] = ["Dashboard", "Help Center"] + [x for x in p.expected_menu if x not in ("Dashboard", "Help Center")]
        p.flags = flags
        p.n_perms = len(r["perms"])
    # sidebar label equality with M40: M40 lists group items; compare
    m40 = m40_check({k: v for k, v in roles_nav.items()})

    # ---- external personas ----
    ext_personas = {}
    for ep in EXTERNAL_PERSONAS:
        perms = set()
        flags = {}
        if ep["staff"]:
            perms = {c for c in ep["staff"].get("perms", []) if c in codes}
            if not perms and (ep["login"] or {}).get("role") in roles:   # no own rights listed: seed_personas.py gives the login its role, so the role's rights apply
                perms = set(roles[ep["login"]["role"]]["perms"])
            flags = {k: True for k in ep["staff"].get("flags", [])}
            if "perms" in ep["staff"] and any(k.startswith("self.") for k in ep["staff"]["perms"]):
                pass
        p = Persona(ep["id"], "external", perms, flags, ep["key"])
        if ep["staff"] is not None:
            # staff shell rows (menu etc.), role-less or tiny permission list
            tmp = Persona(ep["id"], "external", perms, {**{"field_app": False, "my_hr": False, "my_jobs": False, "my_approvals": False}, **flags}, ep["key"])
            staff_rows(tmp, screens, defaultdict(list))
            p.rows = tmp.rows
            p.expected_menu = tmp.expected_menu
        ext_rows(p, ep, EXT_SCREENS)
        ext_personas[p.pid] = p

    nolabel = {}
    for pid, p in personas.items():
        for r in p.rows:
            if r["type"] == "action" and r.get("controls") and not any(c["hint"] or c.get("probe") for c in r["controls"]) and not r["permission"].startswith("expr:"):
                for c in r["controls"]:
                    nolabel[(c["file"], c["line"], r["permission"])] = 1
    defects["action_guards_without_label_or_testid"] = [{"file": f, "line": ln, "permission": pm_} for (f, ln, pm_) in sorted(nolabel)]
    # ---- RouteGuard regression check: who can no longer open a guarded sub-page, and did they legitimately need it? ----
    ug = {u["route"]: u for u in unguarded}
    hint_perms = defaultdict(list)
    for e in nav:
        for h in e["hints"]:
            if h.get("href"):
                hint_perms[h["href"]].append(h.get("permission") or e["permission"])
    rg_blocked, rg_suspect = Counter(), []
    for pid, p in personas.items():
        for route, (perm, exact) in guards.items():
            ok = has_exact(p.perms, perm) if exact else has_perm(p.perms, p.flags, perm)
            if ok:
                continue
            rg_blocked[pid] += 1
            own = [c for c in ug.get(route, {}).get("fn_guards", []) if has_perm(p.perms, p.flags, c)]
            hint = [h for h in hint_perms.get(route, []) if h and has_perm(p.perms, p.flags, h)]
            if own or hint:
                rg_suspect.append({"persona": pid, "route": route, "guard": perm, "role_holds_page_right": own, "role_holds_menu_hint_right": hint})
    defects["routeguard_regression_candidates"] = rg_suspect
    rg_summary = {"guarded_routes": len(guards), "personas": len(personas), "blocked_pairs": sum(rg_blocked.values()), "suspect_pairs": len(rg_suspect)}
    # ---- owner-only features ----
    reach = defaultdict(set)
    for pid, p in personas.items():
        allowed_screens = {r["screen"] for r in p.rows if r["expect"] == "ALLOW" and r["type"] in ("route", "action")}
        for fid, hits in fmap.items():
            if any(sid in allowed_screens for sid in hits):
                reach[fid].add(pid[2:])
    owner_only = {fid: sorted(v) for fid, v in reach.items() if len(v) <= 1}
    no_screen = {f: FEATURE_MANUAL_MAP[f] for f in features if isinstance(FEATURE_MANUAL_MAP.get(f), str)}
    unmapped = sorted(f for f in features if not fmap.get(f) and f not in no_screen)
    feature_roles = {fid: sorted(v) for fid, v in reach.items()}

    # ---- totals ----
    def tally(pmap):
        by = Counter(); cs = Counter(); rows = 0
        for p in pmap.values():
            for r in p.rows:
                rows += 1; by[r["expect"]] += 1
                for st in r["cells"].values():
                    cs[st] += 1
        return rows, by, cs
    s_rows, s_by, s_cells = tally(personas)
    e_rows, e_by, e_cells = tally(ext_personas)

    # ---- JSON out ----
    cat = {sid: {k: v for k, v in s.items()} for sid, s in screens.items()}
    out = {
        "meta": {"generated_by": "backend/scripts/persona_matrix.py", "task": "M52.S02.T002",
                 "viewports": VIEWPORTS, "locales": LOCALES, "cell_keys": CELL_KEYS, "cell_statuses": STATUSES,
                 "expect_values": {"ALLOW": "persona must reach / perform it", "DENY": "persona must be refused (route denied, tab absent or control hidden)",
                                   "CHECK": "permission is a runtime expression; resolve by reading the file:line", "NOT_APPLICABLE": "status is preset with the reason"},
                 "cell_checklists": CHECKLISTS,
                 "assumptions": [
                     "Staff-role personas are unlinked logins: no Employee, SalesRep, driver or technician record, so self.my_hr is false and self.field_app / self.my_jobs follow permissions only. Linked variants are the external personas.",
                     "All modules are enabled for the tenant (the sidebar's module-registry visibility layer is not modelled).",
                     "Expected access = frontend nav/page/tab permissions evaluated with the AuthContext.hasPermission rules (module.action_all and own_* scoped aliases; UNSCOPED_MODULES; exact tabs).",
                     "Pages without a UI guard are attached to their nearest tab/workspace as subpages; their expectation is the parent's. They are listed as defect candidates.",
                     "A row's cells are the viewport x locale combinations; the checklist for what a cell must prove is in cell_checklists."],
                 "totals": {"staff_personas": len(personas), "external_personas": len(ext_personas), "screens": len(screens),
                            "staff_rows": s_rows, "external_rows": e_rows, "staff_cells": sum(s_cells.values()), "external_cells": sum(e_cells.values()),
                            "total_cells": sum(s_cells.values()) + sum(e_cells.values()),
                            "staff_rows_by_expect": dict(s_by), "external_rows_by_expect": dict(e_by),
                            "staff_cells_by_status": dict(s_cells), "external_cells_by_status": dict(e_cells),
                            "applicable_cells": sum(v for k, v in (s_cells + e_cells).items() if k != "NOT_APPLICABLE")}},
        "screens": cat,
        "personas": {pid: {"kind": p.kind, "label": p.label, "permission_count": len(p.perms), "flags": p.flags,
                           "expected_menu": getattr(p, "expected_menu", []), "rows": p.rows} for pid, p in {**personas, **ext_personas}.items()},
        "external_persona_defs": EXTERNAL_PERSONAS,
        "features": {fid: {"title": f["title"], "status": f["status"], "screens": fmap.get(fid, {})} for fid, f in features.items()},
        "feature_roles": feature_roles, "features_unmapped": unmapped, "features_reachable_by_at_most_one_role": owner_only,
        "features_not_screen_bound": no_screen,
        "inventory_reconciliation": INVENTORY_RECONCILIATION,
        "defect_candidates": {k: v for k, v in defects.items()},
        "unguarded_pages": unguarded, "orphan_unguarded_pages": orphan,
        "m40_menu_diff": m40,
        "routeguard_regression": rg_summary,
    }
    (OUT / "matrix.json").write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    write_md(out, personas, ext_personas, defects, unguarded, orphan, m40, owner_only, unmapped, features, fmap, redirected_pages)
    hist_order = list(json.loads(read(ROOT / "coordination" / "milestones" / "M40" / "role_menus" / "summary.json")).keys())
    write_inventory(roles, personas, m40, hist_order, {r: personas[f"S.{r}"].flags for r in roles})
    print(json.dumps(out["meta"]["totals"], indent=1))
    print({k: len(v) for k, v in defects.items()}, "unmapped features", len(unmapped), "owner_only", len(owner_only))


def write_md(out, personas, ext_personas, defects, unguarded, orphan, m40, owner_only, unmapped, features, fmap, redirected_pages):
    t = out["meta"]["totals"]
    L = []
    L.append("# M52 role x screen x action x viewport x locale matrix\n")
    L.append("Generated by `backend/scripts/persona_matrix.py` (task M52.S02.T002). Machine-readable twin: `matrix.json`. "
             "Re-run the script after any permission, nav or page change; it overwrites both files.\n")
    L.append("## How to drive a walkthrough from `matrix.json`\n")
    L.append("- `personas.<id>.rows[]`: one row per (screen or action). `expect` is ALLOW, DENY, CHECK or NOT_APPLICABLE; `reason` says why.\n"
             "- Every row has six `cells` (`desktop.en`, `desktop.sw`, `desktop.tr`, `mobile.en`, `mobile.sw`, `mobile.tr`), each starting at `PENDING`. Set a cell to `PASS`, `FAIL` or `BLOCKED`; NOT_APPLICABLE cells are preset.\n"
             "- Viewports: desktop (>=1280 px) and phone 390x844 (emulated). Locales: en, sw, tr. What a cell must prove is in `meta.cell_checklists` (route, denied, action, action_denied, global).\n"
             "- `screens.<id>` carries the route, tab key, permission, source file, the controls (`actions`), the unguarded `subpages` to walk, and the mapped M43-M52 `features`.\n"
             "- Staff personas are `S.<role>`; external/operational personas are `M52.S02.T045.Pnn`.\n"
             "- Denied rows are not a sample: every workspace, standalone route and hidden tab the persona lacks is listed.\n")
    L.append("## Totals\n")
    L.append("| Item | Count |\n|---|---|")
    for k in ("staff_personas", "external_personas", "screens", "staff_rows", "external_rows", "staff_cells", "external_cells", "total_cells", "applicable_cells"):
        L.append(f"| {k} | {t[k]} |")
    L.append(f"| staff rows by expectation | {t['staff_rows_by_expect']} |")
    L.append(f"| external rows by expectation | {t['external_rows_by_expect']} |")
    L.append(f"| staff cells by status | {t['staff_cells_by_status']} |")
    L.append(f"| external cells by status | {t['external_cells_by_status']} |\n")
    L.append("## Per-persona row and cell counts (staff roles)\n")
    L.append("| Persona | Permissions | ALLOW rows | DENY rows | Other | Cells | Sidebar entries |\n|---|---|---|---|---|---|---|")
    for pid, p in personas.items():
        c = Counter(r["expect"] for r in p.rows)
        L.append(f"| {p.label} | {len(p.perms)} | {c['ALLOW']} | {c['DENY']} | {c['CHECK'] + c['NOT_APPLICABLE']} | {len(p.rows) * 6} | {len(p.expected_menu)} |")
    L.append("\n## Per-persona row counts (external and operational)\n")
    L.append("| Id | Persona | Realm | ALLOW | DENY | Cells |\n|---|---|---|---|---|---|")
    for pid, p in ext_personas.items():
        c = Counter(r["expect"] for r in p.rows)
        L.append(f"| {pid} | {p.label} | {next(e['realm'] for e in EXTERNAL_PERSONAS if e['id'] == pid)} | {c['ALLOW']} | {c['DENY']} | {len(p.rows) * 6} |")
    # sidebar per role
    L.append("\n## Expected sidebar per staff role\n")
    for pid, p in personas.items():
        L.append(f"- **{p.label}** ({len(p.expected_menu)}): " + ", ".join(p.expected_menu))
    # defects
    L.append("\n## Defect candidates (not fixed; owner to triage at the gate)\n")
    n = 0
    def sect(title, items, fmt, limit=60):
        nonlocal n
        L.append(f"\n### {title} ({len(items)})\n")
        if not items:
            L.append("None.")
            return
        n += 1
        for it in items[:limit]:
            L.append("- " + fmt(it))
        if len(items) > limit:
            L.append(f"- ... {len(items) - limit} more in `matrix.json` (defect_candidates).")
    nu = defects.get("nav_unopenable", [])
    sect("DC-1 Menu item the role sees but cannot open (nav permission passes, page permission fails)", nu,
         lambda i: f"`{i['persona']}` sees `{i['screen']}` (nav `{i['nav']}`) but the page needs `{i['page']}`")
    ph = defects.get("page_open_menu_hidden", [])
    sect("DC-2 Page opens by URL although the menu hides it (page permission weaker than nav permission)", ph,
         lambda i: f"`{i['persona']}` has no menu entry for `{i['screen']}` (nav `{i['nav']}`) but page guard `{i['page']}` passes")
    sect("DC-3 Tab visible but its content page refuses (tab permission passes, inner RequirePermission fails)", defects.get("tab_visible_content_denied", []),
         lambda i: f"`{i['persona']}` `{i['screen']}` tab `{i['tab']}` / inner `{i['inner_gate']}`")
    sect("DC-4 Permission codes used by the frontend that the seed does not define (only a superuser can pass)", defects.get("undefined_permission_codes", []),
         lambda i: f"`{i['code']}` at {', '.join(i['used_at'][:3])}")
    sect("DC-5 Roles that name permission codes which do not exist (silently dropped at seed)", defects.get("role_undefined_permissions", []),
         lambda i: f"`{i['role']}`: {', '.join(i['codes'][:12])}")
    sect("DC-6 Nav permission differs from the workspace page permission", defects.get("nav_page_permission_differ", []),
         lambda i: f"`{i['screen']}` nav `{i['nav']}` vs page `{i['page']}`")
    sect("DC-7 Nav-gated workspace page without any UI guard (direct URL renders the shell)", defects.get("nav_gated_page_without_guard", []),
         lambda i: f"`{i['screen']}` nav `{i['nav']}` file `{i['file']}`")
    sect("DC-8 Self-service screens (self.*) without a page guard", defects.get("self_screen_without_page_guard", []),
         lambda i: f"`{i['screen']}` (`{i['nav']}`) `{i['file']}`")
    sect("DC-9 Workspace tabs without a permission (visible to anyone who opens the workspace)", defects.get("tab_without_permission", []),
         lambda i: f"`{i['screen']}` `{i['file']}`")
    wv = defects.get("workspace_without_visible_tab", [])
    agg = defaultdict(list)
    for i in wv:
        agg[i["screen"]].append(i["persona"][2:])
    sect("DC-12 Menu entry opens a workspace with no visible tab (empty page)", list(agg.items()),
         lambda i: f"`{i[0]}` for {len(i[1])} roles: {', '.join(i[1])}")
    L.append(f"\n### DC-10 Pages with no UI guard that real users can open by URL ({len(unguarded)})\n")
    L.append("These `page.tsx` files are not redirected by middleware, are not guarded by RequirePermission, and are attached as `subpages` of their tab or workspace in `matrix.json` (`unguarded_pages`). The backend still enforces; the defect is the missing UI denial. Per parent screen:\n")
    byp = Counter()
    for sid, s in out["screens"].items():
        if s.get("subpages"):
            byp[sid] = len(s["subpages"])
    for sid, c in byp.most_common(60):
        L.append(f"- `{sid}` ({out['screens'][sid]['page_permission'] or out['screens'][sid]['nav_permission']}): {c}")
    L.append(f"\nOrphans (no parent screen): {len(orphan)}.")
    nl = defects.get("action_guards_without_label_or_testid", [])
    L.append(f"\n### Action guards with neither a label nor a data-testid next to them ({len(nl)})\n")
    L.append("These permission checks compute a flag (`const canX = ...`) or gate an unlabeled control, so the button driver cannot find the control. Add a stable `data-testid` to the controls they gate; the driver then uses `testid:<id>` hints automatically.")
    for i in nl:
        L.append(f"- `{i['file']}:{i['line']}` `{i['permission']}`")
    rgs = out["routeguard_regression"]
    L.append(f"\n### RouteGuard regression check ({rgs['guarded_routes']} guarded routes x {rgs['personas']} staff roles)\n")
    L.append(f"{rgs['blocked_pairs']} (role, route) pairs are refused by the guard: roles that cannot see the parent tab, which before the guard "
             f"reached the page only by typing the URL. Pairs where the role holds a right the page itself checks, or the menu's own search hint grants it: **{rgs['suspect_pairs']}**.")
    for i in defects.get("routeguard_regression_candidates", [])[:40]:
        L.append(f"- `{i['persona']}` {i['route']} (guard `{i['guard']}`) holds page right {i['role_holds_page_right']} / hint right {i['role_holds_menu_hint_right']}")
    L.append(f"\n### DC-11 M43-M52 features whose mapped screens are reachable by at most one staff role ({len(owner_only)})\n")
    for fid, rl in list(owner_only.items())[:80]:
        L.append(f"- `{fid}` {features[fid]['title'][:80]} -> {rl or 'no role'}")
    L.append(f"\n### Features with no mapped screen ({len(unmapped)} of {len(features)})\n")
    L.append("Backend-only, test-only or documentation tasks, plus rows whose text names no route or tab label. They are mapped by hand in `FEATURE_MANUAL_MAP` (persona_matrix.py); what remains unmapped is in `matrix.json` (`features_unmapped`).")
    nsb = out.get("features_not_screen_bound", {})
    if nsb:
        L.append(f"\n### Features that are not bound to a screen, by design ({len(nsb)})\n")
        for fid, why in nsb.items():
            L.append(f"- `{fid}`: {why}")
    rc = out.get("inventory_reconciliation", {})
    if rc:
        L.append(f"\n### Inventory reconciliation: {rc['inventory_identities']} identities in M48/PERSONA_INVENTORY.md vs {rc['matrix_personas']} matrix personas\n")
        L.append(rc["explanation"])
        for k, v in rc["folded"].items():
            L.append(f"- {k}: covered by {v}")
    ng = sum(1 for p_ in personas.values() for r_ in p_.rows if r_["type"] == "action" and any(c.get("probe") for c in r_.get("controls", [])))
    L.append(f"\n### Data-gate action rows asserted through the API ({ng})\n")
    L.append("Guards that gate a data fetch (no control to hide) carry `controls[].probe`: the driver asserts GET <probe> answers 2xx with the right and 401/403 without it. See `DATA_GATES` in persona_matrix.py.")
    L.append("\n## Cross-check against the M40 sidebar sweep\n")
    diffs = {r: v for r, v in m40.items() if v["historical_only"] or v["current_only"]}
    L.append(f"{len(m40) - len(diffs)} of {len(m40)} roles show exactly the M40 sidebar. Differences (M40 only / current only):\n")
    for r, v in diffs.items():
        L.append(f"- `{r}`: M40 only {v['historical_only']}; current only {v['current_only']}")
    L.append("\n## Notes\n- Static analysis cannot see runtime-only gates (feature flags, tenant module registry, backend row-level scopes); those are checked in the walkthrough.\n"
             "- `CHECK` rows have a permission expression instead of a literal; read the file:line in `controls`.\n")
    (OUT / "MATRIX.md").write_text("\n".join(L) + "\n", encoding="utf-8")


# ====================================================================== role inventory (T001)
M48_REFS = {  # persona key -> identity ids of coordination/milestones/M48/PERSONA_INVENTORY.md
    "field_rep_foot": ["F01"], "field_moto_rider": ["F02"], "field_van_seller": ["F03"], "delivery_driver": ["F04"], "fleet_driver": ["F05"],
    "collector": ["F06"], "merchandiser": ["F09"], "till_cashier": ["F13"], "ess_employee": ["F14"], "impersonating_admin": ["X01"],
    "sso_user": ["X02"], "api_client_pat": ["X03"], "mcp_client": ["X04"], "company_member_admin": ["X05"], "company_member_user": ["X05"],
    "company_member_viewer": ["X05"], "addin_user": ["X08"], "shop_signup_applicant": ["P13"],
    "portal_customer_owner": ["P01", "P07"], "portal_customer_finance": ["P02"], "portal_customer_buyer": ["P03"], "portal_customer_logistics": ["P04"],
    "portal_customer_viewer": ["P05"], "portal_customer_custom": ["P06"], "portal_distributor_buyer": ["P08"], "portal_key_account_buyer": ["P09"],
    "portal_retailer_buyer": ["P10"], "portal_institutional_buyer": ["P11"], "portal_mixed_buyer": ["P12"],
    "supplier_owner": ["U01"], "supplier_sales": ["U02"], "supplier_logistics": ["U03"], "supplier_finance": ["U04"], "supplier_quality": ["U05"],
    "supplier_viewer": ["U06"], "supplier_custom": ["U07"],
    "website_visitor": ["V01"], "known_web_identity": ["V02"], "chat_visitor": ["V03"], "lead_form_submitter": ["V04"], "cms_reader_member": ["V05"],
    "kb_reader": ["V06"], "document_signer": ["V07"], "deal_plan_buyer": ["V08"], "payer": ["V09"], "survey_respondent": ["V10"],
    "booking_guest": ["V11"], "email_recipient": ["V12"], "pack_qr_consumer": ["V13"]}
M48_COVERED_BY_ROLE = {"F07": ("field_auditor", "field.audit"), "F08": ("field_supervisor", "field.supervise"), "F10": ("maintenance_technician", "work orders by user id"),
                       "F11": ("shop_floor_operator", "line-scoped operator session"), "F12": ("warehouse_picker", "inventory.dispatch_all"),
                       "X06": ("shop_floor_operator", "production_line scope (4 residual M39 findings)"),
                       "X07": (None, "approver in My Approvals: any role with a decide right; flag my_approvals per role is in role_inventory.json")}
for _p in EXTERNAL_PERSONAS:
    _p["m48_refs"] = M48_REFS.get(_p["key"], [])
# collectors: auth._work_links counts an open assigned dunning case since M52.S02.T002 (the Field App menu entry exists)


def write_inventory(roles, personas, m40, hist_order, flags_by_role):
    scope_variants = {}
    for r, v in roles.items():
        sc = sorted({s for p in v["perms"] for s in SCOPE_SUFFIX if p.endswith("_" + s)})
        if sc and v["perms"] and r not in ("owner",):
            scope_variants[r] = sc
    staff = []
    for i, name in enumerate(hist_order, 1):
        cur = name in roles
        r = roles.get(name)
        staff.append({"historical_index": i, "role": name, "current": cur, "reconciliation": "UNCHANGED" if cur else "MISSING",
                      "reason": "same name and same position in ROLE_DEFINITIONS (backend/app/db/seed.py) and M40 summary.json" if cur else "not in ROLE_DEFINITIONS",
                      "task": f"M52.S02.T{2 + i:03d}", "persona_id": f"S.{name}", "username": f"m52_{name}", "email": f"{name}@povu-demo.example.com",
                      "description": r["description"] if r else None, "permission_count": len(r["perms"]) if r else 0,
                      "feature_flags_unlinked": flags_by_role.get(name), "needs_2fa": bool(r) and (needs_two_fa(r["perms"]) or name in ("owner", "admin")),
                      "scope_variants": scope_variants.get(name, []), "sidebar_entries": len(personas[f"S.{name}"].expected_menu) if cur else 0,
                      "menu_drift_since_M40": m40.get(name)})
    new_roles = [r for r in roles if r not in hist_order]
    ext = [{k: p[k] for k in ("id", "key", "name", "realm", "group", "username", "email", "login", "caps", "m48_refs", "covered_by", "dedupe_evidence", "notes", "evidence")}
           for p in EXTERNAL_PERSONAS]
    inv = {
        "generated_by": "backend/scripts/persona_matrix.py",
        "summary": {"current_staff_roles": len(roles), "historical_staff_roles": len(hist_order), "unchanged": sum(1 for s in staff if s["current"]),
                    "renamed": 0, "merged": 0, "missing": sum(1 for s in staff if not s["current"]), "new_since_M40": new_roles,
                    "external_and_operational_personas": len(EXTERNAL_PERSONAS),
                    "external_with_individual_login_seeded": sum(1 for p in EXTERNAL_PERSONAS if p["login"]["kind"] not in ("anonymous", "walkthrough_fixture")),
                    "external_walkthrough_fixture_only": sum(1 for p in EXTERNAL_PERSONAS if p["login"]["kind"] in ("anonymous", "walkthrough_fixture")),
                    "roles_with_scope_variants": len(scope_variants)},
        "sources": ["backend/app/db/seed.py ROLE_DEFINITIONS (42) and PERMISSIONS + MODULE_DEFINITIONS (483 codes)",
                    "coordination/milestones/M40/role_menus/summary.json (42 historical roles)",
                    "seeded test DB m52_persona_x (clone of m51_tmpl, head 20261201_0081, seed_admin run): 42 system roles, 483 permissions, per-role permission counts identical to ROLE_DEFINITIONS",
                    "frontend/src/components/nav-config.tsx, frontend/src/context/AuthContext.tsx, backend/app/api/v1/endpoints/auth.py:_work_links",
                    "coordination/milestones/M48/PERSONA_INVENTORY.md (50 identities outside the 42 + 5 partial variants)"],
        "reconciliation_notes": ["No role was renamed, merged or removed since the 42 were recorded: names and order are identical.",
                                 "No new seeded role exists; the 42 are the complete current set. The inventory is not capped at 42: the 49 external personas below are additional.",
                                 "Sidebar drift since the M40 sweep is additive only (My Approvals M40.S02.T001, Helpdesk, HR for admin after hr.cards_manage); no M40 menu entry disappeared.",
                                 "Custom roles named m52_persona_<key> are created by seed_personas.py for the personas that need a few explicit rights (POS cashier, impersonating admin, API client, company members, add-in user); they are fixtures, not product roles."],
        "staff_roles": staff,
        "scope_variants": {r: {"scope_types": v, "fixture": "user-level AccessScope created by seed_personas.py" if r in ("regional_sales_manager", "scoped_finance_manager", "scoped_hr_manager", "shop_floor_operator", "warehouse_manager", "warehouse_operator", "warehouse_picker") else "none seeded (own_* grant without a seeded scope row: denies by default)"}
                           for r, v in scope_variants.items()},
        "field_app_variants": {"decided_by": "backend/app/api/v1/endpoints/field_app.py:/field/me (rep, van, is_driver, is_collector, can_audit, can_supervise)",
                               "tabs": {"route": "linked active SalesRep (moto label when MOTORBIKE)", "collect": "open dunning case assigned to the user",
                                        "trips": "DeliveryTrip.driver_user_id within the last day", "audits": "field.audit", "supervisor": "field.supervise"}},
        "m48_identities_covered_by_staff_role_tasks": {k: {"role": v[0], "task": f"M52.S02.T{2 + hist_order.index(v[0]) + 1:03d}" if v[0] else None, "how": v[1]} for k, v in M48_COVERED_BY_ROLE.items()},
        "external_personas_T045": ext,
        "external_persona_count_by_group": dict(Counter(p["group"] for p in EXTERNAL_PERSONAS)),
    }
    (OUT / "role_inventory.json").write_text(json.dumps(inv, indent=1, ensure_ascii=False), encoding="utf-8")
    # ---- markdown
    L = ["# M52 role and persona inventory (T001)\n",
         "Generated by `backend/scripts/persona_matrix.py`; the same data is in `role_inventory.json`. Matrix: `MATRIX.md` / `matrix.json`. Seed: `backend/scripts/seed_personas.py`.\n",
         "## Counts\n", "| Item | Count |", "|---|---|",
         f"| Current seeded staff roles | {len(roles)} |", f"| Historical staff roles (M40) | {len(hist_order)} |",
         f"| Reconciled unchanged | {inv['summary']['unchanged']} |", "| Renamed / merged / missing | 0 / 0 / 0 |",
         f"| New seeded roles since M40 | {len(new_roles)} |", f"| External and operational personas (proposed T045.Pnn) | {len(EXTERNAL_PERSONAS)} |",
         f"| of which with a seeded login | {inv['summary']['external_with_individual_login_seeded']} |",
         f"| of which walkthrough-created (token, anonymous or simulator) | {inv['summary']['external_walkthrough_fixture_only']} |",
         f"| Staff roles with scope variants | {len(scope_variants)} |\n",
         "## Reconciliation of the 42 historical roles\n"]
    L += ["- " + n for n in inv["reconciliation_notes"]]
    L += ["", "| # | Role | Task | Result | Perms | 2FA | Scope variants | Sidebar | Menu drift since M40 |", "|---|---|---|---|---|---|---|---|---|"]
    for s in staff:
        d = s["menu_drift_since_M40"] or {}
        drift = "added: " + ", ".join(d.get("current_only", [])) if d.get("current_only") else "none"
        L.append(f"| {s['historical_index']} | `{s['role']}` | {s['task']} | {s['reconciliation']} | {s['permission_count']} | {'yes' if s['needs_2fa'] else 'no'} | {', '.join(s['scope_variants']) or '-'} | {s['sidebar_entries']} | {drift} |")
    L.append("\nAccounts: `m52_<role>` / `<role>@povu-demo.example.com`; password from `M52_PERSONA_PASSWORD`; 2FA seed from `M52_PERSONA_TOTP_SEED` (owner, admin and every role with a finance permission).\n")
    L.append("## M48 identities that are the same as a staff role (covered by T003-T044)\n")
    for k, v in inv["m48_identities_covered_by_staff_role_tasks"].items():
        L.append(f"- {k}: {('`' + v['role'] + '` (' + v['task'] + ')') if v['role'] else 'cross-role'}; {v['how']}")
    L.append("\n## Field app variants\n")
    for k, v in inv["field_app_variants"]["tabs"].items():
        L.append(f"- `{k}`: {v}")
    L.append("\n## External and operational personas (proposed subtasks of M52.S02.T045)\n")
    L.append("Each row is a stable subtask id; each has its own login (or, for public personas, its own token/link) and its own click log at the gate.\n")
    L.append("| Id | Persona | Realm | Login | M48 ref | Seeded | Dedupe evidence / notes |\n|---|---|---|---|---|---|---|")
    for p in EXTERNAL_PERSONAS:
        seeded = "yes" if p["login"]["kind"] not in ("anonymous", "walkthrough_fixture") else "walkthrough"
        note = (p["dedupe_evidence"] or p["notes"] or "").replace("|", "/")
        L.append(f"| {p['id']} | {p['name']} (`{p['username']}`) | {p['realm']} | {p['login']['kind']} | {', '.join(p['m48_refs']) or '-'} | {seeded} | {note[:260]} |")
    L.append("\nDeduplication rule used: two personas are merged only with evidence of identical rights and screens. Four are flagged with evidence "
             "(CUSTOM portal user = VIEWER, CUSTOM supplier user = VIEWER, merchandiser = rep on foot, fleet driver = delivery driver) but keep their own "
             "login and a separate click log, so the claim is proven rather than assumed. No persona was dropped.\n")
    L.append("## Not personas\n- CRM buying-committee roles and chat-channel member roles are data labels, not logins.\n"
             "- Machine callers (M-Pesa callback, Pesapal IPN, social webhooks, public data-sync, messaging key) belong to the security matrix.\n")
    L.append("## Decisions for the owner\n- POS cashier and merchandiser have no seeded role (least-privilege custom role or foot rep used); decide whether product roles must exist.\n"
             "- (fixed in M52.S02.T002) a collector with an open dunning case now gets the Field App menu entry.\n")
    (OUT / "ROLE_INVENTORY.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
