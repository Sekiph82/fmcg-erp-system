"""M60 Brand Vault connector (INT-131..137, INT-163, G-09).

The Vault (own server, see POVU-Brand-Vault/server) holds logo/icons/characters and per-SKU packshots, photos, packaging artwork,
label designs, videos and ad creatives. ERP is the SKU master (it pushes its SKU list) and the approval authority:

  Vault 'asset_version.published'  ->  local VaultAssetVersion 'pending_approval'  ->  manager (marketing.approve) approves
  ->  'active' (what ERP product pages, CONNECT and the Shop use). The previous active version of the same slot becomes
  'superseded'. Nothing is ever deleted: the full revision history stays, and an old revision can be re-published in the Vault
  and approved again.

Intake: signed webhook (HMAC-SHA256 `X-Vault-Signature: t=<unix>,v1=<hex>`) AND a poll of the commit-ordered feed (cursor) as
fallback; both are idempotent (per-version last_event_seq). Every download is verified against the sha256 the Vault published
before the bytes are stored; a mismatch is `checksum_failed`, never active, and is reported to the manager.
Differences between ERP, the CONNECT/Shop card and the Vault become VaultMismatch rows for the manager to decide; nothing is auto-fixed.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import tempfile
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.provider_http import EgressBlocked
from app.models.m60_brand_vault import VaultAssetVersion, VaultMismatch, VaultRequest, VaultSyncState

log = logging.getLogger(__name__)

REQUEST_TYPES = ("image_needed", "label_design_needed", "video_ad_needed", "packshot_photo", "packaging_artwork_update",
                 "label_text_update", "label_translation", "regulatory_mark_update", "pos_material", "social_ad_creative",
                 "catalogue_layout", "retire_assets", "reprint")
REQUEST_STATUSES = ("open", "in_progress", "delivered", "accepted", "rejected")
PACKSHOT_KINDS = ("packshot",)
APPROVAL_OVERDUE_DAYS = 3
SIGNATURE_TOLERANCE_S = 300
VALID_HEX = set("0123456789abcdef")


class VaultError(HTTPException):
    pass


def configured() -> bool:
    return bool(settings.BRAND_VAULT_API_KEY and settings.BRAND_VAULT_URL)


def _client() -> httpx.AsyncClient:
    if not configured():
        raise VaultError(503, "The Brand Vault is not set up yet (Integrations > Provider keys > Brand Vault).")
    # the owner's own Vault server may sit on the private network: that ONE configured endpoint is allowed (still DNS-pinned);
    # tests route it to an in-process Vault with provider_http.set_test_transport
    from app.core import provider_http
    return provider_http.provider_client(timeout=30, allow_endpoint=settings.BRAND_VAULT_URL, allow_plain_http=True,
                                         base_url=settings.BRAND_VAULT_URL, headers={"Authorization": f"Bearer {settings.BRAND_VAULT_API_KEY}"})


async def _call(method: str, path: str, **kw) -> httpx.Response:
    try:
        async with _client() as c:
            return await c.request(method, path, **kw)
    except (httpx.HTTPError, EgressBlocked) as e:
        raise VaultError(502, f"The Brand Vault cannot be reached ({type(e).__name__}).") from e


def _now() -> datetime:
    return datetime.now(timezone.utc)


def blob_root() -> Path:
    from app.services.document_storage_service import get_document_storage
    p = get_document_storage().root / "brand_vault"
    p.mkdir(parents=True, exist_ok=True)
    return p


def blob_path(sha: str) -> Path:
    if len(sha) != 64 or not set(sha) <= VALID_HEX:
        raise HTTPException(404, "Not found")
    return blob_root() / sha


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while ch := fh.read(1 << 20):
            h.update(ch)
    return h.hexdigest()


async def state(db: AsyncSession, lock: bool = False) -> VaultSyncState:
    """The company's sync state row (created on first use). lock: FOR UPDATE, so two polls of one company take turns (INT-N013)."""
    q = select(VaultSyncState).limit(1)
    q = q.with_for_update() if lock else q
    s = (await db.execute(q)).scalar_one_or_none()
    if s is None:
        try:
            async with db.begin_nested():
                s = VaultSyncState(feed_cursor=0)
                db.add(s)
                await db.flush()
        except IntegrityError:          # INT-N013: another first run of this company created it a moment ago
            s = (await db.execute(q)).scalar_one()
    return s


# ── webhook signature ───────────────────────────────────────────────────────────────────────────────
def verify_signature(secret: str, header: str, body: bytes, now: Optional[int] = None) -> bool:
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        ts = int(parts["t"])
    except Exception:  # noqa: BLE001
        return False
    if not secret or abs((now or int(time.time())) - ts) > SIGNATURE_TOLERANCE_S:
        return False
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, parts.get("v1", ""))


async def _notify(db: AsyncSession, title: str, message: str, ref: str) -> None:
    """In-app notice to the responsible managers (marketing.approve). Never fails the sync. M60 INT-R010: part of the caller's unit of
    work (flushed, not committed), so an intake step stays one transaction."""
    try:
        from app.services.notifications_service import notify_permission_holders
        async with db.begin_nested():
            await notify_permission_holders(db, "marketing.approve", title, message, reference_type="brand_vault",
                                            reference_id=ref, module="marketing", commit=False)
    except Exception:  # noqa: BLE001
        log.exception("brand vault notice failed")


# ── mismatches ──────────────────────────────────────────────────────────────────────────────────────
def _fp(kind: str, sku: Optional[str], source: str, details: dict) -> str:
    return hashlib.sha256(json.dumps([kind, sku, source, details], sort_keys=True, default=str).encode()).hexdigest()


async def _mismatch(db: AsyncSession, kind: str, sku: Optional[str], severity: str, details: dict,
                    source: str = "vault") -> Optional[VaultMismatch]:
    fp = _fp(kind, sku, source, details)
    # already open, or accepted by the manager as it is (dismiss, accept_erp, accept_vault). INT-N013: a difference the manager sent
    # back to be fixed at its source (fix_in_source) that is still or again there is raised again; one open row per fingerprint is a
    # unique index
    if (await db.execute(select(VaultMismatch.id).where(
            VaultMismatch.fingerprint == fp,
            VaultMismatch.status.in_(("open", "dismissed")) | VaultMismatch.decision.in_(("accept_erp", "accept_vault"))))).first():
        return None
    m = VaultMismatch(kind=kind, sku=sku, severity=severity, source=source, details=details, fingerprint=fp, status="open")
    try:
        async with db.begin_nested():
            db.add(m)
            await db.flush()
    except IntegrityError:              # raised by another intake a moment ago
        return None
    return m


# ── intake ──────────────────────────────────────────────────────────────────────────────────────────
class _TooLarge(Exception):
    pass


async def _download(path: str, limit: int, tmp: str) -> tuple[Optional[int], str, int, str]:
    """M60 INT-R011: stream the file into `tmp` (never the whole body in memory) and stop past `limit` bytes.
    -> (HTTP status, sha256, bytes, x-content-sha256 header). _TooLarge when the declared or received size passes the limit."""
    h, n = hashlib.sha256(), 0
    try:
        async with _client() as c, c.stream("GET", path) as r:
            if r.status_code != 200:
                return r.status_code, "", 0, ""
            declared = r.headers.get("content-length")
            if declared is not None and declared.isdigit() and int(declared) > limit:
                raise _TooLarge(int(declared))
            with open(tmp, "wb") as fh:
                async for chunk in r.aiter_bytes(1 << 16):
                    n += len(chunk)
                    if n > limit:
                        raise _TooLarge(n)
                    h.update(chunk)
                    fh.write(chunk)
            return 200, h.hexdigest(), n, (r.headers.get("x-content-sha256") or "").lower()
    except (httpx.HTTPError, EgressBlocked) as e:
        raise VaultError(502, f"The Brand Vault cannot be reached ({type(e).__name__}).") from e


async def _content_failed(db: AsyncSession, v: VaultAssetVersion, note: str, details: dict) -> None:
    v.erp_status, v.storage_key = "checksum_failed", None
    v.erp_decision_note = note[:400]
    await _mismatch(db, "checksum_failed", v.sku, "critical", {"vault_version_id": v.vault_version_id, **details})
    await _notify(db, "Brand Vault file failed its checksum", f"{v.kind} {v.sku or '(brand)'} revision {v.revision} was not stored.", str(v.id))


async def _fetch_content(db: AsyncSession, v: VaultAssetVersion, path: str) -> bool:
    """Download, verify sha256 + size against what the Vault published, store content-addressed.
    False = could not fetch (retried later). A checksum mismatch is final for that copy: checksum_failed + manager difference.
    M60 INT-R010/R011: streamed with a byte cap (the published size, at most BRAND_VAULT_MAX_BYTES) into a private temporary file
    that is renamed into place, so two processes fetching the same file never share a partial file."""
    max_bytes = int(getattr(settings, "BRAND_VAULT_MAX_BYTES", 0) or 200 * 1024 * 1024)
    if v.size > max_bytes:
        await _content_failed(db, v, f"the published size ({v.size} bytes) is above the {max_bytes}-byte limit",
                              {"expected": v.sha256, "bytes": v.size, "limit": max_bytes})
        return True
    try:
        root = blob_root()
        fd, tmp = tempfile.mkstemp(dir=root, prefix=".dl-", suffix=".part")
        os.close(fd)
    except OSError:
        log.exception("brand vault: no temporary file for a download")
        return False
    try:
        try:
            status, got, n, header = await _download(path, v.size, tmp)
        except VaultError:
            return False
        except _TooLarge as e:
            await _content_failed(db, v, f"expected {v.size} bytes, the Vault sent more ({e.args[0]}+)",
                                  {"expected": v.sha256, "bytes": e.args[0], "size": v.size})
            return True
        if status != 200:
            return False
        if got != v.sha256 or n != v.size or (header and header != got):
            await _content_failed(db, v, f"expected {v.sha256[:12]}, received {got[:12]} ({n} bytes)",
                                  {"expected": v.sha256, "received": got, "bytes": n})
            return True
        p = blob_path(got)
        try:
            if not p.exists() or _sha_file(p) != got:   # a damaged stored copy is replaced by the freshly verified bytes
                os.replace(tmp, p)
        except OSError:
            log.exception("brand vault: could not store a verified download")
            return False
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        except OSError:
            log.warning("brand vault: temporary download file left behind")
    v.storage_key, v.verified_at = got, _now()
    if v.erp_status == "checksum_failed":
        v.erp_status = "pending_approval"
    return True


async def ingest_event(db: AsyncSession, ev: dict) -> str:
    """Apply one Vault event. Idempotent. Returns what happened (for tests/logs)."""
    seq, name, data = int(ev.get("seq") or 0), ev.get("event"), ev.get("data") or {}
    if name in ("asset_version.published", "asset_version.retired"):
        vid = int(data["id"])
        # M60 INT-R010: lock the row, so a retire/re-publish and an ERP approve/reject of the same version run one after the other
        v = (await db.execute(select(VaultAssetVersion).where(VaultAssetVersion.vault_version_id == vid)
                              .with_for_update())).scalar_one_or_none()
        if v is not None and seq and seq <= v.last_event_seq:
            return "duplicate"
        if name == "asset_version.published":
            if v is None:
                v = VaultAssetVersion(vault_version_id=vid, vault_asset_id=data["asset_id"], revision=data["revision"],
                                      sku=data.get("sku"), packaging_item_code=data.get("packaging_item_code"), kind=data["kind"],
                                      slot=(data.get("meta") or {}).get("slot"), sha256=data["sha256"], size=data["size"],
                                      mime=data["mime"], vault_status="approved", vault_approver=data.get("approver"),
                                      erp_status="pending_approval", last_event_seq=seq)
                try:   # M60 INT-R010: the webhook and the poller may take the same event at once; the unique key decides
                    async with db.begin_nested():
                        db.add(v)
                        await db.flush()
                except IntegrityError:
                    return "duplicate"
                await _fetch_content(db, v, data.get("download_path") or f"/v1/assets/versions/{vid}/download")
                await _notify(db, "New Brand Vault asset waiting for your approval",
                              f"{v.kind} {v.sku or '(brand)'} revision {v.revision} was published in the Vault.", str(v.id))
                return "created"
            v.last_event_seq, v.vault_status, v.vault_approver, v.vault_retired_reason = seq, "approved", data.get("approver"), None
            if v.erp_status in ("superseded", "retired", "rejected"):   # re-published (e.g. an old revision reactivated): decide again
                v.erp_status, v.erp_decided_by, v.erp_decided_at, v.erp_decision_note = "pending_approval", None, None, None
                await _notify(db, "Brand Vault asset re-published, waiting for your approval",
                              f"{v.kind} {v.sku or '(brand)'} revision {v.revision}.", str(v.id))
            return "republished"
        reason = data.get("retired_reason") or ""
        if v is None:
            # INT-N012: a retire that overtook its publish is kept as a tombstone, so the late publish (older sequence) is a duplicate
            # instead of a version waiting for approval that the Vault has already withdrawn
            if not all(k in data for k in ("asset_id", "revision", "kind", "sha256", "size", "mime")):
                return "unknown_version"
            v = VaultAssetVersion(vault_version_id=vid, vault_asset_id=data["asset_id"], revision=data["revision"],
                                  sku=data.get("sku"), packaging_item_code=data.get("packaging_item_code"), kind=data["kind"],
                                  slot=(data.get("meta") or {}).get("slot"), sha256=data["sha256"], size=data["size"],
                                  mime=data["mime"], vault_status="retired", vault_approver=data.get("approver"),
                                  vault_retired_reason=reason[:200], erp_decided_by="Brand Vault", erp_decided_at=_now(),
                                  erp_status="superseded" if reason.startswith("superseded") else "retired", last_event_seq=seq)
            try:
                async with db.begin_nested():
                    db.add(v)
                    await db.flush()
            except IntegrityError:
                return "duplicate"
            return "retired"
        v.last_event_seq, v.vault_status, v.vault_retired_reason = seq, "retired", reason[:200]
        superseded = reason.startswith("superseded")
        if v.erp_status == "pending_approval":
            v.erp_status = "superseded" if superseded else "retired"
        elif v.erp_status == "active" and not superseded:   # retired on purpose in the Vault: stop using it, tell the manager
            v.erp_status, v.erp_decided_at, v.erp_decided_by = "retired", _now(), "Brand Vault"
            await _notify(db, "A Brand Vault asset in use was retired",
                          f"{v.kind} {v.sku or '(brand)'} revision {v.revision}: {reason or 'retired'}. It is no longer active.", str(v.id))
        return "retired"
    if name in ("request.created", "request.updated"):
        return await _ingest_request(db, data, seq)
    return "ignored"


async def _ingest_request(db: AsyncSession, data: dict, seq: int = 0) -> str:
    try:
        rid = uuid.UUID(str(data.get("erp_ref")))
    except (ValueError, TypeError):
        return "foreign_request"
    r = (await db.execute(select(VaultRequest).where(VaultRequest.id == rid))).scalar_one_or_none()
    if r is None:
        return "unknown_request"
    if seq and seq <= (r.last_event_seq or 0):     # INT-N012: an older echo (redelivery, or overtaken by a newer one) changes nothing
        return "duplicate"
    st = data.get("status")
    # the Vault side moves a request forward; ERP-side decisions (accepted/rejected) are never overwritten by a stale echo
    forward = st in ("in_progress", "delivered") and r.status in ("open", "in_progress", "rejected") and (
        REQUEST_STATUSES.index(st) > REQUEST_STATUSES.index(r.status) or r.status == "rejected")
    if forward:
        prev = r.status
        r.status = st
        if st == "delivered" and prev != "delivered":
            await _notify(db, "Brand Vault delivered a requested asset",
                          f"Request {r.type} for {r.sku or 'the brand'} is delivered. Review and accept it.", str(r.id))
    if st == "rejected" and r.status in ("open", "in_progress"):   # the Vault declined it
        r.status, r.reject_reason = "rejected", data.get("reject_reason") or r.reject_reason
    elif st in ("accepted", "rejected") and r.status == "delivered":
        # INT-N012: the ERP's own decision, sent to the Vault before a crash lost the local commit, comes back: adopt it
        r.status = st
        if st == "rejected":
            r.reject_reason = data.get("reject_reason") or r.reject_reason
    if seq:
        r.last_event_seq = seq
    r.vault_request_id, r.push_pending = data.get("id") or r.vault_request_id, False
    if data.get("delivered_version_id") is not None:
        r.delivered_vault_version_id = data["delivered_version_id"]
    r.updated_at = _now()
    return "request_updated"


async def handle_webhook(db: AsyncSession, body: bytes, signature: str) -> str:
    if not verify_signature(settings.BRAND_VAULT_WEBHOOK_SECRET, signature, body):
        raise HTTPException(401, "Invalid signature")
    try:
        ev = json.loads(body)
    except ValueError:
        raise HTTPException(400, "Invalid body") from None
    return await ingest_event(db, ev)


async def poll_feed(db: AsyncSession, page: int = 200, max_pages: int = 50) -> dict:
    """Fallback (and catch-up) intake: read the commit-ordered feed from the stored cursor. Safe to run any time."""
    st = await state(db, lock=True)     # INT-N013: one poll of a company at a time; the cursor only moves forward
    st.last_poll_at = _now()
    n = 0
    try:
        for _ in range(max_pages):
            r = await _call("GET", "/v1/feed", params={"cursor": st.feed_cursor, "limit": page})
            if r.status_code != 200:
                raise VaultError(502, f"Vault feed answered {r.status_code}")
            try:
                events = r.json()["events"]
            except (ValueError, KeyError, TypeError):
                raise VaultError(502, "The Vault feed answered without an events list") from None
            if not isinstance(events, list):
                raise VaultError(502, "The Vault feed answered without an events list")
            for ev in events:
                if not isinstance(ev, dict) or isinstance(ev.get("seq"), bool) or not isinstance(ev.get("seq"), int):
                    # INT-N013: without a sequence the cursor cannot move past it; intake stops here openly (never skips silently)
                    await _mismatch(db, "bad_event", None, "critical",
                                    {"after_cursor": st.feed_cursor, "event": str(ev)[:200], "error": "event without an integer sequence"})
                    raise VaultError(502, f"The Vault feed sent an event without a sequence after cursor {st.feed_cursor}; "
                                          "intake stops there until it is corrected in the Vault.")
                try:   # M60 INT-R010: one malformed event is parked as a manager difference, it never blocks the feed
                    async with db.begin_nested():
                        await ingest_event(db, ev)
                except (KeyError, ValueError, TypeError) as e:
                    await _mismatch(db, "bad_event", None, "warning",
                                    {"seq": ev.get("seq"), "event": str(ev.get("event"))[:80], "error": f"{type(e).__name__}: {e}"[:300]})
                st.feed_cursor = max(st.feed_cursor, ev["seq"])
                n += 1
            if len(events) < page:
                break
        st.last_ok_at, st.last_error = _now(), None
    except VaultError as e:
        st.last_error = str(e.detail)[:400]
        await db.flush()
        return {"events": n, "error": st.last_error}
    await db.flush()
    return {"events": n, "cursor": st.feed_cursor}


async def retry_downloads(db: AsyncSession) -> int:
    rows = (await db.execute(select(VaultAssetVersion).where(
        VaultAssetVersion.erp_status == "pending_approval", VaultAssetVersion.storage_key.is_(None)).limit(50))).scalars().all()
    ok = 0
    for v in rows:
        if await _fetch_content(db, v, f"/v1/assets/versions/{v.vault_version_id}/download") and v.storage_key:
            ok += 1
    return ok


# ── ERP approval ─────────────────────────────────────────────────────────────────────────────────────
async def get_version(db: AsyncSession, vid: uuid.UUID, lock: bool = False) -> VaultAssetVersion:
    q = select(VaultAssetVersion).where(VaultAssetVersion.id == vid)
    v = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if v is None:
        raise HTTPException(404, "Version not found")
    return v


async def approve_version(db: AsyncSession, vid: uuid.UUID, who: str, note: str = "") -> VaultAssetVersion:
    v = await get_version(db, vid, lock=True)   # INT-R010: serialised with Vault intake
    if v.erp_status != "pending_approval":
        raise HTTPException(409, f"Only a version waiting for approval can be approved (now: {v.erp_status}).")
    if v.vault_status != "approved":
        raise HTTPException(409, "The Vault no longer lists this version as approved. Re-publish it in the Vault first.")
    if not v.storage_key or not blob_path(v.storage_key).is_file():
        raise HTTPException(409, "The file is not downloaded and verified yet. Try again after the next sync.")
    if _sha_file(blob_path(v.storage_key)) != v.sha256:   # INT-137: the stored copy must still be the published bytes
        v.erp_status, v.storage_key = "checksum_failed", None
        await db.flush()
        raise HTTPException(409, "The stored file no longer matches its checksum. It was not activated.")
    # INT-N011: approvals of one slot take turns (a second one sees the first one's activation)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(company_id::text || :k, 0)) FROM vault_asset_versions "
                          "WHERE id = :i"), {"k": f"|vault-slot|{v.kind}|{v.sku or ''}|{v.slot or ''}", "i": v.id})
    # a newer revision the Vault approved after its last word on this one wins (the Vault retires this one next). A revision the
    # Vault re-approved later than the newer one (deliberate reactivation) may be approved again.
    newer = (await db.execute(select(VaultAssetVersion.revision).where(
        VaultAssetVersion.vault_asset_id == v.vault_asset_id, VaultAssetVersion.revision > v.revision,
        VaultAssetVersion.vault_status == "approved", VaultAssetVersion.last_event_seq > v.last_event_seq).limit(1))).scalar()
    if newer is not None:
        raise HTTPException(409, f"A newer revision ({newer}) of this asset is approved in the Vault; this older one cannot become active.")
    same_slot = and_(VaultAssetVersion.erp_status == "active", VaultAssetVersion.kind == v.kind, VaultAssetVersion.id != v.id,
                     VaultAssetVersion.sku == v.sku if v.sku is not None else VaultAssetVersion.sku.is_(None),
                     VaultAssetVersion.slot == v.slot if v.slot is not None else VaultAssetVersion.slot.is_(None))
    for old in (await db.execute(select(VaultAssetVersion).where(same_slot))).scalars():
        old.erp_status, old.erp_decision_note, old.updated_at = "superseded", f"superseded by revision {v.revision}", _now()
    await db.flush()                    # superseded first: one active version per slot is a unique index
    v.erp_status, v.erp_decided_by, v.erp_decided_at = "active", who, _now()
    v.erp_decision_note, v.updated_at = (note[:400] or None), _now()
    await db.flush()
    return v


async def reject_version(db: AsyncSession, vid: uuid.UUID, who: str, note: str) -> VaultAssetVersion:
    v = await get_version(db, vid, lock=True)
    if v.erp_status not in ("pending_approval", "checksum_failed"):
        raise HTTPException(409, f"Only a version waiting for approval can be rejected (now: {v.erp_status}).")
    if not note.strip():
        raise HTTPException(422, "A reason is required")
    v.erp_status, v.erp_decided_by, v.erp_decided_at = "rejected", who, _now()
    v.erp_decision_note, v.updated_at = note[:400], _now()
    await db.flush()
    return v


def version_out(v: VaultAssetVersion) -> dict:
    return {"id": str(v.id), "vault_version_id": v.vault_version_id, "vault_asset_id": v.vault_asset_id, "revision": v.revision,
            "sku": v.sku, "packaging_item_code": v.packaging_item_code, "kind": v.kind, "slot": v.slot, "sha256": v.sha256,
            "size": v.size, "mime": v.mime, "vault_status": v.vault_status, "vault_approver": v.vault_approver,
            "erp_status": v.erp_status, "erp_decided_by": v.erp_decided_by,
            "erp_decided_at": v.erp_decided_at.isoformat() if v.erp_decided_at else None, "erp_decision_note": v.erp_decision_note,
            "content_verified": bool(v.storage_key), "created_at": v.created_at.isoformat() if v.created_at else None}


async def active_media(db: AsyncSession, sku: Optional[str]) -> list[VaultAssetVersion]:
    """What product pages, CONNECT and the Shop show: only versions a manager approved in ERP."""
    q = select(VaultAssetVersion).where(VaultAssetVersion.erp_status == "active")
    if sku:
        q = q.where(VaultAssetVersion.sku == sku)
    return list((await db.execute(q.order_by(VaultAssetVersion.kind, VaultAssetVersion.slot))).scalars())


# ── SKU push (ERP is the SKU master) ───────────────────────────────────────────────────────────────────
async def push_skus(db: AsyncSession) -> dict:
    from app.models.master import Product
    prods = (await db.execute(select(Product).order_by(Product.sku))).scalars().all()
    rows = [{"sku": p.sku, "name": p.name, "status": "active" if p.is_active else "discontinued",
             "data": {"barcode": p.barcode, "category": getattr(p.category, "value", p.category)}} for p in prods]
    for i in range(0, len(rows), 500):
        r = await _call("PUT", "/v1/skus", json={"skus": rows[i:i + 500]})
        if r.status_code != 200:
            raise VaultError(502, f"Vault refused the SKU list ({r.status_code})")
    (await state(db)).last_sku_push_at = _now()
    return {"skus": len(rows)}


async def register_webhook(db: AsyncSession) -> dict:
    """Make sure the Vault pushes its signed events to this ERP (the feed poll stays as fallback). Idempotent."""
    secret = settings.BRAND_VAULT_WEBHOOK_SECRET
    base = (settings.PUBLIC_APP_URL or "").rstrip("/")
    if not secret or len(secret) < 16 or not base.startswith(("http://", "https://")):
        return {"registered": False, "reason": "webhook secret (16+ characters) and PUBLIC_APP_URL are needed"}
    url = f"{base}/api/v1/public/brand-vault/webhook"
    r = await _call("GET", "/v1/webhooks")
    if r.status_code == 200 and any(w["url"] == url and w["active"] for w in r.json()):
        return {"registered": True, "new": False}
    r = await _call("POST", "/v1/webhooks", json={"url": url, "secret": secret,
                                                  "events": ["asset_version.published", "asset_version.retired", "request.created",
                                                             "request.updated", "sku.discontinued"]})
    if r.status_code != 201:
        raise VaultError(502, f"Vault refused the webhook registration ({r.status_code})")
    return {"registered": True, "new": True}


# ── requests ERP -> Vault ───────────────────────────────────────────────────────────────────────────
def request_out(r: VaultRequest, versions: Optional[dict[int, VaultAssetVersion]] = None) -> dict:
    dv = (versions or {}).get(r.delivered_vault_version_id) if r.delivered_vault_version_id else None
    return {"id": str(r.id), "type": r.type, "sku": r.sku, "due_date": r.due_date.isoformat() if r.due_date else None,
            "requester": r.requester, "status": r.status, "notes": r.notes, "source": r.source,
            "vault_request_id": r.vault_request_id, "push_pending": r.push_pending, "reject_reason": r.reject_reason,
            "delivered_vault_version_id": r.delivered_vault_version_id,
            "delivered_version": version_out(dv) if dv else None,
            "created_at": r.created_at.isoformat() if r.created_at else None}


async def create_request(db: AsyncSession, *, type: str, sku: Optional[str], due_date: Optional[date], requester: str,
                         notes: str = "", payload: Optional[dict] = None, source: str = "manual",
                         trigger_key: Optional[str] = None) -> Optional[VaultRequest]:
    """Create the request locally (always) and push it to the Vault (best effort; retried by the sync). A trigger_key makes an
    automatic request idempotent: the same key returns None instead of a second request."""
    if type not in REQUEST_TYPES:
        raise HTTPException(422, f"type must be one of {', '.join(REQUEST_TYPES)}")
    if trigger_key and (await db.execute(select(VaultRequest.id).where(VaultRequest.trigger_key == trigger_key))).first():
        return None
    r = VaultRequest(type=type, sku=sku, due_date=due_date, requester=requester, notes=notes, payload=payload or {},
                     source=source, trigger_key=trigger_key, status="open", push_pending=True)
    db.add(r)
    await db.flush()
    await push_request(db, r)
    return r


async def push_request(db: AsyncSession, r: VaultRequest) -> bool:
    if not configured():
        return False
    try:
        resp = await _call("POST", "/v1/requests", json={
            "type": r.type, "sku": r.sku, "due_date": r.due_date.isoformat() if r.due_date else None,
            "requester": r.requester, "notes": r.notes, "erp_ref": str(r.id), "payload": r.payload})
    except VaultError:
        return False
    if resp.status_code in (200, 201):
        r.vault_request_id, r.push_pending = resp.json()["id"], False
        return True
    log.warning("brand vault refused request %s: %s", r.id, resp.status_code)
    return False


async def push_pending_requests(db: AsyncSession) -> int:
    rows = (await db.execute(select(VaultRequest).where(VaultRequest.push_pending.is_(True)).limit(100))).scalars().all()
    n = 0
    for r in rows:
        n += 1 if await push_request(db, r) else 0
    return n


async def decide_request(db: AsyncSession, rid: uuid.UUID, decision: str, reason: str = "") -> VaultRequest:
    r = (await db.execute(select(VaultRequest).where(VaultRequest.id == rid))).scalar_one_or_none()
    if r is None:
        raise HTTPException(404, "Request not found")
    allowed = {"accepted": ("delivered",), "rejected": ("delivered",), "open": ("rejected",)}
    if decision not in allowed:
        raise HTTPException(422, "decision must be accepted, rejected or open")
    if r.status not in allowed[decision]:
        raise HTTPException(409, f"A request that is {r.status} cannot become {decision}.")
    if decision == "rejected" and not reason.strip():
        raise HTTPException(422, "A reason is required")
    if r.vault_request_id is None and not await push_request(db, r):
        raise VaultError(503, "The request has not reached the Vault yet. Try again when the Vault is reachable.")
    resp = await _call("PATCH", f"/v1/requests/{r.vault_request_id}", json={"status": decision, "reject_reason": reason or None})
    if resp.status_code != 200:
        raise VaultError(502, f"Vault refused the update ({resp.status_code})")
    r.status, r.updated_at = decision, _now()
    if decision == "rejected":
        r.reject_reason = reason[:400]
    return r


# ── reconciliation (ERP / CONNECT / Shop / Vault) ─────────────────────────────────────────────────────
async def reconcile(db: AsyncSession) -> dict:
    """ERP vs Vault. New differences become open VaultMismatch rows and notify the responsible manager (marketing.approve)."""
    from app.models.master import Product
    products = {p.sku: p for p in (await db.execute(select(Product))).scalars()}
    versions = (await db.execute(select(VaultAssetVersion))).scalars().all()
    found: list[VaultMismatch] = []

    async def add(*a, **k):
        m = await _mismatch(db, *a, **k)
        if m:
            found.append(m)

    vault_skus: Optional[dict] = None
    if configured():
        try:
            r = await _call("GET", "/v1/skus", params={"limit": 5000})
            if r.status_code == 200:
                vault_skus = {s["sku"]: s for s in r.json()}
        except VaultError:
            vault_skus = None
    if vault_skus is not None:
        for sku, p in products.items():
            vs = vault_skus.get(sku)
            if vs is None:
                await add("sku_missing_in_vault", sku, "warning", {"erp_name": p.name})
                continue
            if vs["name"] != p.name:
                await add("name_mismatch", sku, "warning", {"erp": p.name, "vault": vs["name"]})
            if (vs["status"] == "active") != bool(p.is_active):
                await add("status_mismatch", sku, "warning", {"erp_active": bool(p.is_active), "vault": vs["status"]})
        for sku, vs in vault_skus.items():
            if sku not in products:
                await add("vault_sku_unknown_to_erp", sku, "warning", {"vault_name": vs["name"]})
    now = _now()
    active_packshot = {v.sku for v in versions if v.erp_status == "active" and v.kind in PACKSHOT_KINDS}
    for v in versions:
        if v.sku and v.sku not in products:
            await add("asset_for_unknown_sku", v.sku, "warning", {"vault_version_id": v.vault_version_id, "kind": v.kind})
        if v.erp_status == "pending_approval" and v.created_at and now - v.created_at > timedelta(days=APPROVAL_OVERDUE_DAYS):
            await add("approval_overdue", v.sku, "info", {"vault_version_id": v.vault_version_id, "kind": v.kind, "revision": v.revision})
        if v.erp_status == "active":
            if v.vault_status == "retired" and not (v.vault_retired_reason or "").startswith("superseded"):
                await add("active_but_retired_in_vault", v.sku, "warning", {"vault_version_id": v.vault_version_id})
            if not v.storage_key or not blob_path(v.storage_key).is_file() or _sha_file(blob_path(v.storage_key)) != v.sha256:
                await add("local_file_changed", v.sku, "critical", {"vault_version_id": v.vault_version_id, "expected": v.sha256})
    for sku, p in products.items():
        if p.is_active and sku not in active_packshot:
            await add("no_active_packshot", sku, "info", {})
    if found:
        crit = sum(m.severity == "critical" for m in found)
        await _notify(db, "Brand Vault reconciliation found differences",
                      f"{len(found)} new difference(s) ({crit} critical) between ERP, the product cards and the Brand Vault. "
                      "Open Brand Vault > Differences to decide.", "reconcile")
    return {"new": len(found), "vault_checked": vault_skus is not None}


def _dec(x) -> Optional[Decimal]:
    try:
        return None if x is None else Decimal(str(x)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


CARD_SOURCES = ("connect", "shop", "shopify", "woocommerce", "jumia")
PUBLISHED_SOURCES = ("connect", "shopify", "woocommerce", "jumia")   # the channels the ERP itself publishes product cards to
ALL_FIELDS = frozenset({"name", "price", "image", "listing"})


async def reconcile_cards(db: AsyncSession, source: str, cards: list[dict], fields=frozenset({"name", "price", "image"}),
                          price_basis: str = "selling", expected_skus: Optional[set] = None,
                          expected_stock: Optional[dict] = None) -> dict:
    """Compare a product card list [{sku, name, price, image_sha256}] of CONNECT, the Shop or a web-shop channel with ERP (name, price)
    and the active Vault media (image). Name/price/stock belong to ERP, images to the Vault: any difference is reported, never corrected.
    `fields` limits the comparison to what the channel really carries ("listing" also reports a listed product that is no longer active).
    `price_basis` "rrp" compares against the company RRP (dealer tier / retail prices are never compared) and skips a card or product without one.
    M60 INT-R013: a SKU carried by more than one card is card_duplicate_sku; a SKU of `expected_skus` (what the channel should list) without
    any card is card_missing. INT-N014: an active ERP product listed although the channel should not carry it is card_unexpected_listing;
    with "stock" in `fields`, a listed quantity other than `expected_stock` (what the ERP offers for sale) is card_stock_mismatch."""
    from collections import Counter

    from app.models.dealer_network import DealerPriceGuide
    from app.models.master import Product
    if source not in CARD_SOURCES:
        raise HTTPException(422, "source must be connect, shop, shopify, woocommerce or jumia")
    products = {p.sku: p for p in (await db.execute(select(Product))).scalars()}
    rrp = ({g.product_id: g.rrp for g in (await db.execute(select(DealerPriceGuide))).scalars()} if price_basis == "rrp" else {})
    packshots = {v.sku: v for v in await active_media(db, None) if v.kind in PACKSHOT_KINDS and v.sku}
    new = 0
    for c in cards:
        sku, p = c.get("sku"), products.get(c.get("sku"))
        found: list[tuple[str, str, dict]] = []
        if p is None:
            found.append(("card_unknown_sku", "warning", {"card_name": c.get("name")}))
        else:
            if "listing" in fields and not p.is_active:
                found.append(("card_inactive_product", "warning", {"erp_active": False}))
            elif "listing" in fields and expected_skus is not None and sku not in expected_skus:
                found.append(("card_unexpected_listing", "warning", {"mapped_to_channel": False}))
            if ("stock" in fields and expected_stock is not None and sku in expected_stock and c.get("stock") is not None
                    and _dec(c.get("stock")) != Decimal(expected_stock[sku])):
                found.append(("card_stock_mismatch", "warning", {"erp": expected_stock[sku], "card": str(_dec(c.get("stock")))}))
            if "name" in fields and (c.get("name") or "") != p.name:
                found.append(("card_name_mismatch", "warning", {"erp": p.name, "card": c.get("name")}))
            expected = _dec(rrp.get(p.id)) if price_basis == "rrp" else _dec(p.selling_price)
            if "price" in fields and (price_basis != "rrp" or (expected is not None and c.get("price") is not None)) and _dec(c.get("price")) != expected:
                found.append(("card_price_mismatch", "critical", {"erp": str(expected), "card": str(_dec(c.get("price")))}))
            ps = packshots.get(sku)
            img = (c.get("image_sha256") or "").lower() or None
            if "image" in fields and ps and img != ps.sha256:
                found.append(("card_image_mismatch", "warning", {"erp_active": ps.sha256, "card": img}))
            if "image" in fields and not ps and img:
                found.append(("card_image_not_approved", "warning", {"card": img}))
        for kind, sev, d in found:
            if await _mismatch(db, kind, sku, sev, d, source=source):
                new += 1
    seen = Counter(c.get("sku") for c in cards if c.get("sku"))
    whole = [(sku, "card_duplicate_sku", {"cards": n}) for sku, n in sorted(seen.items()) if n > 1]
    whole += [(sku, "card_missing", {"expected": True}) for sku in sorted((expected_skus or set()) - set(seen))]
    for sku, kind, d in whole:
        if await _mismatch(db, kind, sku, "warning", d, source=source):
            new += 1
    if new:
        await _notify(db, f"{source.title()} product cards differ from ERP / Brand Vault",
                      f"{new} new difference(s). Open Brand Vault > Differences to decide.", source)
    return {"cards": len(cards), "new": new}


# ── the cards the ERP publishes outward (INT-163): CONNECT's dealer catalogue and the web-shop channels ─────────────────────
async def connect_cards(db: AsyncSession) -> list[dict]:
    """What CONNECT's dealer catalogue shows per active product: SKU, name, the company RRP (the consumer price; the dealer's own tier /
    retail price is never part of a card) and the active Vault packshot."""
    from app.models.dealer_network import DealerPriceGuide
    from app.models.master import Product
    guides = {g.product_id: g.rrp for g in (await db.execute(select(DealerPriceGuide))).scalars()}
    packs = {v.sku: v.sha256 for v in await active_media(db, None) if v.kind in PACKSHOT_KINDS and v.sku}
    prods = (await db.execute(select(Product).where(Product.is_active.is_(True)).order_by(Product.sku))).scalars().all()
    return [{"sku": p.sku, "name": p.name, "price": str(guides[p.id]) if guides.get(p.id) is not None else None,
             "image_sha256": packs.get(p.sku)} for p in prods]


async def channel_cards(db: AsyncSession, platform: str) -> tuple[list[dict], frozenset]:
    """The listing data the ERP sends to a web-shop channel, from its product mappings: Shopify and WooCommerce get stock only, Jumia also
    the selling price when JUMIA_PUSH_PRICE is on. A mapping whose ERP product is gone or inactive is reported."""
    from app.models.integrations import EcommerceProductMapping
    from app.models.master import Product
    maps = (await db.execute(select(EcommerceProductMapping).where(EcommerceProductMapping.source_platform == platform))).scalars().all()
    prods = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_([m.product_id for m in maps if m.product_id])))).scalars()} if maps else {}
    push_price = platform == "JUMIA" and bool(settings.JUMIA_PUSH_PRICE)
    cards = []
    for m in maps:
        p = prods.get(m.product_id) if m.product_id else None
        cards.append({"sku": p.sku if p else (m.external_sku or m.external_product_id), "name": None, "active": bool(p and p.is_active),
                      "price": str(p.selling_price) if p is not None and push_price and p.selling_price is not None else None})
    return cards, frozenset({"listing", "price"} if push_price else {"listing"})


async def _live_listing(platform: str) -> Optional[list[dict]]:
    """M60 INT-R012: the SKUs the channel really lists, read back from the channel: [{sku, stock}]. None = it cannot be read back (not
    set up, or no read API in the ERP: Jumia). A read failure raises (the channel's result shows the error; nothing is assumed).
    INT-N014: WooCommerce also reports each item's stock (when it manages stock). Shopify's variant quantity is the sum over all
    locations while the ERP sets one location, so it is not compared (stock None)."""
    from app.services import ecommerce_platforms as ep
    p = ep.get(platform)
    if platform not in ("SHOPIFY", "WOOCOMMERCE") or p is None or not p.configured():
        return None
    client = p.client()
    try:
        items = await (client.variants() if platform == "SHOPIFY" else client.stock_keepers())
    finally:
        await client.aclose()
    out = []
    for i in items:
        sku = (i.get("sku") or "").strip()
        if sku:
            out.append({"sku": sku, "stock": i.get("stock") if platform == "WOOCOMMERCE" and i.get("manage_stock") else None})
    return out


async def _expected_stock(db: AsyncSession, platform: str) -> Optional[dict]:
    """INT-N014: what the ERP offers the channel for sale per SKU (the quantity its stock push sends); None without a stock warehouse."""
    from app.models.master import Product
    from app.services.ecommerce_import import available_by_product
    wh = getattr(settings, f"{platform}_WAREHOUSE_ID", "") or ""
    try:
        wid = uuid.UUID(wh)
    except ValueError:
        return None
    avail = await available_by_product(db, wid)
    return {p.sku: int(Decimal(str(avail.get(p.id, 0)))) for p in (await db.execute(select(Product))).scalars()}


async def reconcile_published(db: AsyncSession, sources=PUBLISHED_SOURCES, builders: Optional[dict] = None) -> dict:
    """Compare the cards the ERP publishes (see above) with ERP and the Brand Vault, for the current company. Idempotent: a difference is
    raised once (fingerprint), a decided one is not raised again. `builders` lets a test swap a channel's card source.
    M60 INT-R012: Shopify and WooCommerce are read back (what the shop really lists: unknown, inactive, duplicate and missing SKUs);
    `read_back` says what each result is based on: "live" (the channel's own answer), "erp_database" (CONNECT reads the ERP's own
    tables) or "not_available" (only what the ERP sent: Jumia has no read API here, or the channel is not set up)."""
    out: dict[str, Any] = {}
    for src in sources:
        try:
            expected, stock, read_back = None, None, "not_available"
            if builders and src in builders:
                cards, fields, basis = await builders[src](db)
            elif src == "connect":
                cards, fields, basis, read_back = await connect_cards(db), frozenset({"name", "price", "image"}), "rrp", "erp_database"
            else:
                cards, fields = await channel_cards(db, src.upper())
                basis = "selling"
                live = await _live_listing(src.upper())
                if live is not None:
                    expected = {c["sku"] for c in cards if c.get("active")}
                    if any(i["stock"] is not None for i in live):
                        stock = await _expected_stock(db, src.upper())
                    cards = [{"sku": i["sku"], "name": None, "price": None, "stock": i["stock"]} for i in live]
                    fields, read_back = frozenset({"listing", "stock"} if stock is not None else {"listing"}), "live"
            out[src] = {**await reconcile_cards(db, src, cards, fields, basis, expected, stock), "read_back": read_back}
        except Exception as e:  # noqa: BLE001 - one channel never stops the others
            log.exception("published card reconcile failed for %s", src)
            out[src] = {"error": type(e).__name__}
    return out


async def decide_mismatch(db: AsyncSession, mid: uuid.UUID, decision: str, note: str, who: str) -> VaultMismatch:
    if decision not in ("accept_erp", "accept_vault", "fix_in_source", "dismiss"):
        raise HTTPException(422, "decision must be accept_erp, accept_vault, fix_in_source or dismiss")
    m = (await db.execute(select(VaultMismatch).where(VaultMismatch.id == mid))).scalar_one_or_none()
    if m is None:
        raise HTTPException(404, "Difference not found")
    if m.status != "open":
        raise HTTPException(409, "Already decided")
    m.status = "dismissed" if decision == "dismiss" else "resolved"
    m.decision, m.decision_note, m.decided_by, m.decided_at = decision, note[:400], who, _now()
    await db.flush()                    # INT-N013: the decision is what the next intake checks against (no autoflush)
    return m


def mismatch_out(m: VaultMismatch) -> dict:
    return {"id": str(m.id), "sku": m.sku, "kind": m.kind, "severity": m.severity, "source": m.source, "details": m.details,
            "status": m.status, "decision": m.decision, "decision_note": m.decision_note, "decided_by": m.decided_by,
            "created_at": m.created_at.isoformat() if m.created_at else None}


# ── automatic requests (task 3) ──────────────────────────────────────────────────────────────────────
async def trigger_image_needed(db: AsyncSession) -> int:
    """Active SKU with no active/pending packshot and no open image request -> ask the Vault for one."""
    from app.models.master import Product
    have = {v.sku for v in (await db.execute(select(VaultAssetVersion).where(
        VaultAssetVersion.kind.in_(PACKSHOT_KINDS), VaultAssetVersion.erp_status.in_(("active", "pending_approval"))))).scalars()}
    n = 0
    for p in (await db.execute(select(Product).where(Product.is_active.is_(True)).order_by(Product.sku))).scalars():
        if p.sku in have:
            continue
        if (await db.execute(select(VaultRequest.id).where(
                VaultRequest.sku == p.sku, VaultRequest.type.in_(("image_needed", "packshot_photo")),
                VaultRequest.status.in_(("open", "in_progress", "delivered"))))).first():
            continue
        gen = (await db.execute(select(func.count()).select_from(VaultRequest).where(
            VaultRequest.sku == p.sku, VaultRequest.source == "trigger", VaultRequest.type == "image_needed"))).scalar() or 0
        if await create_request(db, type="image_needed", sku=p.sku, due_date=date.today() + timedelta(days=14), requester="system",
                                notes="New SKU without an approved packshot", source="trigger",
                                trigger_key=f"image_needed:{p.sku}:{gen + 1}"):
            n += 1
    return n


async def on_sku_discontinued(db: AsyncSession, sku: str, requester: str = "system") -> int:
    """SKU discontinued: its active assets stop being used in ERP/CONNECT/Shop (kept in history) and the Vault is asked to retire them."""
    vs = (await db.execute(select(VaultAssetVersion).where(
        VaultAssetVersion.sku == sku, VaultAssetVersion.erp_status == "active"))).scalars().all()
    for v in vs:
        v.erp_status, v.erp_decided_by, v.erp_decided_at = "retired", requester, _now()
        v.erp_decision_note, v.updated_at = "SKU discontinued", _now()
    r = await create_request(db, type="retire_assets", sku=sku, due_date=None, requester=requester, notes="SKU discontinued in ERP",
                             source="trigger", trigger_key=f"retire_assets:{sku}")
    return len(vs) + (1 if r else 0)


async def on_packaging_release_approved(db: AsyncSession, sku: str, packaging_item_code: Optional[str],
                                        revision: str) -> Optional[VaultRequest]:
    """Call when a PackLab packaging release is approved for a SKU: asks the Vault for updated packaging artwork."""
    return await create_request(db, type="packaging_artwork_update", sku=sku, due_date=date.today() + timedelta(days=14),
                                requester="system", notes=f"PackLab packaging release {revision} approved", source="trigger",
                                payload={"packaging_item_code": packaging_item_code, "revision": revision},
                                trigger_key=f"packaging_artwork_update:{sku}:{packaging_item_code}:{revision}")


async def on_claims_changed(db: AsyncSession, sku: str, claims_digest: str) -> Optional[VaultRequest]:
    """Call when the approved claims of a SKU change (FormuLab release import): asks the Vault for updated label text."""
    return await create_request(db, type="label_text_update", sku=sku, due_date=date.today() + timedelta(days=14),
                                requester="system", notes="Approved claims changed", source="trigger",
                                payload={"claims_digest": claims_digest}, trigger_key=f"label_text_update:{sku}:{claims_digest[:16]}")


async def request_label_text_update(db: AsyncSession, product_id, change: dict) -> Optional[VaultRequest]:
    """The approved claims of a product changed (claims_service, FormuLab release): ask the Vault for the updated label text. One request
    per SKU and claim state (claim keys + status + version), so repeating the same change creates nothing new; the Vault receives the ERP
    request id as `erp_ref`. A request the Vault could not take yet stays `push_pending` and is retried by the sync."""
    from app.models.master import Product
    from app.models.product_claims import ProductClaim
    product = await db.get(Product, product_id)
    if product is None:
        return None
    claims = (await db.execute(select(ProductClaim).where(ProductClaim.product_id == product_id).order_by(ProductClaim.claim_key))).scalars().all()
    digest = hashlib.sha256(json.dumps([[c.claim_key, c.status, c.version] for c in claims]).encode()).hexdigest()
    approved = [{"claim": c.claim_text, "detail": c.status_detail, "conditions": c.conditions or []} for c in claims if c.status == "approved"]
    return await create_request(
        db, type="label_text_update", sku=product.sku, due_date=date.today() + timedelta(days=14), requester="system",
        notes=f"Approved claims changed: added {len(change.get('added', []))}, changed {len(change.get('changed', []))}, "
              f"withdrawn {len(change.get('withdrawn', []))}", source="trigger",
        payload={"claims_digest": digest, "approved_claims": approved, "added": change.get("added", []),
                 "changed": change.get("changed", []), "withdrawn": change.get("withdrawn", [])},
        trigger_key=f"label_text_update:claims:{product.sku}:{digest[:16]}")


async def scan_triggers(db: AsyncSession) -> dict:
    """Thin scan over events other modules already record, so those modules need no change: approved PackLab specs, FormuLab
    release imports with changed approved claims, products that became inactive. Idempotent through trigger keys."""
    from sqlalchemy import text

    from app.models.master import Product
    out = {"image_needed": await trigger_image_needed(db), "packaging": 0, "claims": 0, "discontinued": 0}
    rows = (await db.execute(text(
        "SELECT DISTINCT p.sku, m.code, s.source_revision_id FROM packaging_specs s JOIN materials m ON m.id = s.material_id "
        "JOIN advanced_bom_lines l ON l.item_id = s.material_id JOIN advanced_boms b ON b.id = l.bom_id "
        "JOIN products p ON p.id = b.product_id WHERE s.status = 'APPROVED'"))).all()
    for sku, code, rev in rows:
        if await on_packaging_release_approved(db, sku, code, rev):
            out["packaging"] += 1
    rel = (await db.execute(text(
        "SELECT p.sku, i.approved_claims FROM formula_release_imports i JOIN products p ON p.id = i.product_id "
        # a product whose claims are kept in product_claims asks for its label text through request_label_text_update (no second request)
        "WHERE i.approved_claims IS NOT NULL AND NOT EXISTS (SELECT 1 FROM product_claims c WHERE c.product_id = i.product_id) "
        "ORDER BY p.sku, i.released_at"))).all()
    last: dict[str, str] = {}
    for sku, claims in rel:
        digest = hashlib.sha256(json.dumps(claims, sort_keys=True).encode()).hexdigest()
        if sku in last and last[sku] != digest and await on_claims_changed(db, sku, digest):   # a CHANGE vs the previous release
            out["claims"] += 1
        last[sku] = digest
    for sku in (await db.execute(select(VaultAssetVersion.sku).where(
            VaultAssetVersion.erp_status == "active", VaultAssetVersion.sku.is_not(None)).distinct())).scalars().all():
        pr = (await db.execute(select(Product).where(Product.sku == sku))).scalar_one_or_none()
        if pr is not None and not pr.is_active:
            out["discontinued"] += await on_sku_discontinued(db, sku)
    return out


CARDS_EVERY_S = 3 * 3600
_cards_last: dict[Any, float] = {}


def _cards_due(db: AsyncSession) -> bool:
    """The published cards are compared every few hours per company (the sync loop itself runs every few minutes). Per process; a restart
    only means one extra, idempotent comparison."""
    from app.core.tenant_context import current_company_id
    key, now = current_company_id.get(), time.monotonic()
    if now - _cards_last.get(key, -CARDS_EVERY_S) < CARDS_EVERY_S:
        return False
    _cards_last[key] = now
    return True


async def run_cycle(db: AsyncSession) -> dict:
    """One sync: SKU push, feed poll, retry of pending downloads/requests, triggers, reconciliation. Safe to repeat."""
    if not configured():
        return {"configured": False}
    out: dict[str, Any] = {"configured": True}
    if _cards_due(db):
        try:
            out["published_cards"] = await reconcile_published(db)
        except Exception:  # noqa: BLE001
            log.exception("published card reconcile failed")
    for name, fn in (("sku_push", push_skus), ("webhook", register_webhook), ("feed", poll_feed), ("downloads", retry_downloads),
                     ("requests_pushed", push_pending_requests), ("triggers", scan_triggers), ("reconcile", reconcile)):
        try:
            out[name] = await fn(db)
        except VaultError as e:
            out[name] = {"error": str(e.detail)}
            (await state(db)).last_error = str(e.detail)[:400]
    return out


async def run_brand_vault_sync(interval: float = 300.0) -> None:
    """Background loop: once per company every few minutes (the webhook is the fast path, this is the fallback)."""
    import asyncio

    from app.core.tenant_context import each_company
    from app.db.session import AsyncSessionLocal
    while True:
        async for _company in each_company():
            try:
                async with AsyncSessionLocal() as db:
                    if configured():
                        await run_cycle(db)
                        await db.commit()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("brand vault sync failed")
        await asyncio.sleep(interval)
