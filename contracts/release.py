"""POVU contract release hash (M57.S02).

The release hash is SHA-256 over every file under contracts/v1/ in sorted relative-path order, each contributing
"<relative path>\\n<sha256 of its bytes with CRLF normalised to LF>\\n". Clients pin {version, content_sha256} from RELEASE.json.

    python contracts/release.py          # print the hash
    python contracts/release.py --check  # exit 1 when RELEASE.json does not match the files
    python contracts/release.py --write  # update RELEASE.json (ERP lead only, with a version bump)
"""
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TREE = HERE / "v1"


def release_hash(tree: Path = TREE) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in tree.rglob("*") if x.is_file()):
        rel = p.relative_to(tree).as_posix()
        h.update(f"{rel}\n{hashlib.sha256(p.read_bytes().replace(b'\r\n', b'\n')).hexdigest()}\n".encode())
    return h.hexdigest()


if __name__ == "__main__":
    release = json.loads((HERE / "RELEASE.json").read_text(encoding="utf-8"))
    digest = release_hash()
    if "--write" in sys.argv:
        release["content_sha256"] = digest
        (HERE / "RELEASE.json").write_text(json.dumps(release, indent=2) + "\n", encoding="utf-8", newline="\n")
    elif "--check" in sys.argv and digest != release["content_sha256"]:
        sys.exit(f"RELEASE.json {release['content_sha256']} != files {digest}")
    print(digest)
