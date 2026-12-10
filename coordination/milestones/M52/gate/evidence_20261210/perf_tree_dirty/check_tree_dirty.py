"""Extract _git/_tree_dirty from backend/perf/load_driver.py by AST (the module parses args at import) and run them from the cwd given."""
import ast, os, subprocess, sys
src = open(sys.argv[1], encoding="utf-8").read()
tree = ast.parse(src)
keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("_git", "_tree_dirty")]
ns = {"os": os, "subprocess": subprocess, "__file__": os.path.abspath(sys.argv[1])}
exec(compile(ast.Module(keep, []), "load_driver_helpers", "exec"), ns)
truth = subprocess.run(["git", "status", "--porcelain", "--", "backend/app"], capture_output=True, text=True,
                       cwd=ns["_git"]("rev-parse", "--show-toplevel")).stdout.strip()
print("cwd =", os.getcwd())
print("  _tree_dirty() =", ns["_tree_dirty"](), "| ground truth (git status in backend/app from root) dirty =", bool(truth))
print("  code_sha =", ns["_git"]("rev-parse", "HEAD"))
