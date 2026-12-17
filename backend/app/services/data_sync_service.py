"""M45.S01.T011 no-code data sync and transformation; M50.S01.T009 extends it to every ERP object (see m50_sync_registry).

A sync maps source fields to ERP fields with typed, whitelisted transformations (no code, no SQL, no regex from
users). IN syncs read an uploaded CSV/JSON, a JSON endpoint (through provider_http egress) or a webhook body; OUT
syncs send changed ERP rows to a JSON endpoint. Every run can be a dry run (diff only). Conflicts follow the sync's
rule (source wins / target wins / skip), unchanged source rows are skipped by hash (incremental), keys that vanished
from a full source are deletes (ignored or deactivated), failed HTTP pulls/pushes are retried, any finished run can be
rolled back from its before-images, and a run's input can be replayed. Mapping changes create a new version.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from contextlib import asynccontextmanager
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.data_sync import DataQualitySnapshot, SyncDefinition, SyncRun, SyncState
from app.services import m50_sync_registry as reg

TARGETS: dict[str, dict] = {
    "customers": {"model": ("app.models.sales", "Customer"), "key": "code", "perm": ("sales.edit", "sales.create"),
                  "fields": {"code": "text", "name": "text", "email": "email", "phone": "phone", "city": "text", "country": "text",
                             "region": "text", "segment": "text", "address": "text", "tax_id": "text", "currency": "text",
                             "payment_terms_days": "integer", "credit_limit": "number", "is_active": "bool"},
                  "view_perm": ("sales.view_all", "sales.view"),
                  "required": ["code", "name"], "defaults": {"currency": "KES"}},
    "crm_contacts": {"model": ("app.models.crm", "CRMContact"), "key": "email", "perm": ("crm.edit", "crm.edit_all"),
                     "fields": {"email": "email", "full_name": "text", "phone": "phone", "job_title": "text", "language": "text"},
                     "view_perm": ("crm.view_all", "crm.view"),
                     "required": ["email", "full_name"], "defaults": {}},
}
TARGETS.update(reg.EXTRA_TARGETS)
CONTROLLED_FIELDS = {"credit_limit", "payment_terms_days", "tax_id", "is_active"} | reg.EXTRA_CONTROLLED   # commercial controls: admin-run syncs only
TRANSFORMS = {"trim", "upper", "lower", "title", "phone_ke", "email", "number", "integer", "bool", "date", "default", "map",
              "prefix", "suffix", "concat", "truncate"}
MAX_INPUT_KEEP = 5000
# M59 INT-004/012: run statuses. DONE (pre-M59) is read as SUCCESS / PARTIAL_SUCCESS by the 20270112_0170 migration.
RUN_STATUSES = ("SUCCESS", "PARTIAL_SUCCESS", "FAILED", "RETRY_PENDING", "QUARANTINED", "CANCELLED", "ROLLED_BACK")
ROLLBACKABLE = ("SUCCESS", "PARTIAL_SUCCESS")


MAX_STORE_ROWS = 500_000                 # beyond this a run keeps only a truncated flag + original count (replay is refused)
MAX_BLOB_BYTES = 64 * 1024 * 1024


def snapshot_of(sync) -> dict:
    """The mapping a run used, kept on the run so a replay can use it even after the sync's mapping changed."""
    return {"version": sync.version, "mapping": sync.mapping, "conflict_rule": sync.conflict_rule, "delete_mode": sync.delete_mode}


class _SyncView:
    """A sync definition seen through a stored mapping snapshot (never written back to the database)."""
    def __init__(self, sync, snap: dict):
        self._s, self._o = sync, snap

    def __getattr__(self, k):
        return self._o[k] if k in self._o else getattr(self._s, k)


def snapshot_for_replay(sync: SyncDefinition, run: SyncRun) -> dict:
    """Original mapping version of `run`: its stored snapshot, else the matching entry of the sync's history, else the current
    mapping when the version is unchanged. Anything else is refused (no silent use of a different mapping)."""
    if run.mapping_snapshot:
        return run.mapping_snapshot
    if run.version == sync.version:
        return snapshot_of(sync)
    for h in sync.history or []:
        if h.get("version") == run.version:
            return {"version": h["version"], "mapping": h["mapping"], "conflict_rule": h.get("conflict_rule", sync.conflict_rule),
                    "delete_mode": h.get("delete_mode", sync.delete_mode)}
    raise SyncError(409, f"Mapping version {run.version} of this run is no longer available; re-run with the current mapping instead.")


def _canon(rows: list) -> bytes:
    return json.dumps(rows, sort_keys=True, default=str, separators=(",", ":")).encode()


def store_input(run: SyncRun, rows: list[dict]) -> None:
    """Keep the run's input: the first MAX_INPUT_KEEP rows as JSON (display) and, above that, the complete input gzip-compressed
    with its sha256. Over the hard cap only a truncated flag and the original row count are kept."""
    import gzip
    run.input = rows[:MAX_INPUT_KEEP]
    run.input_rows = len(rows)
    canon = _canon(rows)
    run.input_sha256 = hashlib.sha256(canon).hexdigest()
    run.input_truncated = False
    if len(rows) > MAX_INPUT_KEEP:
        blob = gzip.compress(canon, 6) if len(rows) <= MAX_STORE_ROWS else None
        if blob is None or len(blob) > MAX_BLOB_BYTES:
            run.input_truncated = True
        else:
            run.input_blob = blob


async def purge_old_inputs(db: AsyncSession, days: Optional[int] = None) -> int:
    """M60 INT-R023: a run's stored input holds the source rows (customer phones, e-mails ...) for replay. It is kept
    SYNC_INPUT_RETENTION_DAYS (default 90) after the run finished, then dropped; the count and checksum stay, and a replay after that
    is refused honestly (load_input: "not stored"). Runs still going, waiting to resume or quarantined (INT-N005) keep their input.
    -> runs purged."""
    from sqlalchemy import or_, update
    keep = int(days if days is not None else settings.SYNC_INPUT_RETENTION_DAYS)
    if keep < 1:
        raise ValueError("retention days must be at least 1")
    res = await db.execute(update(SyncRun).where(
        SyncRun.finished_at < _now() - timedelta(days=keep), SyncRun.status.notin_(("RUNNING", "RETRY_PENDING", "QUARANTINED")),
        or_(SyncRun.input.isnot(None), SyncRun.input_blob.isnot(None))).values(input=None, input_blob=None)
        .execution_options(synchronize_session=False))
    return res.rowcount or 0


async def load_input(db: AsyncSession, run: SyncRun) -> list[dict]:
    """The complete input of a run for replay, verified against its sha256; refuses (never replays partially)."""
    import gzip
    if run.input_truncated:
        raise SyncError(409, f"This run's input ({run.input_rows} rows) was too large to keep, so it cannot be replayed. "
                             "Run the sync from its source again.")
    if run.input_rows is not None and run.input_rows > len(run.input or []):
        blob = (await db.execute(select(SyncRun.input_blob).where(SyncRun.id == run.id))).scalar_one_or_none()
        if not blob:
            raise SyncError(409, f"The full input ({run.input_rows} rows) of this run is not stored, so it cannot be replayed.")
        rows = json.loads(gzip.decompress(blob))
    else:
        rows = list(run.input or [])
        if run.input_rows is None:             # run from before M60: refuse when the stored list was capped
            processed = sum(int((run.counts or {}).get(k, 0) or 0) for k in ("create", "update", "unchanged", "skip", "error"))
            if len(rows) >= MAX_INPUT_KEEP and processed > len(rows):
                raise SyncError(409, f"Only the first {len(rows)} of {processed} rows of this run were kept, so it cannot be replayed.")
    if run.input_sha256 and hashlib.sha256(_canon(rows)).hexdigest() != run.input_sha256:
        raise SyncError(409, "The stored input of this run no longer matches its checksum; it cannot be replayed.")
    return rows


def _target_hash(ad, obj, vals: dict) -> str:
    """Fingerprint of the ERP record's current values for the synchronised fields (M60 INT-009/030)."""
    return hashlib.sha256(json.dumps({k: _jsonable(ad.get(obj, k)) for k in sorted(vals)}, sort_keys=True, default=str).encode()).hexdigest()


def final_status(counts: dict) -> str:
    """SUCCESS: no row errors. PARTIAL_SUCCESS: some rows landed, some errored. FAILED: every row errored."""
    err = int(counts.get("error", 0) or 0)
    if not err:
        return "SUCCESS"
    ok = sum(int(counts.get(k, 0) or 0) for k in ("create", "update", "unchanged", "skip"))
    return "PARTIAL_SUCCESS" if ok else "FAILED"


def _parse_key(sync: SyncDefinition, raw: dict, spec: dict) -> Optional[str]:
    """The row's key even when the row as a whole fails mapping/validation, so it still counts as 'seen' in a full snapshot."""
    for m in sync.mapping:
        if m.get("target") == spec["key"]:
            try:
                v = transform(raw.get(m.get("source")) if m.get("source") else None, m.get("transforms", []), raw)
            except (ValueError, TypeError, InvalidOperation):
                return None
            return str(v) if v not in (None, "") else None
    return None


class SyncError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


class SourceUnavailable(SyncError):
    """The inbound source could not be reached: transient, the run is retried later (RETRY_PENDING)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _model(target: str):
    import importlib
    mod, cls = TARGETS[target]["model"]
    return getattr(importlib.import_module(mod), cls)


def read_only_reason(spec: dict, target: str) -> str:
    return (f"{target} is read-only for synchronisation: {spec.get('why', 'it is never written by a sync')} "
            "Define an OUT (export) sync instead.")


def _cipher():
    from cryptography.fernet import Fernet
    key = hashlib.sha256(b"fmcg-erp:data-sync:v1\0" + settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(v: Optional[str]) -> Optional[str]:
    return _cipher().encrypt(v.encode()).decode() if v else None


def decrypt(v: Optional[str]) -> Optional[str]:
    return _cipher().decrypt(v.encode()).decode() if v else None


# ── who a sync runs as (M60 INT-031/032/033) ─────────────────────────────────

def check_run_permission(u, target: str, direction: str, mapping: list[dict]) -> None:
    """The user's right to run (or define) a sync on `target`: export needs the target's view/edit right, inbound write or
    propose needs its edit right; commercial-control fields need a CRM administrator. Raises SyncError."""
    from app.core.access_control import has_any_permission
    spec = TARGETS[target]
    if direction == "OUT":
        if not (u.is_superuser or has_any_permission(u, (*spec.get("view_perm", ()), *spec["perm"]))):
            raise SyncError(403, f"You may not export {target}.")
    elif spec.get("mode") == "read_only":
        raise SyncError(409, read_only_reason(spec, target))
    elif not (u.is_superuser or has_any_permission(u, spec["perm"])):
        raise SyncError(403, f"You may not change {target}.")
    guarded = {m["target"] for m in mapping} & CONTROLLED_FIELDS
    if guarded and not (u.is_superuser or has_any_permission(u, ("crm.edit_all",))):
        raise SyncError(403, f"This sync changes {', '.join(sorted(guarded))}: only CRM administrators may run it.")


async def authorize_owner(db: AsyncSession, sync: SyncDefinition):
    """Scheduled and webhook runs execute as the sync's creator, checked afresh at run time: the creator must still exist,
    be active and hold the target permission. Returns the loaded user or raises SyncError(403, 'owner lacks permission ...')."""
    from sqlalchemy.orm import selectinload
    from app.models.role import Role
    from app.models.user import User
    owner = (await db.execute(select(User).options(selectinload(User.roles).selectinload(Role.permissions),
                                                    selectinload(User.roles).selectinload(Role.access_scopes),
                                                    selectinload(User.access_scopes))
                              .where(User.username == (sync.created_by or "")))).scalar_one_or_none()
    if owner is None:
        raise SyncError(403, "owner lacks permission: the user who created this sync no longer exists.")
    if not owner.is_active:
        raise SyncError(403, f"owner lacks permission: {owner.username} is deactivated.")
    try:
        check_run_permission(owner, sync.target, sync.direction, sync.mapping)
    except SyncError as e:
        raise SyncError(403, f"owner lacks permission: {owner.username}: {e}")
    return owner


async def _notify_admins(db: AsyncSession, sync: SyncDefinition, reason: str) -> None:
    try:
        from app.services.notifications_service import notify_permission_holders
        from app.models.notifications import NotificationType
        await notify_permission_holders(db, "crm.edit_all", f"Data sync {sync.name} did not run", reason, reference_type="ds_sync",
                                        reference_id=str(sync.id), module="crm", notification_type=NotificationType.WARNING)
    except Exception:           # a notification problem must not hide the FAILED run
        import logging
        logging.getLogger(__name__).exception("data sync: could not notify administrators")


async def fail_without_running(db: AsyncSession, sync: SyncDefinition, trigger: str, reason: str) -> SyncRun:
    """Record a FAILED run that never started, and tell the people who administer syncs."""
    run = SyncRun(sync_id=sync.id, version=sync.version, trigger=trigger, status="FAILED", errors=[{"error": reason}],
                  run_by=sync.created_by or "scheduler", finished_at=_now(), counts={})
    db.add(run)
    await db.flush()
    await _notify_admins(db, sync, reason)
    return run


# ── mapping validation and transforms ────────────────────────────────────────

def validate_mapping(target: str, key_field: str, mapping: list[dict], spec: Optional[dict] = None, direction: str = "IN") -> list[dict]:
    if target not in TARGETS:
        raise SyncError(422, f"Target must be one of {', '.join(TARGETS)}.")
    spec = spec or TARGETS[target]
    if direction == "IN" and spec.get("mode") == "read_only":
        raise SyncError(409, read_only_reason(spec, target))
    if key_field != spec["key"]:
        raise SyncError(422, f"{target} are matched by {spec['key']}.")
    export_extra = {"lines": "json"} if spec.get("export") in ("sales_orders", "purchase_orders") else {}
    allowed = {**spec["fields"], **(export_extra if direction == "OUT" else {})}
    seen = set()
    for m in mapping:
        t = m.get("target")
        if t not in allowed:
            raise SyncError(422, f"Unknown target field {t!r}.")
        if t in seen:
            raise SyncError(422, f"{t} is mapped twice.")
        seen.add(t)
        if not m.get("source") and not any(str(x).startswith(("default:", "concat:")) for x in m.get("transforms", [])):
            raise SyncError(422, f"{t}: give a source field or a default.")
        for x in m.get("transforms", []):
            name = str(x).split(":", 1)[0]
            if name not in TRANSFORMS:
                raise SyncError(422, f"{t}: unknown transformation {name!r} (allowed: {', '.join(sorted(TRANSFORMS))}).")
            if name == "map":
                try:
                    json.loads(str(x).split(":", 1)[1])
                except (IndexError, ValueError):
                    raise SyncError(422, f"{t}: map needs JSON, e.g. map:{{\"A\":\"Wholesale\"}}.")
    if direction == "IN":
        for r in spec["required"]:
            if r not in seen:
                raise SyncError(422, f"{r} must be mapped.")
    return mapping


def transform(value: Any, ops: list[str], row: dict) -> Any:
    from app.services.customer_data_service import norm_email, norm_phone
    v = value
    for op in ops:
        name, _, arg = str(op).partition(":")
        if name == "default":
            v = v if v not in (None, "") else arg
        elif name == "concat":
            v = " ".join(str(row.get(f.strip()) or "").strip() for f in arg.split(",")).strip()
        elif v in (None, ""):
            continue
        elif name == "trim":
            v = re.sub(r"\s+", " ", str(v)).strip()
        elif name == "upper":
            v = str(v).upper()
        elif name == "lower":
            v = str(v).lower()
        elif name == "title":
            v = str(v).title()
        elif name == "phone_ke":
            v = norm_phone(str(v)) or v
        elif name == "email":
            v = norm_email(str(v)) or v
        elif name == "prefix":
            v = arg + str(v)
        elif name == "suffix":
            v = str(v) + arg
        elif name == "truncate":
            v = str(v)[: int(arg or 255)]
        elif name == "map":
            v = json.loads(arg).get(str(v), v)
        elif name == "number":
            try:
                v = Decimal(str(v).replace(",", ""))
            except InvalidOperation:
                raise ValueError(f"{value!r} is not a number")
        elif name == "integer":
            try:
                v = int(Decimal(str(v).replace(",", "")))
            except InvalidOperation:
                raise ValueError(f"{value!r} is not a whole number")
        elif name == "bool":
            v = str(v).strip().lower() in ("1", "true", "yes", "y", "active")
        elif name == "date":
            v = datetime.strptime(str(v), arg or "%Y-%m-%d").date()
    return v


def check_type(kind: str, v: Any) -> Any:
    from app.services.customer_data_service import norm_email, norm_phone
    if v in (None, ""):
        return None
    if kind == "email":
        e = norm_email(str(v))
        if not e:
            raise ValueError(f"{v!r} is not an e-mail address")
        return e
    if kind == "phone":
        p = norm_phone(str(v))
        if not p:
            raise ValueError(f"{v!r} is not a phone number")
        return p
    if kind == "integer":
        return int(v)
    if kind == "number":
        try:
            return Decimal(str(v).replace(",", ""))
        except InvalidOperation:
            raise ValueError(f"{v!r} is not a number")
    if kind == "bool":
        return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes")
    if kind == "date":
        if isinstance(v, datetime):
            return v.date()
        return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
    if kind.startswith("enum:"):
        from app.services.m50_sync import enum_class
        cls = enum_class(kind[5:])
        name = str(v).strip().upper().replace(" ", "_")
        if name not in cls.__members__:
            raise ValueError(f"{v!r} is not one of {', '.join(cls.__members__)}")
        return name
    return str(v)[:255]


def map_row(sync: SyncDefinition, row: dict, spec: Optional[dict] = None) -> dict:
    spec = spec or TARGETS[sync.target]
    out = {}
    for m in sync.mapping:
        v = transform(row.get(m.get("source")) if m.get("source") else None, m.get("transforms", []), row)
        out[m["target"]] = check_type(spec["fields"][m["target"]], v)
    for k, v in spec["defaults"].items():
        out.setdefault(k, v)
    for r in spec["required"]:
        if out.get(r) in (None, ""):
            raise ValueError(f"{r} is empty")
    if spec.get("adapter") == "assoc":
        from app.services.m50_sync import association_key
        out["link"] = association_key(out)
    return out


def parse_upload(text: str, fmt: str) -> list[dict]:
    if fmt == "parquet":                        # base64 of the file; typed values become JSON-safe strings
        from app.services import parquet_service as pqs
        try:
            rows, _info = pqs.read(base64.b64decode(text, validate=True))
        except (ValueError, pqs.ParquetError) as e:
            raise SyncError(422, f"Parquet: {e}")
        return [{k: _jsonable(v) for k, v in r.items()} for r in rows]
    if fmt == "json":
        data = json.loads(text)
        rows = data.get("rows", data) if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise SyncError(422, "JSON must be a list of objects or {\"rows\": [...]}.")
        return [r for r in rows if isinstance(r, dict)]
    return list(csv.DictReader(io.StringIO(text)))


def _jsonable(v):
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")                # never 4E+1
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return getattr(v, "value", v)


# ── IN run ───────────────────────────────────────────────────────────────────

async def run_in(db: AsyncSession, sync: SyncDefinition, rows: list[dict], *, dry_run: bool, user: str, trigger: str = "MANUAL",
                 full_snapshot: bool = True, actor=None, proposer: Optional[str] = None, snapshot: Optional[dict] = None,
                 lease: Optional[str] = None) -> SyncRun:
    """Apply rows to the ERP. A real run holds the sync's lease (M60 INT-R003): manual, console, webhook, replay, channel and
    scheduled runs of one sync never overlap; a second one gets 409. A dry run writes nothing and takes no lease."""
    kw = dict(dry_run=dry_run, user=user, trigger=trigger, full_snapshot=full_snapshot, actor=actor, proposer=proposer, snapshot=snapshot)
    if dry_run:
        return await _run_in(db, sync, rows, **kw)
    async with _leased(db, sync, lease):
        return await _run_in(db, sync, rows, **kw)


async def _run_in(db: AsyncSession, sync: SyncDefinition, rows: list[dict], *, dry_run: bool, user: str, trigger: str = "MANUAL",
                  full_snapshot: bool = True, actor=None, proposer: Optional[str] = None, snapshot: Optional[dict] = None) -> SyncRun:
    from app.services import m50_sync as m50
    await db.refresh(sync)                    # callers may hold an expired instance
    if snapshot:                              # replay with the run's original mapping version
        sync = _SyncView(sync, snapshot)
    spec = await m50.spec_for(db, sync.target, await m50.options(db, sync))
    mode = spec.get("mode", "write")
    if mode == "read_only":
        raise SyncError(409, read_only_reason(spec, sync.target))
    run = SyncRun(sync_id=sync.id, version=sync.version, dry_run=dry_run, trigger=trigger, run_by=user,
                  mapping_snapshot=snapshot_of(sync))
    store_input(run, rows)
    db.add(run)
    await db.flush()
    if mode == "propose":                       # orders: staged for a second person, never written directly
        out = await m50.stage(db, sync, spec, rows, dry_run=dry_run, user=user, trigger=trigger, run=run, proposer=proposer)
        run.counts, run.diff, run.errors, run.before = out["counts"], out["diff"][:200], out["errors"][:200], []
        run.status, run.finished_at = final_status(run.counts), _now()
        await db.flush()
        return run
    try:
        ad = m50.adapter(db, spec, actor)
    except ValueError as e:
        raise SyncError(403, str(e))
    counts = {"create": 0, "update": 0, "unchanged": 0, "skip": 0, "error": 0, "delete": 0}
    diff, errors, before = [], [], []
    states = {s.key: s for s in (await db.execute(select(SyncState).where(SyncState.sync_id == sync.id))).scalars()}
    seen, cache = set(), {}
    from sqlalchemy.exc import SQLAlchemyError

    def note(entry: dict) -> None:           # the diff keeps the first 200 changes only (a 100,000-row run must not hold them all)
        if len(diff) < 200:
            diff.append(entry)

    async def process_row(i: int, raw: dict, mapped, err, fast: bool) -> None:
        """One source row. fast=True: no per-row savepoint/flush (the block is flushed once and, if that fails, redone with fast=False)."""
        try:
            if err is not None:
                raise err
            vals = await m50.resolve(db, spec, mapped, cache)
        except (ValueError, TypeError) as e:
            counts["error"] += 1
            errors.append({"row": i, "error": str(e)})
            ek = _parse_key(sync, raw, spec)         # a failing row is still present in the source: never a delete
            if ek is not None:
                seen.add(ek)
            return
        key = str(mapped[spec["key"]])
        seen.add(key)
        h = hashlib.sha256(json.dumps(mapped, sort_keys=True, default=str).encode()).hexdigest()
        st = states.get(key)
        vals.pop("link", None)
        if st is not None and st.hash == h and ad.immutable:
            counts["unchanged"] += 1
            return
        op = None
        try:
            obj = await ad.find(key, vals)
            if st is not None and st.hash == h and st.target_hash and obj is not None and _target_hash(ad, obj, vals) == st.target_hash:
                counts["unchanged"] += 1             # source unchanged AND the ERP record still holds what we last left there
                return
            # source unchanged but the ERP record moved (or we never recorded its state): evaluate under the conflict rule again
            if obj is None:
                op = "create"
                counts["create"] += 1
                note({"key": key, "action": "create", "values": {k: _jsonable(v) for k, v in vals.items()}})
                if not dry_run:
                    if fast:
                        obj = ad.build(vals)
                    else:
                        async with db.begin_nested():
                            obj = await ad.create(vals)
                    before.append({"id": ad.ident(obj), "action": "create", "f": sorted(vals), "fp": _target_hash(ad, obj, vals)})
            elif ad.immutable:
                counts["unchanged"] += 1
            else:
                changes = {k: (_jsonable(ad.get(obj, k)), _jsonable(v)) for k, v in vals.items() if _jsonable(ad.get(obj, k)) != _jsonable(v)}
                if not changes:
                    counts["unchanged"] += 1
                elif sync.conflict_rule == "skip" or (sync.conflict_rule == "target_wins" and key in states):
                    counts["skip"] += 1
                    note({"key": key, "action": "skip", "changes": changes})
                    if not dry_run:
                        m50.record_conflicts(db, sync.id, run.id, key, changes)
                else:
                    if sync.conflict_rule == "target_wins":     # first contact: only fill empty ERP fields
                        kept = {k: c for k, c in changes.items() if c[0] in (None, "")}
                        if not dry_run:
                            m50.record_conflicts(db, sync.id, run.id, key, {k: c for k, c in changes.items() if k not in kept})
                        changes = kept
                    op = "update"
                    counts["update"] += 1
                    note({"key": key, "action": "update", "changes": changes})
                    if not dry_run:
                        before.append({"id": ad.ident(obj), "action": "update", "values": {k: c[0] for k, c in changes.items()},
                                       "after": {k: c[1] for k, c in changes.items()}})
                        if fast:
                            await ad.update(obj, {k: vals[k] for k in changes})
                        else:
                            async with db.begin_nested():
                                await ad.update(obj, {k: vals[k] for k in changes})
        except ValueError as e:
            counts["error"] += 1
            errors.append({"row": i, "error": str(e)})
            return
        except SQLAlchemyError as e:                 # the database refused this one row (length, constraint): a row error, not a crash
            if fast:
                raise                                # the block is redone row by row
            if op:
                counts[op] -= 1
            counts["error"] += 1
            errors.append({"row": i, "error": str(getattr(e, "orig", e)).splitlines()[0][:300]})
            return
        if not dry_run:
            th = None if ad.immutable or obj is None else _target_hash(ad, obj, vals)
            if key in states:
                states[key].hash, states[key].target_hash = h, th
            else:
                states[key] = SyncState(sync_id=sync.id, key=key, hash=h, target_hash=th)
                db.add(states[key])

    BLOCK = 1000
    fast_ok = bool(getattr(ad, "bulk", False)) and not dry_run
    for b0 in range(0, len(rows), BLOCK):
        block = []
        for j, raw in enumerate(rows[b0:b0 + BLOCK], start=b0 + 1):
            try:
                block.append((j, raw, map_row(sync, raw, spec), None))
            except (ValueError, TypeError) as e:
                block.append((j, raw, None, e))
        if fast_ok:
            # one query for the block's existing records, then every create/update/state change of the block is flushed together
            # in one savepoint; if that flush fails the savepoint is rolled back and the block is redone row by row (exact errors)
            await ad.prefetch([str(m[spec["key"]]) for _j, _r, m, e in block if e is None])
            snap = (dict(counts), len(before), len(errors), len(diff), set(seen), dict(states))
            nested = await db.begin_nested()
            try:
                with db.no_autoflush:
                    for item in block:
                        await process_row(*item, True)
                await db.flush()
                await nested.commit()
                continue
            except SQLAlchemyError:
                await nested.rollback()                  # required even when the failed flush left it inactive
                counts.clear(), counts.update(snap[0])
                del before[snap[1]:], errors[snap[2]:], diff[snap[3]:]
                seen.clear(), seen.update(snap[4])
                states.clear(), states.update(snap[5])
                ad.reset_cache()
        for item in block:
            await process_row(*item, False)
        if fast_ok:
            ad.reset_cache()
    warnings: list[str] = []
    if full_snapshot and counts["error"] and set(states) - seen:
        # INT-012: with any validation error the snapshot is not trustworthy enough to deactivate anything.
        warnings.append(f"deactivation skipped: {counts['error']} validation errors")
        note({"action": "deactivation-skipped", "reason": warnings[-1], "keys_not_seen": len(set(states) - seen)})
    elif full_snapshot:
        for key in sorted(set(states) - seen):
            counts["delete"] += 1
            can_off = sync.delete_mode == "deactivate" and not ad.immutable
            note({"key": key, "action": "delete" if can_off else "delete-ignored"})
            if not dry_run and can_off:
                try:
                    obj = await ad.find(key)
                except ValueError:
                    obj = None
                if obj is not None and ad.deactivate(obj):
                    before.append({"id": ad.ident(obj), "action": "update", "values": {"is_active": True},
                                   "after": {"is_active": False}, "deact": True})
            if not dry_run:
                await db.delete(states[key])
    run.counts, run.diff, run.errors, run.before, run.warnings = counts, diff[:200], errors[:200], before, warnings
    run.status, run.finished_at = final_status(counts), _now()
    await db.flush()
    return run


async def rollback(db: AsyncSession, run: SyncRun, user: str, actor=None) -> dict:
    """Undo a run: restore updated values, delete created rows (or deactivate them when other records use them)."""
    if run.dry_run or run.status not in ROLLBACKABLE:
        raise SyncError(409, "Only a finished, real run can be rolled back.")
    sync = await db.get(SyncDefinition, run.sync_id)
    if sync.direction == "OUT":         # INT-N004: what was sent cannot be taken back from the destination by the ERP
        raise SyncError(409, "An outbound run sent data to the destination; the ERP cannot undo that. Correct it at the destination.")
    async with _leased(db, sync, None):  # INT-N004: never beside a run of the same sync
        return await _rollback(db, sync, run, actor)


async def _rollback(db: AsyncSession, sync, run: SyncRun, actor) -> dict:
    from sqlalchemy.exc import IntegrityError
    from app.services import m50_sync as m50
    await db.refresh(run)
    if run.status not in ROLLBACKABLE:
        raise SyncError(409, "Only a finished, real run can be rolled back.")
    spec = await m50.spec_for(db, sync.target, await m50.options(db, sync))
    if spec.get("mode") == "propose":
        raise SyncError(409, "A staged run changed nothing in the ERP; reject its proposals instead. Documents already created "
                             "from them are changed or cancelled through the sales/purchase flows.")
    try:
        ad = m50.adapter(db, spec, actor)
    except ValueError as e:
        raise SyncError(403, str(e))
    restored = removed = deactivated = 0
    skipped: list[dict] = []
    fin = run.finished_at
    for b in reversed(run.before):
        obj = await ad.load(b["id"])
        if obj is None:
            continue
        if b["action"] == "update":
            now_vals = b.get("after") or {}
            if any(_jsonable(ad.get(obj, k)) != v for k, v in now_vals.items()):
                skipped.append({"id": b["id"], "reason": "changed again after this run; the newer value was left"})
                continue
            upd = getattr(obj, "updated_at", None)
            if b.get("deact") and fin is not None and upd is not None and upd > fin:      # INT-N004: edited (e.g. reactivated) since
                skipped.append({"id": b["id"], "reason": "edited after this run; left as it is"})
                continue
            await ad.restore(obj, b["values"])
            restored += 1
        else:
            # M60 INT-009: only delete what is still exactly what the run created and nobody else touched or used
            if b.get("fp") and _target_hash(ad, obj, dict.fromkeys(b.get("f", []))) != b["fp"]:
                skipped.append({"id": b["id"], "reason": "changed after this run; not deleted"})
                continue
            upd = getattr(obj, "updated_at", None)
            if fin is not None and upd is not None and upd > fin:
                skipped.append({"id": b["id"], "reason": "edited after this run; not deleted"})
                continue
            try:
                async with db.begin_nested():
                    await ad.remove(obj)
                removed += 1
            except IntegrityError:
                skipped.append({"id": b["id"], "reason": "other records depend on it; not deleted"})
    await db.execute(SyncState.__table__.delete().where(SyncState.sync_id == sync.id))   # next run compares afresh
    run.status = "ROLLED_BACK"
    if skipped:
        run.warnings = [*(run.warnings or []), f"rollback skipped {len(skipped)} record(s): see reasons"]
    return {"restored": restored, "removed": removed, "deactivated": deactivated, "skipped": skipped[:200], "skipped_count": len(skipped)}


# ── sources and OUT ──────────────────────────────────────────────────────────

async def pull(sync: SyncDefinition, attempts: int = 3) -> list[dict]:
    from app.core.provider_http import provider_client
    last = None
    for _ in range(attempts):
        try:
            async with provider_client() as c:
                r = await c.get(sync.source_url, headers={"Authorization": f"Bearer {decrypt(sync.secret)}"} if sync.secret else {})
            if r.status_code == 200:
                data = r.json()
                return data.get("rows", data) if isinstance(data, dict) else data
            last = f"HTTP {r.status_code}"
        except Exception as e:          # network errors: retried
            last = f"{type(e).__name__}: {e}"
    raise SourceUnavailable(502, f"Source not reachable after {attempts} attempts ({last}).")


OUT_CHUNK = 500                 # rows per request; one Idempotency-Key per chunk
OUT_BASE_DELAY, OUT_MAX_DELAY, OUT_MAX_TOTAL_WAIT = 0.5, 30.0, 60.0
TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}


async def _sleep(seconds: float) -> None:       # indirection so tests need not wait
    import asyncio
    await asyncio.sleep(seconds)


def retry_after_seconds(value: Optional[str]) -> Optional[float]:
    """Retry-After as delta-seconds or an HTTP date; None when absent or unreadable."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        return max(0.0, (parsedate_to_datetime(value) - _now()).total_seconds())
    except (TypeError, ValueError):
        return None


def backoff_delay(attempt: int, retry_after: Optional[float] = None, *, rand=None) -> float:
    """Exponential backoff with jitter (50-100% of the step); a server's Retry-After is a floor."""
    import random
    step = min(OUT_MAX_DELAY, OUT_BASE_DELAY * (2 ** (attempt - 1)))
    d = step * (0.5 + 0.5 * (rand or random.random)())
    return max(d, retry_after) if retry_after is not None else d


def _ack_count(resp, rows: int) -> int:
    """Rows the target confirms. A 200/201/204 without an acknowledgement body acknowledges the whole chunk; a body such as
    {"acknowledged": 480} or {"ack": false} narrows it. A 202 (accepted for later processing) confirms nothing unless its
    body states a count (M60 INT-R001)."""
    implicit = 0 if getattr(resp, "status_code", 200) == 202 else rows
    try:
        body = resp.json()
    except Exception:
        return implicit
    if not isinstance(body, dict):
        return implicit
    for k in ("acknowledged", "ack", "accepted"):
        if k in body:
            v = body[k]
            if isinstance(v, bool):               # INT-N006: "accepted": true on a 202 is a receipt, not applied rows
                return 0 if implicit == 0 else (rows if v else 0)
            if isinstance(v, (int, float)):
                return max(0, min(rows, int(v)))
            return 0                              # INT-N006: an acknowledgement we cannot read confirms nothing (fail closed)
    return implicit


async def _post_chunk(url: str, headers: dict, rows: list[dict], attempts: int, budget: dict) -> dict:
    """POST one chunk with the same Idempotency-Key on every try. Returns {"ok", "ack", "attempts", "error", "transient"}."""
    from app.core.provider_http import provider_client
    err, transient, n, uncertain = None, True, 0, False
    for n in range(1, attempts + 1):
        retry_after = None
        try:
            async with provider_client() as c:
                r = await c.post(url, json={"rows": rows}, headers=headers)
            if r.status_code < 300:
                return {"ok": True, "ack": _ack_count(r, len(rows)), "attempts": n, "error": None, "transient": False,
                        "status": r.status_code}
            err, transient = f"HTTP {r.status_code}", r.status_code in TRANSIENT_STATUS
            retry_after = retry_after_seconds(r.headers.get("Retry-After"))
        except Exception as e:                   # network failure or a dropped response: the target may have processed it
            err, transient = f"{type(e).__name__}: {e}", True
            uncertain = True                     # INT-N001: from now on the destination may hold this chunk
        if not transient or n == attempts:
            break
        wait = backoff_delay(n, retry_after)
        if budget["waited"] + wait > OUT_MAX_TOTAL_WAIT:
            err = f"{err} (retry wait budget of {int(OUT_MAX_TOTAL_WAIT)}s used up)"
            break
        budget["waited"] += wait
        await _sleep(wait)
    return {"ok": False, "ack": 0, "attempts": n, "error": err, "transient": transient, "uncertain": uncertain}


async def run_out(db: AsyncSession, sync: SyncDefinition, *, dry_run: bool, user: str, attempts: int = 3, actor=None,
                  trigger: str = "MANUAL", lease: Optional[str] = None) -> SyncRun:
    """Send rows changed since the watermark to the destination; the mapping reads ERP field `target` into `source`.
    Reading is all an OUT sync does to the ERP, so it is allowed for read-only targets (stock, invoices).
    Every run has a batch id; each chunk carries `Idempotency-Key: <batch>:<n>` and `X-POVU-Batch-Id`, identical on retries.
    Counters: attempted (rows we tried to send), delivered (rows in chunks that got a 2xx), acknowledged (rows the target
    confirmed); `sent` is delivered. The watermark only moves past chunks the target fully acknowledged.
    M60 INT-R002/R003: a real run holds the sync's lease, is committed as RUNNING (batch id, payload, end cursor) before the
    first request and checkpointed after every chunk, so a crash leaves a run that is resumed under the same chunk keys."""
    if dry_run:
        return await _run_out(db, sync, dry_run=True, user=user, attempts=attempts, actor=actor, trigger=trigger, lease=None)
    async with _leased(db, sync, lease) as tok:
        return await _run_out(db, sync, dry_run=False, user=user, attempts=attempts, actor=actor, trigger=trigger, lease=tok)


async def _run_out(db, sync, *, dry_run, user, attempts, actor, trigger, lease) -> SyncRun:
    from app.services import m50_sync as m50
    await db.refresh(sync)
    if not dry_run:
        await _refuse_if_pending(db, sync.id)
    opts = await m50.options(db, sync)
    spec = await m50.spec_for(db, sync.target, opts)
    since = m50.Cursor(sync.watermark, sync.watermark_id) if sync.watermark else None     # watermark_id None: legacy timestamp-only
    rows = await m50.export_rows(db, spec, since, opts, actor)
    payload = [{m["source"]: _jsonable(transform(r.get(m["target"]), m.get("transforms", []), {}))
                for m in sync.mapping if m.get("source")} for _u, r in rows]
    run = await _make_out_run(db, sync, payload, dry_run=dry_run, user=user, trigger=trigger)
    if rows:
        run.end_cursor = _cursor_json(rows[-1][0])
        run.mapping_snapshot = {**run.mapping_snapshot, "chunk_size": OUT_CHUNK, "chunk_ends": [
            _cursor_json(rows[min(i + OUT_CHUNK, len(rows)) - 1][0]) for i in range(0, len(rows), OUT_CHUNK)]}
    rows_acked = 0
    if payload and not dry_run:
        run.next_retry_at = _now() + LEASE_TTL          # RUNNING marker: a run whose checkpoints stop is resumed after this
        await _checkpoint(db, sync.id, lease)            # the run, its batch id and payload exist before the first request
        rows_acked, failed = await _deliver(db, sync, run, payload, attempts, lease=lease)
        if rows_acked:
            _advance_watermark(sync, rows[rows_acked - 1][0])
        if failed:
            return await _finish_failed(db, run, failed, rows_acked)
    elif payload:
        run.counts["sent"] = 0
    run.status, run.finished_at, run.next_retry_at = "SUCCESS", _now(), None
    await db.flush()
    return run


def _open_out_runs(sync_id):
    """OUT runs whose rows may not be settled at the destination: RUNNING with a checkpoint marker or RETRY_PENDING (chunks still to
    deliver, resumed under their own keys), or QUARANTINED (partly confirmed or unanswered; a person resolves it, INT-N001)."""
    from sqlalchemy import and_, or_
    return select(SyncRun.status).where(SyncRun.sync_id == sync_id, SyncRun.dry_run.is_(False), or_(
        and_(SyncRun.status.in_(("RUNNING", "RETRY_PENDING")), SyncRun.next_retry_at.is_not(None)), SyncRun.status == "QUARANTINED"))


async def _pending_out_run(db, sync_id) -> Optional[str]:
    return (await db.execute(_open_out_runs(sync_id).limit(1))).scalar_one_or_none()


async def _refuse_if_pending(db, sync_id) -> None:
    st = await _pending_out_run(db, sync_id)
    if st == "QUARANTINED":
        raise SyncError(409, "An earlier outbound run of this sync is quarantined: the destination confirmed only part of a chunk or "
                             "did not answer. A new run would send those rows again under a new batch. Resolve that run first.")
    if st:
        raise SyncError(409, "An earlier outbound run of this sync still has undelivered chunks; it is resumed under its own batch id. "
                             "A new run now would send those rows twice. Wait for it to finish.")


def _settled_chunks(run: SyncRun, *, include_unconfirmed: bool = False) -> int:
    """Number of leading chunks the destination holds: fully acknowledged ones, and with include_unconfirmed (a person confirmed
    it) also a partly acknowledged or unanswered last one."""
    k = 0
    for c in sorted(run.chunks or [], key=lambda c: c["n"]):
        full = c["ok"] and c.get("ack", c["rows"]) >= c["rows"]
        if c["n"] != k + 1 or not (full or (include_unconfirmed and (c["ok"] or c.get("uncertain")))):
            break
        k += 1
        if not full:
            break
    return k


def _advance_to_settled(sync, run: SyncRun, *, include_unconfirmed: bool = False) -> None:
    """INT-N001: move the cursor past the chunks the destination holds, so a later run does not send them again under a new batch."""
    from datetime import datetime as _dt
    ends = (run.mapping_snapshot or {}).get("chunk_ends")
    k = _settled_chunks(run, include_unconfirmed=include_unconfirmed)
    if ends and k and run.trigger != "REPLAY":
        _advance_watermark(sync, (_dt.fromisoformat(ends[k - 1][0]), ends[k - 1][1]))


def _advance_watermark(sync, cursor) -> None:
    """Move the export cursor forward only (never back past rows already confirmed)."""
    ts, rid = cursor
    if sync.watermark is None or (ts, rid or "") > (sync.watermark, sync.watermark_id or ""):
        sync.watermark, sync.watermark_id = ts, rid


def _target_fp(sync) -> str:
    """Fingerprint of where a run delivers to (address and bearer token); a resume refuses a different destination."""
    return hashlib.sha256(f"{sync.source_url or ''}\n{decrypt(sync.secret) or ''}".encode()).hexdigest()[:16]


async def _make_out_run(db, sync, payload, *, dry_run, user, trigger) -> SyncRun:
    run = SyncRun(sync_id=sync.id, version=sync.version, dry_run=dry_run, trigger=trigger, run_by=user, batch_id=str(uuid.uuid4()),
                  counts={"sent": 0, "attempted": 0, "delivered": 0, "acknowledged": 0}, diff=payload[:200],
                  mapping_snapshot={**snapshot_of(sync), "target_fp": _target_fp(sync)})
    store_input(run, payload)
    if run.input_truncated and not dry_run:       # INT-N005: a crash could not be resumed from a payload we did not keep
        raise SyncError(409, f"This outbound run ({len(payload)} rows) is too large to keep for a safe resume; narrow the export.")
    db.add(run)
    return run


RETRY_MAX = 8                    # resumes of a RETRY_PENDING run before it is given up as FAILED (about three hours of back-off)


def retry_delay(retries: int) -> timedelta:
    return timedelta(minutes=min(60, 2 ** max(0, retries)))


def _tally(run: SyncRun, chunks: list[dict]) -> None:
    ok = [c for c in chunks if c["ok"]]
    run.chunks = list(chunks)
    run.counts = {**(run.counts or {}), "attempted": sum(c["rows"] for c in chunks), "delivered": sum(c["rows"] for c in ok),
                  "acknowledged": sum(c.get("ack", c["rows"]) for c in ok)}
    run.counts["sent"] = run.counts["delivered"]          # INT-R006: rows the destination received, not rows we tried


async def _deliver(db, sync, run: SyncRun, payload: list[dict], attempts: int, *, lease: Optional[str] = None, start_chunk: int = 1,
                   size: int = 0) -> tuple[int, Optional[dict]]:
    """Send `payload` in chunks under run.batch_id from chunk `start_chunk` on (a resume re-sends the undelivered chunks under the
    same keys). Returns (rows in fully acknowledged chunks, the failure of the first bad chunk). A 2xx that confirms fewer rows
    than were sent stops the run for review (INT-R001). With a lease, every chunk is checkpointed (fenced by the lease) and committed."""
    batch, size = run.batch_id, size or OUT_CHUNK
    headers = {"Authorization": f"Bearer {decrypt(sync.secret)}"} if sync.secret else {}
    budget = {"waited": 0.0}
    chunks = [c for c in (run.chunks or []) if c["n"] < start_chunk]
    failed = None
    for n in range(start_chunk, (len(payload) + size - 1) // size + 1):
        start = (n - 1) * size
        part = payload[start:start + size]
        res = await _post_chunk(sync.source_url, {**headers, "Idempotency-Key": f"{batch}:{n}", "X-POVU-Batch-Id": batch},
                                part, attempts, budget)
        run.attempts = max(run.attempts or 1, res["attempts"])
        chunks.append({"n": n, "rows": len(part), "ok": res["ok"], "attempts": res["attempts"], "error": res["error"],
                       "ack": res["ack"], "transient": res["transient"], "uncertain": bool(res.get("uncertain"))})
        if not res["ok"]:
            failed = res
        elif res["ack"] < len(part):
            how = " (HTTP 202: accepted for later processing without a row count)" if res.get("status") == 202 else ""
            failed = {"error": f"The destination confirmed {res['ack']} of {len(part)} rows of chunk {n}{how}; the run stopped for "
                               "review and the cursor stays before this chunk.", "transient": False, "quarantine": True}
        _tally(run, chunks)
        if failed and failed.get("quarantine"):
            # committed by the checkpoint below as QUARANTINED: a crash before the caller finishes must not leave a RUNNING run
            # whose resume would skip this partly acknowledged chunk and send the rest (rows lost)
            run.status, run.finished_at, run.next_retry_at = "QUARANTINED", _now(), None
            run.errors = [{"error": failed["error"], "chunk": n}]
        elif lease is not None:
            run.next_retry_at = _now() + LEASE_TTL
        if lease is not None:
            await _checkpoint(db, sync.id, lease)
        if failed:
            break
    _tally(run, chunks)
    return sum(c["rows"] for c in chunks if c["ok"] and c.get("ack", c["rows"]) >= c["rows"]), failed


async def _finish_failed(db, run: SyncRun, failed: dict, delivered_rows: int) -> SyncRun:
    run.errors = [{"error": failed["error"], "chunk": run.chunks[-1]["n"]}]
    if failed.get("quarantine"):                                        # partly acknowledged: a person decides, nothing is re-sent
        run.status, run.finished_at, run.next_retry_at = "QUARANTINED", _now(), None
    elif failed.get("transient") and (run.retries or 0) < RETRY_MAX:     # target down / throttled: keep the run, resume it later
        run.status, run.finished_at = "RETRY_PENDING", None
        run.next_retry_at = _now() + retry_delay(run.retries or 0)
    elif failed.get("uncertain"):        # INT-N001: the last try got no answer, so the destination may hold this chunk; a new
        #                                  batch would send it again under another key. A person checks and resolves the run.
        run.status, run.finished_at, run.next_retry_at = "QUARANTINED", _now(), None
        run.errors = [{"error": f"{failed['error']}: no answer from the destination after the last try, so chunk "
                                f"{run.chunks[-1]['n']} may have been applied. Check the destination, then resolve this run.",
                       "chunk": run.chunks[-1]["n"]}]
    else:
        run.status, run.finished_at, run.next_retry_at = ("PARTIAL_SUCCESS" if delivered_rows else "FAILED"), _now(), None
    await db.flush()
    return run


def _cursor_json(c) -> list:
    return [c[0].isoformat(), c[1]]


async def resume_out(db: AsyncSession, run: SyncRun, *, attempts: int = 3, lease: Optional[str] = None) -> SyncRun:
    """Re-send the undelivered chunks of a RETRY_PENDING (or abandoned RUNNING) OUT run under the same batch id and chunk keys
    (the target dedups what it already processed). On completion the sync's cursor moves to the end of the run's payload.
    The destination must be the one the run started with (INT-R005)."""
    sync = await db.get(SyncDefinition, run.sync_id)
    await authorize_owner(db, sync)                     # still allowed to run as its creator?
    fp = (run.mapping_snapshot or {}).get("target_fp")
    if fp and fp != _target_fp(sync):
        run.status, run.finished_at, run.next_retry_at = "QUARANTINED", _now(), None
        run.errors = [{"error": "The destination address or token changed after this run started; its undelivered chunks were not "
                                "sent to the new destination. Check the destination, then run the sync again."}]
        await db.flush()
        return run
    part = next((c for c in run.chunks or [] if c["ok"] and c.get("ack", c["rows"]) < c["rows"]), None)
    if part is not None:                                # a partly acknowledged chunk (run saved before it was quarantined)
        run.status, run.finished_at, run.next_retry_at = "QUARANTINED", _now(), None
        run.errors = [{"error": f"The destination confirmed {part['ack']} of {part['rows']} rows of chunk {part['n']}; the run "
                                "stopped for review and nothing after it was sent.", "chunk": part["n"]}]
        await db.flush()
        return run
    payload = await load_input(db, run)
    size = run.chunks[0]["rows"] if run.chunks else OUT_CHUNK
    first = next((c["n"] for c in run.chunks or [] if not c["ok"]), len(run.chunks or []) + 1)
    delivered, failed = await _deliver(db, sync, run, payload, attempts, lease=lease, start_chunk=first, size=size)
    run.retries = (run.retries or 0) + 1
    if failed:
        _advance_to_settled(sync, run)
        return await _finish_failed(db, run, failed, delivered)
    run.status, run.finished_at, run.next_retry_at, run.errors = "SUCCESS", _now(), None, []
    if run.end_cursor:
        from datetime import datetime as _dt
        _advance_watermark(sync, (_dt.fromisoformat(run.end_cursor[0]), run.end_cursor[1]))
    await db.flush()
    return run


async def resume_in(db: AsyncSession, run: SyncRun, *, lease: Optional[str] = None) -> SyncRun:
    """A scheduled inbound run that found its source down: pull again; on success the real run is executed and this one closed."""
    sync = await db.get(SyncDefinition, run.sync_id)
    owner = await authorize_owner(db, sync)
    run.retries = (run.retries or 0) + 1
    try:
        rows = await pull(sync)
    except SourceUnavailable as e:
        run.errors = [{"error": str(e)}]
        if run.retries < RETRY_MAX:
            run.next_retry_at = _now() + retry_delay(run.retries)
        else:
            run.status, run.finished_at, run.next_retry_at = "FAILED", _now(), None
        await db.flush()
        return run
    new = await run_in(db, sync, rows, dry_run=False, user=owner.username, trigger="SCHEDULED", actor=owner, lease=lease)
    run.status, run.finished_at, run.next_retry_at = "CANCELLED", _now(), None
    run.errors = [*(run.errors or []), {"error": f"retried successfully as run {new.id}"}]
    await db.flush()
    return new


async def resume_pending(db: AsyncSession, limit: int = 5) -> int:
    """Resume RETRY_PENDING runs whose back-off has passed, and OUT runs left RUNNING by a worker that stopped (their checkpoint
    marker expired). Claimed under SKIP LOCKED and committed before the work; each resume then holds the sync's lease, so it never
    runs beside another run of the same sync (INT-R003/R004)."""
    import asyncio
    now = _now()
    runs = (await db.execute(select(SyncRun).where(SyncRun.status.in_(("RETRY_PENDING", "RUNNING")), SyncRun.dry_run.is_(False),
                                                   SyncRun.next_retry_at.is_not(None), SyncRun.next_retry_at <= now)
                             .order_by(SyncRun.next_retry_at).limit(limit).with_for_update(skip_locked=True))).scalars().all()
    for r in runs:
        r.next_retry_at = now + LEASE_TTL                  # claimed: nobody else resumes it while this worker works
    claimed = [(r.id, r.sync_id) for r in runs]        # ids first: a rollback in one iteration expires the other rows
    await db.commit()
    n = 0
    for rid, sid in claimed:
        r = await db.get(SyncRun, rid)
        try:
            tok = await acquire_sync_lease(sid)
        except SyncError:                                  # the sync is running elsewhere: try again shortly
            r.next_retry_at = _now() + timedelta(minutes=1)
            await db.commit()
            continue
        stop = asyncio.Event()
        hb = asyncio.create_task(_heartbeat(sid, tok, stop))
        try:
            try:
                sync = await db.get(SyncDefinition, sid)
                if sync is None or not sync.active:
                    r.status, r.finished_at, r.next_retry_at = "CANCELLED", _now(), None
                elif sync.direction == "OUT":
                    await resume_out(db, r, lease=tok)
                else:
                    await resume_in(db, r, lease=tok)
            except LeaseLost:
                await db.rollback()                        # another worker owns the sync now; it resumes the run
                continue
            except Exception as e:
                await db.rollback()
                r = await db.get(SyncRun, rid)
                r.retries = (r.retries or 0) + 1
                msg = str(e) if isinstance(e, SyncError) else f"unexpected {type(e).__name__}: {e}"
                if not isinstance(e, SyncError) and r.retries < RETRY_MAX:     # a passing fault: back off, keep the run
                    r.status, r.finished_at, r.next_retry_at = "RETRY_PENDING", None, _now() + retry_delay(r.retries)
                else:
                    r.status, r.finished_at, r.next_retry_at = "FAILED", _now(), None
                r.errors = [{"error": msg}]
                if r.status == "FAILED" and (sd := await db.get(SyncDefinition, r.sync_id)) is not None and sd.direction == "OUT":
                    _advance_to_settled(sd, r)               # INT-N001: chunks confirmed before the failure are not sent again
                if msg.startswith("owner lacks permission"):
                    await _notify_admins(db, await db.get(SyncDefinition, r.sync_id), msg)
            try:
                await release_sync_lease(db, sid, tok)
            except LeaseLost:                              # INT-N003: another worker took the sync over; nothing here is kept
                await db.rollback()
                continue
            await db.commit()
        finally:
            stop.set()
            await hb
        n += 1
    return n


async def replay_out(db: AsyncSession, sync: SyncDefinition, source: SyncRun, *, user: str, attempts: int = 3,
                     lease: Optional[str] = None) -> SyncRun:
    """Send an earlier OUT run's complete payload again as a new run (new batch id; the watermark is not touched)."""
    async with _leased(db, sync, lease) as tok:
        await db.refresh(sync)
        await db.refresh(source)
        # INT-N002: a run still being delivered or awaiting review is resumed or resolved, not replayed; nor is it replayed while
        # another run of this sync has rows open at the destination; nor sent to a destination other than the one it was made for
        if source.status in ("RUNNING", "RETRY_PENDING", "QUARANTINED"):
            raise SyncError(409, f"This run is {source.status}; it is resumed or resolved, not replayed.")
        await _refuse_if_pending(db, sync.id)
        fp = (source.mapping_snapshot or {}).get("target_fp")
        if fp and fp != _target_fp(sync):
            raise SyncError(409, "The destination address or token changed since this run; replaying it would send its rows to a "
                                 "different destination. Run the sync again instead.")
        payload = await load_input(db, source)
        run = await _make_out_run(db, sync, payload, dry_run=False, user=user, trigger="REPLAY")
        run.mapping_snapshot = {**{k: v for k, v in (source.mapping_snapshot or run.mapping_snapshot).items()
                                   if k not in ("chunk_ends", "chunk_size")}, "target_fp": _target_fp(sync)}
        run.version = source.version
        if payload:
            run.next_retry_at = _now() + LEASE_TTL
            await _checkpoint(db, sync.id, tok)
            delivered, failed = await _deliver(db, sync, run, payload, attempts, lease=tok)
            if failed:
                return await _finish_failed(db, run, failed, delivered)
        run.status, run.finished_at, run.next_retry_at = "SUCCESS", _now(), None
        await db.flush()
        return run



async def resolve_quarantine(db: AsyncSession, run: SyncRun, *, delivered: bool) -> SyncRun:
    """INT-N001: a person closes a QUARANTINED OUT run after checking the destination. delivered=True: the destination holds the
    rows of the partly confirmed or unanswered chunk, so the cursor moves past it (a new run starts after it). delivered=False:
    it does not hold them, so the cursor stays and the next run sends them again under a new batch. Further rows were never sent."""
    sync = await db.get(SyncDefinition, run.sync_id)
    async with _leased(db, sync, None):
        await db.refresh(run)
        if run.dry_run or run.status != "QUARANTINED" or sync.direction != "OUT":
            raise SyncError(409, "Only a quarantined outbound run can be resolved.")
        if delivered and run.trigger != "REPLAY" and not (run.mapping_snapshot or {}).get("chunk_ends"):
            raise SyncError(409, "This run was made before chunk positions were kept; resolve it as not delivered (the rows are "
                                 "sent again) or correct the destination by hand.")
        _advance_to_settled(sync, run, include_unconfirmed=delivered)
        run.status = "CANCELLED"
        run.warnings = [*(run.warnings or []), "resolved: the destination holds the unconfirmed chunk; the cursor moved past it"
                        if delivered else "resolved: the destination does not hold the unconfirmed chunk; the next run sends it again"]
        await db.flush()
    return run

# ── M60 INT-R003/R004: one execution per sync (lease on ds_syncs) ─────────────────────────────────────────────────

class LeaseLost(SyncError):
    pass


_LOST = ("This run lost the sync's lease (it was idle longer than the lease) and stopped, so it does not run beside the worker "
         "that took over; nothing of it was kept.")
_BUSY = "This sync is already running (a manual, scheduled, webhook, replayed or resumed run). Try again when it has finished."


async def acquire_sync_lease(sync_id) -> str:
    """Take the sync's execution lease in a short separate session, committed at once. Every path that runs a sync holds it, so
    two runs of one sync never overlap; a second caller gets 409. A lease whose holder stopped heart-beating expires after
    LEASE_TTL and can then be taken over."""
    from sqlalchemy import text, update
    from app.db.session import AsyncSessionLocal
    tok, now = str(uuid.uuid4()), _now()
    async with AsyncSessionLocal() as s:
        try:
            await s.execute(text("SET LOCAL lock_timeout = '5s'"))
            got = (await s.execute(update(SyncDefinition)
                                   .where(SyncDefinition.id == sync_id,
                                          (SyncDefinition.lease_expires_at.is_(None)) | (SyncDefinition.lease_expires_at <= now))
                                   .values(lease_token=tok, lease_expires_at=now + LEASE_TTL, lease_heartbeat_at=now, lease_slot=None)
                                   .returning(SyncDefinition.id))).first()
            await s.commit()
        except Exception:
            await s.rollback()
            got = None
    if got is None:
        raise SyncError(409, _BUSY)
    return tok


async def _acquire_here(db: AsyncSession, sync_id) -> str:
    """acquire_sync_lease in the caller's own transaction (see _leased)."""
    from sqlalchemy import update
    tok, now = str(uuid.uuid4()), _now()
    got = (await db.execute(update(SyncDefinition)
                            .where(SyncDefinition.id == sync_id,
                                   (SyncDefinition.lease_expires_at.is_(None)) | (SyncDefinition.lease_expires_at <= now))
                            .values(lease_token=tok, lease_expires_at=now + LEASE_TTL, lease_heartbeat_at=now, lease_slot=None)
                            .returning(SyncDefinition.id))).first()
    if got is None:
        raise SyncError(409, _BUSY)
    return tok


async def release_sync_lease(db: AsyncSession, sync_id, token: str) -> None:
    """Release in the caller's transaction, so the lease ends together with the run's results."""
    from sqlalchemy import update
    got = (await db.execute(update(SyncDefinition).where(SyncDefinition.id == sync_id, SyncDefinition.lease_token == token)
                            .values(lease_token=None, lease_expires_at=None, lease_heartbeat_at=None, lease_slot=None)
                            .returning(SyncDefinition.id))).first()
    if got is None:          # INT-N003: the lease expired and another worker took over; this run's writes must not be committed
        raise LeaseLost(409, _LOST)


async def _release_detached(sync_id, token: str) -> None:
    """Release after a failed run from a separate session; if that cannot be done quickly the lease simply expires."""
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as s:
        try:
            await s.execute(text("SET LOCAL lock_timeout = '2s'"))
            await release_sync_lease(s, sync_id, token)
            await s.commit()
        except Exception:
            await s.rollback()


async def _checkpoint(db: AsyncSession, sync_id, token: Optional[str]) -> None:
    """Commit the run's progress, but only while this worker still holds the sync's lease (fenced write)."""
    from sqlalchemy import update
    if token is None:
        await db.flush()
        return
    now = _now()
    got = (await db.execute(update(SyncDefinition).where(SyncDefinition.id == sync_id, SyncDefinition.lease_token == token)
                            .values(lease_expires_at=now + LEASE_TTL, lease_heartbeat_at=now)
                            .returning(SyncDefinition.id))).first()
    if got is None:
        raise LeaseLost(409, _LOST)
    await db.commit()


@asynccontextmanager
async def _leased(db: AsyncSession, sync, lease: Optional[str]):
    """Hold the sync's lease for the body. A lease passed in (scheduler, resume) is used as it is."""
    import asyncio
    if lease is not None:
        yield lease
        return
    sid = sa_inspect(sync).identity[0]
    if sid in db.info.get("ds_released", set()):
        # This session ran the sync a moment ago and released the lease in its possibly still open transaction (a channel
        # applying several files, or a caller running twice before it commits): the row may be locked by this very session,
        # so the lease is taken again here instead of waiting on ourselves.
        tok = await _acquire_here(db, sid)
    else:
        tok = await acquire_sync_lease(sid)
    stop = asyncio.Event()
    hb = asyncio.create_task(_heartbeat(sid, tok, stop))
    try:
        yield tok
    except BaseException:
        stop.set()
        await hb
        await _release_detached(sid, tok)
        raise
    stop.set()
    await hb
    await release_sync_lease(db, sid, tok)
    db.info.setdefault("ds_released", set()).add(sid)


# ── definition packages (M60 INT-057) ────────────────────────────────────────

PACKAGE_FORMAT, PACKAGE_VERSION = "povu.data-sync.definitions", 1
_SECRET_PARAM = re.compile(r"token|key|secret|sig|signature|password|passwd|pwd|auth|credential", re.I)


def scrub_url(url: Optional[str]) -> Optional[str]:
    """A source URL without user:password@ and without query parameters that look like credentials."""
    if not url:
        return url
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    u = urlsplit(url)
    host = u.hostname or ""
    netloc = host + (f":{u.port}" if u.port else "")
    q = urlencode([(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not _SECRET_PARAM.search(k)])
    return urlunsplit((u.scheme, netloc, u.path, q, ""))


def _pkg_sum(defs: list[dict]) -> str:
    return hashlib.sha256(json.dumps(defs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def export_package(db: AsyncSession, ids: Optional[list[uuid.UUID]] = None) -> dict:
    """A versioned JSON package of sync definitions: mapping, schedule, mode (direction, conflict and delete rules), target and
    options. Secrets (bearer tokens, webhook tokens) and run history are never included."""
    from app.services import m50_sync as m50
    q = select(SyncDefinition).order_by(SyncDefinition.name)
    if ids:
        q = q.where(SyncDefinition.id.in_(ids))
    defs = []
    for sy in (await db.execute(q)).scalars():
        opts = {k: v for k, v in (await m50.options(db, sy)).items() if k != "mapping_editor"}
        defs.append({"name": sy.name, "direction": sy.direction, "source_kind": sy.source_kind, "source_url": scrub_url(sy.source_url),
                     "target": sy.target, "key_field": sy.key_field, "mapping": sy.mapping, "conflict_rule": sy.conflict_rule,
                     "delete_mode": sy.delete_mode, "every_minutes": sy.every_minutes, "options": opts})
    return {"format": PACKAGE_FORMAT, "version": PACKAGE_VERSION, "exported_at": _now().isoformat(), "sha256": _pkg_sum(defs),
            "definitions": defs, "notes": "Secrets are not exported. Imported syncs are created inactive; set tokens, then enable."}


async def import_package(db: AsyncSession, pkg: dict, user, *, dry_run: bool = False) -> dict:
    """All-or-nothing import: every definition is validated (format, checksum, mapping against the target, the importer's own
    permission on the target, name not taken) and, if all pass, created INACTIVE with no secret (webhook tokens are issued
    when the sync is enabled by rotating its token)."""
    from app.services import m50_sync as m50
    if not isinstance(pkg, dict) or pkg.get("format") != PACKAGE_FORMAT:
        raise SyncError(422, "This is not a data sync definitions package.")
    if pkg.get("version") != PACKAGE_VERSION:
        raise SyncError(422, f"Unsupported package version {pkg.get('version')!r} (this ERP reads version {PACKAGE_VERSION}).")
    defs = pkg.get("definitions")
    if not isinstance(defs, list) or not defs or len(defs) > 200:
        raise SyncError(422, "The package holds no definitions, or more than 200.")
    if pkg.get("sha256") != _pkg_sum(defs):
        raise SyncError(422, "The package checksum does not match its content; it was changed after export.")
    problems, ready, names = [], [], set()
    taken = set((await db.execute(select(SyncDefinition.name))).scalars())
    for i, d in enumerate(defs):
        label = f"#{i + 1} {d.get('name')!r}" if isinstance(d, dict) else f"#{i + 1}"
        try:
            if not isinstance(d, dict) or any(k not in d for k in ("name", "direction", "source_kind", "target", "key_field", "mapping")):
                raise SyncError(422, "missing fields")
            if d["direction"] not in ("IN", "OUT") or d["source_kind"] not in ("UPLOAD", "HTTP_JSON", "WEBHOOK") \
                    or d.get("conflict_rule", "source_wins") not in ("source_wins", "target_wins", "skip") \
                    or d.get("delete_mode", "ignore") not in ("ignore", "deactivate"):
                raise SyncError(422, "unknown direction, source, conflict rule or delete mode")
            ev = d.get("every_minutes")
            if ev is not None and not (isinstance(ev, int) and 15 <= ev <= 10080):
                raise SyncError(422, "every_minutes must be 15..10080")
            if not str(d["name"]).strip() or len(d["name"]) > 100:
                raise SyncError(422, "bad name")
            if d["name"] in taken or d["name"] in names:
                raise SyncError(409, "a sync with this name already exists")
            names.add(d["name"])
            if d["source_kind"] == "HTTP_JSON" and not d.get("source_url"):
                raise SyncError(422, "a JSON endpoint sync needs its URL")
            if d.get("source_url") and not re.match(r"^https?://\S+$", d["source_url"]):
                raise SyncError(422, "source_url must be http(s)")
            if d["target"] not in TARGETS:
                raise SyncError(422, f"unknown target {d['target']!r}")
            spec = await m50.spec_for(db, d["target"], d.get("options") or {})
            validate_mapping(d["target"], d["key_field"], d["mapping"], spec, d["direction"])
            check_run_permission(user, d["target"], d["direction"], d["mapping"])       # the importer's own right on the target
            ready.append(d)
        except SyncError as e:
            problems.append({"definition": label, "error": str(e)})
        except (ValueError, KeyError, TypeError) as e:
            problems.append({"definition": label, "error": str(e)})
    if problems:
        raise SyncError(422, "Nothing imported: " + "; ".join(f"{p['definition']}: {p['error']}" for p in problems[:10]))
    created = []
    if not dry_run:
        for d in ready:
            sy = SyncDefinition(name=d["name"], direction=d["direction"], source_kind=d["source_kind"], source_url=d.get("source_url"),
                                target=d["target"], key_field=d["key_field"], mapping=d["mapping"], secret=None, active=False,
                                conflict_rule=d.get("conflict_rule", "source_wins"), delete_mode=d.get("delete_mode", "ignore"),
                                every_minutes=d.get("every_minutes"), created_by=user.username, history=[])
            db.add(sy)
            await db.flush()
            if d.get("options"):
                await m50.set_options(db, sy.id, d["options"])
            created.append({"id": str(sy.id), "name": sy.name})
    return {"dry_run": dry_run, "valid": len(ready), "created": created}


# ── data quality ─────────────────────────────────────────────────────────────

async def quality(db: AsyncSession) -> dict:
    from app.models.crm import CRMContact
    from app.models.sales import Customer
    from app.services.customer_data_service import norm_email, norm_name, norm_phone
    out = {}
    for name, M, label in (("customers", Customer, "name"), ("crm_contacts", CRMContact, "full_name")):
        rows = (await db.execute(select(M.id, getattr(M, label), M.email, M.phone))).all()
        total = len(rows)
        miss_e = sum(1 for r in rows if not r[2])
        miss_p = sum(1 for r in rows if not r[3])
        bad_e = [str(r[2]) for r in rows if r[2] and not norm_email(r[2])]
        fmt = [{"id": str(r[0]), "field": "phone", "value": r[3], "suggest": norm_phone(r[3])}
               for r in rows if r[3] and norm_phone(r[3]) and norm_phone(r[3]) != r[3]]
        names: dict = {}
        for r in rows:
            names.setdefault(norm_name(r[1]), 0)
            names[norm_name(r[1])] += 1
        dups = sum(c - 1 for c in names.values() if c > 1)
        score = round(100 * (1 - (miss_e + miss_p + len(bad_e) + dups) / (4 * total)), 1) if total else None
        out[name] = {"total": total, "missing_email": miss_e, "missing_phone": miss_p, "invalid_email": len(bad_e),
                     "possible_duplicates": dups, "score": score, "recommendations": fmt[:50]}
    return out


async def snapshot(db: AsyncSession, day: Optional[date] = None) -> None:
    from sqlalchemy.dialects.postgresql import insert
    day = day or date.today()
    q = await quality(db)
    for entity, m in q.items():
        m = {k: v for k, v in m.items() if k != "recommendations"}
        await db.execute(insert(DataQualitySnapshot).values(id=uuid.uuid4(), day=day, entity=entity, metrics=m)
                         .on_conflict_do_update(constraint="uq_dq_snapshot_day", set_={"metrics": m}))


LEASE_TTL = timedelta(minutes=10)           # a claimed slot is owned for this long without a heartbeat
LEASE_HEARTBEAT_EVERY = LEASE_TTL / 4


async def claim_due(db: AsyncSession, limit: int = 5) -> list[tuple[SyncDefinition, str, bool]]:
    """M60 INT-026/149: lease the due scheduled syncs. A lease is a token + expiry + heartbeat on the definition; next_run_at is NOT
    moved here (only on completion). While a lease is live no other worker claims the sync; a worker that died leaves a lease that
    expires, and the slot is then recovered (third element True) and run again. Commits the claim before returning."""
    now = _now()
    due = (await db.execute(select(SyncDefinition).where(SyncDefinition.active.is_(True), SyncDefinition.every_minutes.is_not(None),
                                                         SyncDefinition.source_kind == "HTTP_JSON",
                                                         (SyncDefinition.next_run_at.is_(None)) | (SyncDefinition.next_run_at <= now),
                                                         (SyncDefinition.lease_expires_at.is_(None)) | (SyncDefinition.lease_expires_at <= now),
                                                         ~_open_out_runs(SyncDefinition.id).exists())
                              .order_by(SyncDefinition.next_run_at.asc().nullsfirst()).limit(limit)
                              .with_for_update(skip_locked=True, of=SyncDefinition))).scalars().all()
    out = []
    for s in due:
        recovered = s.lease_token is not None and s.lease_slot is not None   # a scheduled slot that never completed (a manual
        #                                                    run's lease has no slot; it simply expired and is taken over)
        if recovered:
            db.add(SyncRun(sync_id=s.id, version=s.version, trigger="SCHEDULED", status="FAILED", run_by=s.created_by or "scheduler",
                           errors=[{"error": "A previous scheduled run did not finish (worker stopped or lost its lease; last heartbeat "
                                             f"{s.lease_heartbeat_at.isoformat() if s.lease_heartbeat_at else 'never'}). The slot was recovered."}],
                           finished_at=now, counts={}))
        token = str(uuid.uuid4())
        s.lease_token, s.lease_expires_at, s.lease_heartbeat_at, s.lease_slot = token, now + LEASE_TTL, now, s.next_run_at or now
        out.append((s, token, recovered))
    await db.commit()
    return out


async def _heartbeat(sync_id, token: str, stop) -> None:
    """Keep the lease alive from a separate short session while the run is in progress."""
    import asyncio
    from sqlalchemy import update
    from app.db.session import AsyncSessionLocal
    while True:
        try:
            await asyncio.wait_for(stop.wait(), LEASE_HEARTBEAT_EVERY.total_seconds())
            return
        except asyncio.TimeoutError:
            pass
        async with AsyncSessionLocal() as hb:
            try:                       # SKIP LOCKED: the run's own transaction may hold the row; its checkpoint renews the lease then
                now = _now()
                mine = (select(SyncDefinition.id).where(SyncDefinition.id == sync_id, SyncDefinition.lease_token == token)
                        .with_for_update(skip_locked=True).scalar_subquery())
                await hb.execute(update(SyncDefinition).where(SyncDefinition.id == mine)
                                 .values(lease_expires_at=now + LEASE_TTL, lease_heartbeat_at=now))
                await hb.commit()
            except Exception:          # a failed beat must not end the run; the next beat or checkpoint renews the lease
                await hb.rollback()


async def complete_lease(db: AsyncSession, sync_id, token: str) -> None:
    """The slot is done: only now does next_run_at move forward, and the lease is released."""
    from sqlalchemy import update
    s = await db.get(SyncDefinition, sync_id)
    got = (await db.execute(update(SyncDefinition).where(SyncDefinition.id == sync_id, SyncDefinition.lease_token == token)
                            .values(next_run_at=_now() + timedelta(minutes=(s.every_minutes if s else None) or 15), lease_token=None,
                                    lease_expires_at=None, lease_heartbeat_at=None, lease_slot=None)
                            .returning(SyncDefinition.id))).first()
    if got is None:                                       # INT-N003: a stale worker; its results are rolled back by the caller
        raise LeaseLost(409, _LOST)


async def tick(db: AsyncSession) -> int:
    import asyncio
    n = await resume_pending(db)
    for sid, token in [(s.id, t) for s, t, _recovered in await claim_due(db)]:   # ids: a rollback below expires the rows
        s, stop = await db.get(SyncDefinition, sid), asyncio.Event()
        hb = asyncio.create_task(_heartbeat(sid, token, stop))
        try:
            try:
                owner = await authorize_owner(db, s)
                if s.direction == "IN":
                    await run_in(db, s, await pull(s), dry_run=False, user=owner.username, trigger="SCHEDULED", actor=owner,
                                 lease=token)
                else:
                    await run_out(db, s, dry_run=False, user=owner.username, actor=owner, trigger="SCHEDULED", lease=token)
            except Exception as e:                     # a bug or a bad source must not stop the other syncs or leave the lease hanging
                await db.rollback()
                await db.refresh(s)                       # the rollback expired it
                msg = str(e) if isinstance(e, SyncError) else f"unexpected {type(e).__name__}: {e}"
                if isinstance(e, SourceUnavailable):      # source down: keep the slot as RETRY_PENDING, resumed with back-off
                    db.add(SyncRun(sync_id=s.id, version=s.version, trigger="SCHEDULED", status="RETRY_PENDING", errors=[{"error": msg}],
                                   run_by=s.created_by or "scheduler", counts={}, retries=0, next_retry_at=_now() + retry_delay(0)))
                elif msg.startswith("owner lacks permission"):
                    await fail_without_running(db, s, "SCHEDULED", msg)
                else:
                    db.add(SyncRun(sync_id=s.id, version=s.version, trigger="SCHEDULED", status="FAILED", errors=[{"error": msg}],
                                   run_by=s.created_by or "scheduler", finished_at=_now()))
            try:
                await complete_lease(db, sid, token)
            except LeaseLost:                             # INT-N003: lost the slot meanwhile; the new holder runs it
                await db.rollback()
                continue
            await db.commit()
        finally:
            stop.set()
            await hb
        n += 1
    return n
