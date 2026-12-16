"""M57.S03.T007 content-addressed artifact storage for FormuLab/PackLab files (contract artifact_upload_request -> grant).

- Request: valid contract payload; the media type must be the allowlisted type of the file's extension (app/core/file_types.py,
  shared with M57.S01.T017); size cap ECOSYSTEM_ARTIFACT_MAX_BYTES. A digest already stored READY answers `already_stored`.
- Grant: single-use upload URL, HMAC-signed (artifact id + expiry), valid ECOSYSTEM_UPLOAD_TTL_SECONDS (900).
- Upload: streamed to a temporary file with a hard size cap; exact byte size, SHA-256 and the content check (magic bytes / structure,
  SVG active content refused) must pass, then the file moves to <ECOSYSTEM_ARTIFACT_PATH>/<sha[:2]>/<sha> and the row turns READY.
  Anything else deletes the temporary file and leaves the row PENDING. A second upload to a READY artifact is refused.
- Download: staff get a short-lived signed URL (ECOSYSTEM_DOWNLOAD_TTL_SECONDS, 300); the file is served as an attachment with
  nosniff and the API CSP (default-src none), never rendered inline by the ERP origin.
Resumable multi-part transfer stays with the M51 storage sessions (media); engineering files here are bounded single uploads.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.file_types import MIME, FileTypeError, check_content
from app.services.ecosystem_contract import validate

MIME_JSON = "application/json"


def _cfg(name, default):
    return getattr(settings, name, default) or default


def root() -> Path:
    p = Path(_cfg("ECOSYSTEM_ARTIFACT_PATH", "data/ecosystem_artifacts"))
    return (p if p.is_absolute() else Path(__file__).resolve().parents[2] / p).resolve()


def _sign(purpose: str, artifact_id: str, exp: int) -> str:
    key = (settings.SECRET_KEY + ":ecosystem-artifacts").encode()
    return hmac.new(key, f"{purpose}:{artifact_id}:{exp}".encode(), hashlib.sha256).hexdigest()


def signed_url(purpose: str, artifact_id, ttl: int) -> tuple[str, datetime]:
    exp = int(time.time()) + ttl
    base = str(_cfg("ECOSYSTEM_PUBLIC_BASE_URL", "https://erp.povu.example")).rstrip("/")
    return (f"{base}/api/v1/ecosystem/artifacts/{purpose}/{artifact_id}?exp={exp}&sig={_sign(purpose, str(artifact_id), exp)}",
            datetime.fromtimestamp(exp, timezone.utc))


def check_signature(purpose: str, artifact_id, exp: str, sig: str) -> None:
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        exp_i = 0
    if exp_i < time.time() or not hmac.compare_digest(_sign(purpose, str(artifact_id), exp_i), sig or ""):
        raise HTTPException(403, detail="The link is invalid or has expired.")


def _ext_for(file_name: str, media_type: str) -> str:
    ext = Path(file_name).suffix.lower()
    if media_type == MIME_JSON and ext == ".json":
        return ext
    if MIME.get(ext) != media_type:
        raise HTTPException(415, detail="The file extension does not match the declared media type.")
    return ext


async def request_upload(db: AsyncSession, doc: dict, service) -> dict:
    from app.models.ecosystem_artifacts import EcosystemArtifact
    validate("artifact_upload_request", doc)
    _ext_for(doc["file_name"], doc["media_type"])
    if doc["byte_size"] > int(_cfg("ECOSYSTEM_ARTIFACT_MAX_BYTES", 200 * 1024 * 1024)):
        raise HTTPException(413, detail="The file exceeds the artifact size limit.")
    a = (await db.execute(select(EcosystemArtifact).where(EcosystemArtifact.content_sha256 == doc["content_sha256"]))).scalar_one_or_none()
    ttl = int(_cfg("ECOSYSTEM_UPLOAD_TTL_SECONDS", 900))
    if a is not None and a.status == "READY":
        url, exp = signed_url("upload", a.id, ttl)
        return {"artifact_id": str(a.id), "upload_url": url, "expires_at": exp.isoformat().replace("+00:00", "Z"), "already_stored": True}
    if a is None:
        a = EcosystemArtifact(content_sha256=doc["content_sha256"], byte_size=doc["byte_size"], media_type=doc["media_type"],
                              file_name=doc["file_name"], kind=doc.get("kind"), service_account_id=service.id)
        db.add(a)
    elif (a.byte_size, a.media_type) != (doc["byte_size"], doc["media_type"]):
        raise HTTPException(409, detail="This digest was announced with another size or media type.")
    await db.flush()
    url, exp = signed_url("upload", a.id, ttl)
    a.upload_expires_at = exp
    return {"artifact_id": str(a.id), "upload_url": url, "expires_at": exp.isoformat().replace("+00:00", "Z"), "already_stored": False}


async def claim_upload(db: AsyncSession, artifact_id):
    """INT-040/156 atomic single-use claim: lock the artifact row (FOR UPDATE NOWAIT) until the caller's transaction ends, so of any
    number of concurrent uploads to one grant exactly one proceeds; the others get 409 at once (lock held) or after commit (READY).
    A crashed upload releases the lock with its connection, so nothing can stay claimed."""
    from sqlalchemy.exc import DBAPIError

    from app.models.ecosystem_artifacts import EcosystemArtifact
    try:
        a = (await db.execute(select(EcosystemArtifact).where(EcosystemArtifact.id == artifact_id)
                              .with_for_update(nowait=True).execution_options(populate_existing=True))).scalar_one_or_none()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03" or "could not obtain lock" in str(exc.orig):
            raise HTTPException(409, detail="Another upload to this artifact is in progress; an upload link is used once.") from exc
        raise
    if a is None:
        raise HTTPException(404, detail="Artifact not found")
    if a.status == "READY":
        raise HTTPException(409, detail="This artifact is already stored; an upload link is used once.")
    return a


async def receive_upload(db: AsyncSession, artifact_id, chunks) -> dict:
    """Store the uploaded bytes if they are exactly the announced file; `chunks` is an async iterator of bytes."""
    a = await claim_upload(db, artifact_id)
    base = root()
    base.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".upload.", dir=base)
    tmp = Path(tmp_name)
    digest, size = hashlib.sha256(), 0
    try:
        with os.fdopen(fd, "wb") as sink:
            async for chunk in chunks:
                size += len(chunk)
                if size > a.byte_size:
                    raise HTTPException(413, detail="The upload is larger than the announced size.")
                digest.update(chunk)
                sink.write(chunk)
        if size != a.byte_size or digest.hexdigest() != a.content_sha256:
            raise HTTPException(422, detail="The uploaded bytes do not match the announced size and SHA-256.")
        ext = _ext_for(a.file_name, a.media_type)
        try:
            if ext == ".json":
                import json
                json.loads(tmp.read_text(encoding="utf-8"))
            else:
                check_content(ext, tmp)
        except (FileTypeError, ValueError) as exc:
            raise HTTPException(415, detail=str(exc) if isinstance(exc, FileTypeError) else "Invalid JSON file.") from exc
        final = base / a.content_sha256[:2] / a.content_sha256
        final.parent.mkdir(exist_ok=True)
        os.replace(tmp, final)
    finally:
        tmp.unlink(missing_ok=True)
    a.status, a.uploaded_at = "READY", datetime.now(timezone.utc)
    return out(a)


def path_of(a) -> Path:
    p = root() / a.content_sha256[:2] / a.content_sha256
    if a.status != "READY" or not p.is_file():
        raise HTTPException(404, detail="Artifact not found")
    return p


def out(a) -> dict:
    return {"artifact_id": str(a.id), "media_type": a.media_type, "byte_size": a.byte_size, "content_sha256": a.content_sha256,
            "file_name": a.file_name, "kind": a.kind, "status": a.status}


async def require_ready(db: AsyncSession, artifacts, company_id) -> None:
    """Every artifact a release references must be stored for this company, READY (uploaded with verified size, digest and type)
    and match the referenced size and type; otherwise the release is refused (409 artifact_not_available)."""
    from sqlalchemy import text
    for ref in artifacts or []:
        row = (await db.execute(text("SELECT status, byte_size, media_type FROM ecosystem_artifacts "
                                     "WHERE content_sha256 = :h AND company_id = :c"),
                                {"h": ref["content_sha256"], "c": company_id})).first()
        if row is None or row.status != "READY" or row.byte_size != ref["byte_size"] or row.media_type != ref["media_type"]:
            raise HTTPException(409, detail={"code": "artifact_not_available",
                                             "message": f"Artifact {ref['file_name']} is not uploaded and verified for this company."})
