"""M57.S01.T017: the one file-type allowlist (extension -> MIME type -> content check), shared by every upload path.

An upload is accepted only when its extension is allowed for that path, the declared MIME type agrees with the extension, and the
bytes positively match the type (magic bytes or structure; text must be UTF-8 without NUL). A file whose content is not recognised
is refused, never waved through. S03.T007 (secure CAD/model storage) reuses the same table for STEP/STL/GLB/OBJ/SVG/DXF.
"""
from __future__ import annotations

import io
import re
import struct
import zipfile
from pathlib import Path


class FileTypeError(ValueError):
    pass


MIME = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    # engineering files (M57.S03.T007, PackLab artifacts)
    ".step": "model/step",
    ".stp": "model/step",
    ".stl": "model/stl",
    ".glb": "model/gltf-binary",
    ".obj": "model/obj",
    ".svg": "image/svg+xml",
    ".dxf": "image/vnd.dxf",
}
TEXT_ALIASES = {"text/plain", "text/csv"}          # browsers label .csv/.txt either way
ENGINEERING = (".step", ".stp", ".stl", ".glb", ".obj", ".svg", ".dxf", ".pdf", ".png")

_SVG_FORBIDDEN = re.compile(rb"<script|<foreignobject|<!entity|<!doctype|javascript:|\son[a-z]+\s*=|xlink:href\s*=\s*[\"'](?!#)"
                            rb"|\shref\s*=\s*[\"'](?!#)", re.I)
_MAX_ZIP_META = 1024 * 1024


def mime_for(file_name: str | None) -> tuple[str, str]:
    """(extension, MIME type) for a file name; FileTypeError when the extension is not on the allowlist."""
    ext = Path((file_name or "").replace("\\", "/").split("/")[-1]).suffix.lower()
    if ext not in MIME:
        raise FileTypeError("This file type is not allowed")
    return ext, MIME[ext]


def declared_matches(ext: str, declared: str | None) -> bool:
    d = (declared or "").split(";", 1)[0].strip().lower()
    return d in ("", "application/octet-stream", MIME[ext]) or (MIME[ext] in TEXT_ALIASES and d in TEXT_ALIASES)


def _read(data: bytes | Path, limit: int | None = None) -> bytes:
    if isinstance(data, (bytes, bytearray)):
        return bytes(data if limit is None else data[:limit])
    with Path(data).open("rb") as f:
        return f.read() if limit is None else f.read(limit)


def _utf8_text(data: bytes | Path) -> str:
    raw = _read(data)
    if b"\x00" in raw:
        raise FileTypeError("Binary content is not allowed for this file type")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileTypeError("Text files must use UTF-8 encoding") from exc


def _zip_part(data: bytes | Path, part: str) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data) as z:
            names = set(z.namelist())
            if "[Content_Types].xml" not in names or part not in names:
                raise FileTypeError("The file content does not match its extension")
            if z.getinfo("[Content_Types].xml").file_size > _MAX_ZIP_META:
                raise FileTypeError("Office document metadata is too large")
            z.read("[Content_Types].xml")
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError) as exc:
        raise FileTypeError("The Office document is invalid") from exc


def _size(data: bytes | Path) -> int:
    return len(data) if isinstance(data, (bytes, bytearray)) else Path(data).stat().st_size


def check_content(ext: str, data: bytes | Path) -> None:
    """Raise FileTypeError unless the bytes positively match the type of `ext`."""
    head = _read(data, 4096)
    ok = False
    if ext == ".pdf":
        ok = head.startswith(b"%PDF-")
    elif ext == ".png":
        ok = head.startswith(b"\x89PNG\r\n\x1a\n")
    elif ext in (".jpg", ".jpeg"):
        ok = head.startswith(b"\xff\xd8\xff")
    elif ext == ".webp":
        ok = head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    elif ext == ".xls":
        ok = head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    elif ext in (".docx", ".xlsx"):
        if not head.startswith(b"PK\x03\x04"):
            raise FileTypeError("The file content does not match its extension")
        _zip_part(data, "word/document.xml" if ext == ".docx" else "xl/workbook.xml")
        ok = True
    elif ext in (".txt", ".csv"):
        _utf8_text(data)
        ok = True
    elif ext in (".step", ".stp"):
        ok = head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"ISO-10303-21;")
    elif ext == ".glb":   # glTF 2.0 binary header: magic, version 2, total length = file size
        ok = len(head) >= 12 and head[:4] == b"glTF" and struct.unpack("<I", head[4:8])[0] == 2 \
            and struct.unpack("<I", head[8:12])[0] == _size(data)
    elif ext == ".stl":
        size = _size(data)
        if len(head) >= 84 and 84 + 50 * struct.unpack("<I", head[80:84])[0] == size:
            ok = True   # binary STL: header + triangle count matches the size exactly
        elif head.lstrip().lower().startswith(b"solid"):
            text = _utf8_text(data).lower()
            ok = "facet" in text and "endsolid" in text
    elif ext == ".obj":
        lines = [ln.split(None, 1)[0] for ln in _utf8_text(data).splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        ok = bool(lines) and "v" in lines and set(lines) <= {"v", "vt", "vn", "vp", "f", "l", "p", "g", "o", "s", "usemtl", "mtllib"}
    elif ext == ".dxf":
        ok = _utf8_text(data).lstrip().startswith("0") and "SECTION" in _utf8_text(data)[:200]
    elif ext == ".svg":   # rendered later: refuse active content and external references outright
        raw = _read(data)
        _utf8_text(raw)
        ok = b"<svg" in raw[:4096].lower() and not _SVG_FORBIDDEN.search(raw)
        if not ok and b"<svg" in raw[:4096].lower():
            raise FileTypeError("SVG with scripts, event handlers, entities or external references is not allowed")
    if not ok:
        raise FileTypeError("The file content does not match its extension")


def check_upload(file_name: str | None, declared: str | None, data: bytes | Path, allowed: tuple[str, ...] | set[str]) -> str:
    """Full check for one upload; returns the canonical MIME type."""
    ext, mime = mime_for(file_name)
    if ext not in allowed:
        raise FileTypeError("This file type is not allowed")
    if not declared_matches(ext, declared):
        raise FileTypeError("The declared MIME type does not match the file extension")
    check_content(ext, data)
    return mime


if __name__ == "__main__":   # smallest self-check of the matcher (the real tests are test_m57_upload_allowlist.py)
    check_upload("a.pdf", "application/pdf", b"%PDF-1.7\n", (".pdf",))
    for bad in (("a.pdf", "application/pdf", b"MZ\x90"), ("a.png", "image/png", b"%PDF-"), ("a.exe", "", b"MZ")):
        try:
            check_upload(*bad, (".pdf", ".png"))
            raise SystemExit(f"accepted {bad[0]}")
        except FileTypeError:
            pass
    print("ok")
