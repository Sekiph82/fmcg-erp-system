"""Write the persona results back into personas/matrix.json, as persona-matrix.mjs --merge-matrix does after a matrix run.

A closure-gate follow-up regenerates matrix.json (every applicable cell PENDING) but runs no matrix, so without this the committed
matrix.json would show PENDING while personas/results/*.json hold the real statuses (re-score 28). Usage: python m52_matrix_merge.py
"""
import json
import re
from collections import Counter
from pathlib import Path

PERS = Path(__file__).resolve().parents[2] / "personas"


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:90]


def main() -> None:
    mp = PERS / "matrix.json"
    m = json.loads(mp.read_text(encoding="utf-8"))
    tally = Counter()
    for pid, p in m["personas"].items():
        f = PERS / "results" / f"{safe(pid)}.json"
        cells = json.loads(f.read_text(encoding="utf-8"))["cells"] if f.exists() else {}
        for row in p["rows"]:
            for k in row["cells"]:
                c = cells.get(f"{row['id']}|{k}")
                if c and row["cells"][k] != "NOT_APPLICABLE":
                    row["cells"][k] = c["status"]
                tally[row["cells"][k]] += 1
    mp.write_text(json.dumps(m, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    print("matrix.json merged", dict(tally))


if __name__ == "__main__":
    main()
