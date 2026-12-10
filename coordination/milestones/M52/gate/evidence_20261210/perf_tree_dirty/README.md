# R23-15 (part): load_driver tree_dirty uses the repo root

Base commit: 0e08511e (+ working-tree change to backend/perf/load_driver.py, committed with this evidence).

Problem: `tree_dirty` ran `git status --porcelain -- app` in the current directory. From the repo root, `app` does not exist, so it
reported clean even with modified files (see synthetic_repo_output.txt, "OLD behaviour"); only from backend/ it was right.

Fix: `_git()` runs with cwd = the driver's own directory; new `_tree_dirty()` resolves `git rev-parse --show-toplevel` and runs
`git -C <root> status --porcelain -- backend/app` (None if git is unavailable). `code_sha` is also no longer cwd-dependent.

Test (module parses args at import, so check_tree_dirty.py extracts `_git`/`_tree_dirty` by AST and runs them):
- `python check_tree_dirty.py <path to load_driver.py>` from repo root, backend/, backend/app and a temp dir: clean_tree_output.txt
  (real checkout, backend/app dirty by other work: True from all four cwds, equal to ground truth).
- Throwaway git repo with the same layout, clean then modified: synthetic_repo_output.txt (False/False/False, then True/True/True),
  plus the old behaviour for contrast (empty from root, flagged only from backend/).
