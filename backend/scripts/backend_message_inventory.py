"""M52 gate R-A4: inventory of every literal text a backend refusal can show in the UI.

Collected from `backend/app` with the AST (nothing is imported or run):
  * HTTPException(detail=...) / positional detail: a literal, an f-string, a dict `message`, a same-module constant,
    both branches of `a if c else b`, and `"prefix: " + x` (prefix only);
  * forbidden_detail(...) calls;
  * the first argument of `raise <Something>Error/Exception(...)` (services turn these into 4xx via str(exc)).
An f-string becomes a PATTERN key: `Cannot process payroll for {employee_name}. Missing: {missing}.`
The frontend (`txApi`, frontend/src/lib/i18n/core.ts) matches pattern keys at run time and refills the placeholders.

CLI: `python backend/scripts/backend_message_inventory.py` prints counts; `--missing` lists keys absent from the catalogue.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
CATALOG = ROOT / "frontend" / "src" / "lib" / "i18n" / "messages" / "backend_messages.json"
_SKIP_NAMES = {"float", "int", "str", "join", "value", "name", "len", "sorted", "round", "get", "format", "upper", "lower", "title", "strip"}


def _placeholder(expr: ast.AST, used: set[str]) -> str:
    ids = [i for i in re.findall(r"[A-Za-z_]\w*", ast.unparse(expr)) if i not in _SKIP_NAMES] or re.findall(r"[A-Za-z_]\w*", ast.unparse(expr)) or ["value"]
    base = ids[-1]
    name, n = base, 2
    while name in used:
        name, n = f"{base}_{n}", n + 1
    used.add(name)
    return name


def _joined(node: ast.JoinedStr) -> str:
    used: set[str] = set()
    out = []
    for v in node.values:
        out.append(v.value if isinstance(v, ast.Constant) else "{" + _placeholder(v.value, used) + "}")
    return "".join(out)


def _consts(tree: ast.Module) -> dict[str, str]:
    found: dict[str, str] = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            v = n.value
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                found[n.targets[0].id] = v.value
            elif isinstance(v, ast.JoinedStr):
                found[n.targets[0].id] = _joined(v)
    return found


def _texts(node: ast.AST, consts: dict[str, str]) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [_joined(node)]
    if isinstance(node, ast.Name) and node.id in consts:
        return [consts[node.id]]
    if isinstance(node, ast.IfExp):
        return _texts(node.body, consts) + _texts(node.orelse, consts)
    if isinstance(node, ast.Dict):
        out: list[str] = []
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and k.value in ("message", "detail"):
                out += _texts(v, consts)
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
        return [node.left.value + "{details}"]          # "Choose an account before approving: " + "; ".join(gaps)
    return []


def inventory() -> dict[str, list[str]]:
    """key -> ["relative/path.py:line", ...]"""
    keys: dict[str, list[str]] = {}
    for path in sorted(APP.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf8"))
        except SyntaxError:
            continue
        consts = _consts(tree)
        rel = path.relative_to(ROOT).as_posix()

        def add(node: ast.AST, line: int):
            for t in _texts(node, consts):
                if t.strip():
                    keys.setdefault(t, []).append(f"{rel}:{line}")

        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                fn = ast.unparse(n.func).split(".")[-1]
                if fn == "HTTPException":
                    for kw in n.keywords:
                        if kw.arg == "detail":
                            add(kw.value, n.lineno)
                    if len(n.args) >= 2:
                        add(n.args[1], n.lineno)
                elif fn == "forbidden_detail" and n.args:
                    add(n.args[0], n.lineno)
            elif isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call) and n.exc.args:
                fn = ast.unparse(n.exc.func).split(".")[-1]
                if fn != "HTTPException" and fn.endswith(("Error", "Exception")):
                    add(n.exc.args[0], n.lineno)
    return keys


def catalog() -> dict[str, dict[str, str]]:
    return json.loads(CATALOG.read_text(encoding="utf8"))


if __name__ == "__main__":
    inv = inventory()
    cat = catalog()["en"]
    missing = [k for k in inv if k not in cat]
    print(json.dumps({"keys": len(inv), "patterns": sum(1 for k in inv if re.search(r"\{\w+\}", k)), "missing": len(missing), "catalog": len(cat)}))
    if "--missing" in sys.argv:
        print(json.dumps(missing, indent=1, ensure_ascii=False))
