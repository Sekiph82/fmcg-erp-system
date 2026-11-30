"""
File upload security validator.

Call validate_upload() in any endpoint that accepts file uploads.
Checks:
  - MIME type allowlist
  - file size limit
  - filename sanitization (path traversal prevention)
  - extension + declared MIME + content checks from app/core/file_types.py (M57.S01.T017)
"""
from __future__ import annotations

import os
import re
import logging
from pathlib import Path
from fastapi import HTTPException, UploadFile

log = logging.getLogger(__name__)

# Maximum file size: 10 MB for documents, 50 MB for imports
MAX_BYTES_DEFAULT = 10 * 1024 * 1024
MAX_BYTES_IMPORT  = 50 * 1024 * 1024

ALLOWED_DOC_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",  # xlsx
    "application/vnd.ms-excel",   # xls
    "text/csv",
    "text/plain",
}

ALLOWED_IMPORT_TYPES = {
    "text/csv",
    "text/plain",
}

_UNSAFE_FILENAME_RE = re.compile(r"[^\w.\-]")


def sanitize_filename(filename: str) -> str:
    """Strip path traversal and non-safe characters from filename."""
    # Strip null bytes before any further processing
    filename = filename.replace("\x00", "")
    # Normalize Windows backslash separators so os.path.basename works on Linux
    filename = filename.replace("\\", "/")
    # Remove path components
    filename = os.path.basename(filename)
    # Replace unsafe chars
    filename = _UNSAFE_FILENAME_RE.sub("_", filename)
    # Prevent leading dots (hidden files)
    filename = filename.lstrip(".")
    return filename[:255] or "upload"


async def validate_upload(
    file: UploadFile,
    allowed_types: set[str] = ALLOWED_DOC_TYPES,
    max_bytes: int = MAX_BYTES_DEFAULT,
) -> bytes:
    """
    Read and validate an uploaded file.
    Returns file content bytes on success.
    Raises HTTPException on any policy violation.
    """
    # Filename safety
    if file.filename:
        file.filename = sanitize_filename(file.filename)

    # Read with size limit
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Maximum size: {max_bytes // (1024 * 1024)} MB.",
        )

    # MIME type check (declared). Missing types must fail closed; otherwise a
    # client can bypass the import allowlist simply by omitting Content-Type.
    declared = file.content_type or ""
    if declared not in allowed_types:
        log.warning("Upload rejected: declared MIME %s not in allowlist", declared)
        raise HTTPException(
            status_code=415,
            detail=f"File type '{declared or 'missing'}' is not allowed.",
        )

    # M57.S01.T017: extension, declared type and content must agree (app/core/file_types.py, shared allowlist)
    from app.core import file_types as ft
    name = file.filename or ""
    ext = Path(name).suffix.lower()
    if not ext:   # no extension: take the first allowlisted extension of the declared type
        ext = next((e for e, m in ft.MIME.items() if m == declared), "")
    if ext not in ft.MIME or not (ft.MIME[ext] in allowed_types or (ft.MIME[ext] in ft.TEXT_ALIASES and declared in ft.TEXT_ALIASES)):
        log.warning("Upload rejected: extension %s not allowed here", ext)
        raise HTTPException(status_code=415, detail="This file type is not allowed")
    if not ft.declared_matches(ext, declared):
        raise HTTPException(status_code=415, detail="The declared MIME type does not match the file extension")
    try:
        ft.check_content(ext, content)
    except ft.FileTypeError as exc:
        log.warning("Upload rejected: content does not match %s (%s)", ext, exc)
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    return content
