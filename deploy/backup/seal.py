"""M57.S03.T010 backup, step 2: encrypt a backup set for an off-site / cloud copy, and open it again for a restore.

    python seal.py seal <set_dir> <sealed_dir>     # erp.dump, storage-*.tar.gz, SHA256SUMS -> *.enc + MANIFEST.json; plaintext removed
    python seal.py open <sealed_dir> <set_dir>     # verify and decrypt into an empty directory

Key: BACKUP_ENCRYPTION_KEY = 32 random bytes, urlsafe base64 (python -c "import secrets,base64;print(base64.urlsafe_b64encode(
secrets.token_bytes(32)).decode())"). Keep it outside the backup (a lost key makes every sealed set unreadable). Each file is
AES-256-GCM in 64 MiB chunks: per chunk a fresh 96-bit nonce, the chunk index and a final-chunk flag in the associated data, so
chunks cannot be reordered, dropped or truncated unnoticed. MANIFEST.json lists the plaintext SHA-256 of every file (from
SHA256SUMS) and is itself sealed. Needs only the standard library and `cryptography` (already in the backend image).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CHUNK = 64 * 1024 * 1024
MAGIC = b"POVUBAK1"


def _key() -> bytes:
    raw = os.environ.get("BACKUP_ENCRYPTION_KEY", "")
    key = base64.urlsafe_b64decode(raw.encode()) if raw else b""
    if len(key) != 32:
        sys.exit("BACKUP_ENCRYPTION_KEY must be 32 bytes, urlsafe base64")
    return key


def _seal_file(aead: AESGCM, src: Path, dst: Path) -> None:
    name = src.name.encode()
    with src.open("rb") as fi, dst.open("wb") as fo:
        fo.write(MAGIC + struct.pack(">H", len(name)) + name)
        index, chunk = 0, fi.read(CHUNK)
        while True:
            nxt = fi.read(CHUNK) if chunk else b""
            last = not nxt
            nonce = os.urandom(12)
            ct = aead.encrypt(nonce, chunk, name + struct.pack(">Q?", index, last))
            fo.write(nonce + struct.pack(">I", len(ct)) + ct)
            if last:
                break
            index, chunk = index + 1, nxt


def _open_file(aead: AESGCM, src: Path, dst: Path) -> str:
    h = hashlib.sha256()
    with src.open("rb") as fi:
        if fi.read(8) != MAGIC:
            raise SystemExit(f"{src.name}: not a sealed backup file")
        (n,) = struct.unpack(">H", fi.read(2))
        name = fi.read(n)
        target = dst / name.decode()
        with target.open("wb") as fo:
            index = 0
            while True:
                head = fi.read(16)
                if len(head) < 16:
                    raise SystemExit(f"{src.name}: truncated (no final chunk)")
                nonce, (size,) = head[:12], struct.unpack(">I", head[12:])
                ct = fi.read(size)
                for last in (False, True):
                    try:
                        pt = aead.decrypt(nonce, ct, name + struct.pack(">Q?", index, last))
                        break
                    except Exception:   # noqa: BLE001 - wrong flag guess, or tampering (raised below)
                        pt = None
                if pt is None:
                    raise SystemExit(f"{src.name}: chunk {index} failed authentication (wrong key or tampered)")
                fo.write(pt)
                h.update(pt)
                if last:
                    if fi.read(1):
                        raise SystemExit(f"{src.name}: data after the final chunk")
                    break
                index += 1
    return h.hexdigest()


def seal(set_dir: Path, out: Path) -> None:
    aead = AESGCM(_key())
    out.mkdir(parents=True, exist_ok=True)
    sums = {}
    for line in (set_dir / "SHA256SUMS").read_text().splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            sums[name.strip().lstrip("*")] = digest
    for name, digest in sums.items():
        h = hashlib.sha256()
        with (set_dir / name).open("rb") as f:
            for block in iter(lambda: f.read(CHUNK), b""):
                h.update(block)
        if h.hexdigest() != digest:
            sys.exit(f"{name}: checksum differs from SHA256SUMS; not sealing a damaged set")
    manifest = {"format": "povu-erp-backup/1", "set": set_dir.name, "files": sums}
    (set_dir / "MANIFEST.json").write_bytes(json.dumps(manifest, indent=1, sort_keys=True).encode())
    for name in [*sums, "MANIFEST.json"]:
        _seal_file(aead, set_dir / name, out / f"{name}.enc")
    for name in [*sums, "MANIFEST.json", "SHA256SUMS"]:
        (set_dir / name).unlink()
    print(out)


def open_(sealed: Path, out: Path) -> None:
    aead = AESGCM(_key())
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        sys.exit(f"{out} is not empty")
    _open_file(aead, sealed / "MANIFEST.json.enc", out)
    manifest = json.loads((out / "MANIFEST.json").read_text())
    for name, digest in manifest["files"].items():
        if _open_file(aead, sealed / f"{name}.enc", out) != digest:
            sys.exit(f"{name}: decrypted content does not match the manifest")
    # LF endings on every OS: restore.sh runs sha256sum -c in a Linux container (a Windows CRLF file breaks every name)
    (out / "SHA256SUMS").write_bytes("".join(f"{d}  {n}\n" for n, d in manifest["files"].items()).encode())
    print(out)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("seal", "open"):
        sys.exit(__doc__)
    (seal if sys.argv[1] == "seal" else open_)(Path(sys.argv[2]), Path(sys.argv[3]))
