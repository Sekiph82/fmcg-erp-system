"""Developer API key scopes (M60 INT-035).

Legacy scopes: read (every GET), write (every method), admin (alone, never honoured over Bearer).
Module scopes: "<module>:<action>" with action read | write | * | a named action, e.g. inventory:read, sales_orders:write,
ecosystem:commands.
  * module = the first path segment after /api/v1 (hyphens as underscores), or the first two joined (/sales/orders = sales_orders),
    or an alias (/sync, /identity and /ecosystem-proposals are the "ecosystem" module).
  * module:read allows GET/HEAD/OPTIONS there; module:write allows every method there (and implies read);
    module:<action> allows the unsafe methods on paths containing that action segment (commands -> POST /sync/commands);
    module:* allows everything in the module.
  * A key with the legacy read scope can still read everything; a key with only module scopes can reach only those modules.
Old keys (read, write, read,write, admin) behave exactly as before."""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Set, Tuple

LEGACY_SCOPES = ("read", "write", "admin")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
API_PREFIX = "/api/v1/"
ALIASES = {"sync": "ecosystem", "identity": "ecosystem", "ecosystem_proposals": "ecosystem", "ecosystem_imports": "ecosystem"}
_SCOPE_RE = re.compile(r"^([a-z][a-z0-9_]{1,60}):(read|write|\*|[a-z][a-z_]{1,40})$")


def _seg(value: str) -> str:
    return value.strip("/").replace("-", "_").lower()


def known_modules() -> Set[str]:
    from app.core.module_registry import ENDPOINT_ROUTE_DEFINITIONS, MODULE_DEFINITIONS
    mods = {_seg(d.route_prefix.split("/")[1]) for d in (*MODULE_DEFINITIONS, *ENDPOINT_ROUTE_DEFINITIONS) if d.route_prefix.count("/") >= 1}
    return {m for m in mods if m} | set(ALIASES.values())


def request_modules(path: str) -> Tuple[Set[str], List[str]]:
    """(module names this path can be scoped as, its path segments)."""
    rest = path[len(API_PREFIX):] if path.startswith(API_PREFIX) else path.lstrip("/")
    segs = [s for s in rest.split("/") if s]
    if not segs:
        return set(), []
    first = _seg(segs[0])
    mods = {first, ALIASES.get(first, first)}
    if len(segs) > 1 and not re.fullmatch(r"[0-9a-fA-F-]{8,}", segs[1]):
        second = _seg(f"{segs[0]}_{segs[1]}")
        mods.add(second)
    return mods, [s.lower() for s in segs[1:]]


def canonicalize(value: str) -> str:
    """Validate and normalise a comma separated scope list; raises ValueError."""
    parts = [item.strip().lower() for item in value.split(",")]
    if not parts or any(not item for item in parts):
        raise ValueError("Scopes must be a comma-separated list of read, write, admin or module:action scopes.")
    if len(parts) != len(set(parts)):
        raise ValueError("Scopes must not contain duplicates.")
    modules = known_modules()
    unknown = []
    for p in parts:
        if p in LEGACY_SCOPES:
            continue
        m = _SCOPE_RE.match(p)
        if not m or not (m.group(1) in modules or any(m.group(1).startswith(x + "_") for x in modules)):
            unknown.append(p)
    if unknown:
        raise ValueError(f"Unsupported API key scope: {', '.join(sorted(unknown))}.")
    if "admin" in parts:
        if len(parts) != 1:
            raise ValueError("The admin API key scope must be used alone.")
        return "admin"
    legacy = [s for s in LEGACY_SCOPES if s in parts]
    return ",".join(legacy + sorted(p for p in parts if p not in LEGACY_SCOPES))


def fine_scopes(scopes: Iterable[str]) -> Set[str]:
    return {s for s in scopes if ":" in s}


def has_write_power(scopes: Iterable[str]) -> bool:
    s = set(scopes)
    return "write" in s or any(x.split(":", 1)[1] != "read" for x in fine_scopes(s))


def allows(scopes: Iterable[str], method: str, path: str) -> Tuple[bool, Optional[str]]:
    """Whether a key with these scopes may make this request; (False, "module:action") names what it would need."""
    s = set(scopes)
    mods, tail = request_modules(path)
    safe = method.upper() in SAFE_METHODS
    need = f"{sorted(mods)[0] if mods else '?'}:{'read' if safe else 'write'}"
    if "write" in s or (safe and "read" in s):
        return True, None
    for f in fine_scopes(s):
        mod, action = f.split(":", 1)
        if mod not in mods:
            continue
        if action in ("*", "write") or (safe and action == "read"):
            return True, None
        if not safe and action in tail:
            return True, None
    return False, need


def catalog() -> dict:
    mods = sorted(known_modules())
    return {"legacy": list(LEGACY_SCOPES), "actions": ["read", "write", "*"], "modules": mods,
            "examples": ["inventory:read", "sales_orders:write", "ecosystem:commands"]}
