"""M52.S01.T017: SQL text built from variables (f-string, .format(), %, +) and handed to text() / exec_driver_sql() in backend/app.

Every such statement is a place where an identifier or fragment is spliced into SQL. The ones that exist today were reviewed (identifiers
come from code constants or are quoted with `q()`, values travel as bind parameters) and are listed in
tests/sql_dynamic_allowlist.txt. A NEW one fails this test: use bind parameters, or review it and add its key to the list.
Regenerate the keys with:  python tests/test_m52_s01_t017_sql_guard.py
"""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ALLOW = Path(__file__).with_name("sql_dynamic_allowlist.txt")
SINKS = {"text", "exec_driver_sql"}


def _dynamic(arg) -> bool:
    if isinstance(arg, ast.Constant):
        return False
    if isinstance(arg, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in arg.values)
    if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format":
        return True
    if isinstance(arg, ast.BinOp):
        return _dynamic(arg.left) or _dynamic(arg.right) or not (isinstance(arg.left, ast.Constant) and isinstance(arg.right, ast.Constant))
    return True   # a bare variable / call: the SQL text is not visible here


def scan() -> set[str]:
    found = set()
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP.parent).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name not in SINKS or not _dynamic(node.args[0]):
                continue
            scope, cur = "<module>", node
            while cur in parents:
                cur = parents[cur]
                if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    scope = cur.name
                    break
            found.add(f"{rel}::{scope}::{' '.join(ast.unparse(node.args[0]).split())[:90]}")
    return found


def test_no_new_dynamic_sql_in_app():
    allowed = {l.strip() for l in ALLOW.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}
    new = sorted(scan() - allowed)
    assert not new, "new SQL built from variables (use bind parameters, or review and add to tests/sql_dynamic_allowlist.txt):\n" + "\n".join(new)


if __name__ == "__main__":
    ALLOW.write_text("# reviewed 2026-11-27 (M52.S01.T017): identifiers come from code constants / pg catalogs and are quoted; values are bind parameters\n"
                     + "\n".join(sorted(scan())) + "\n", encoding="utf-8")
    print(len(scan()), "entries written")
