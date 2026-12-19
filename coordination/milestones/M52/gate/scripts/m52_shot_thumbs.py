"""Committed screenshot evidence for the M52 gate (re-score 26: the full-size screenshots are gitignored).

Writes small JPEG copies (320 px wide, top of the page only: at most 1.25 x the width) to coordination/milestones/M52/gate/shots_thumb/:
  a11y/<flow>/<file>       every a11y screenshot (gate/a11y/shots)
  actions/<flow>/<file>    every action screenshot (gate/actions/shots)
  persona/<screen>.jpg     one persona matrix screenshot per screen (en desktop, the first persona by name that has it;
                           the gate takes persona shots for en-desktop only: persona-matrix --shot-cells en-desktop)
and MANIFEST.json: for each copy the original's path, size and sha256, so a reviewer can match a copy to the full-size file kept
on the gate host. Old copies are deleted first. Usage: python m52_shot_thumbs.py
"""
import hashlib
import json
import shutil
import sys
from pathlib import Path

from PIL import Image

M52 = Path(__file__).resolve().parents[2]
OUT = M52 / "gate" / "shots_thumb"
WIDTH, QUALITY, MAX_RATIO = 320, 35, 1.25


def sources():
    for name in ("a11y", "actions"):
        root = M52 / "gate" / name / "shots"
        for src in sorted(root.rglob("*.jpg")):
            yield name, src, Path(name) / src.relative_to(root)
    seen = set()
    root = M52 / "personas" / "results" / "shots"
    for src in sorted(root.glob("*/en-desktop/*.jpg")):
        if src.name not in seen:
            seen.add(src.name)
            yield "persona", src, Path("persona") / src.name


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    manifest, total, counts = {}, 0, {}
    for name, src, rel in sources():
        dst = OUT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im = im.convert("RGB")
            im = im.crop((0, 0, im.width, min(im.height, int(im.width * MAX_RATIO))))
            im.thumbnail((WIDTH, 100000))
            im.save(dst, "JPEG", quality=QUALITY, optimize=True)
        data = src.read_bytes()
        manifest[rel.as_posix()] = {"original": src.relative_to(M52).as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        total += dst.stat().st_size
        counts[name] = counts.get(name, 0) + 1
    (OUT / "MANIFEST.json").write_text(json.dumps({"width": WIDTH, "quality": QUALITY, "max_height_ratio": MAX_RATIO, "counts": counts,
                                                   "copies": manifest}, indent=1), encoding="utf-8", newline="\n")
    print(counts, f"total {len(manifest)} copies, {total / 1e6:.1f} MB")
    return 0 if manifest else 1


if __name__ == "__main__":
    sys.exit(main())
