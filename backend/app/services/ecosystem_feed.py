"""M57.S03.T001 commit-ordered per-company change feed and consistent snapshots (contract change_feed_page / snapshot_manifest).

Capture: a trigger on each source table writes sync_change_events in the writer's transaction (migration 20261215_0106), so a row
exists exactly when its change commits; it has no sequence yet.
Sequencing: before every read the company's committed, unnumbered rows get the next numbers under a per-company advisory lock.
Rows still uncommitted are invisible to that statement and get later numbers when they commit, so the numbering follows commit
visibility: a client that applied sequence N never receives a change that committed before N later (no "late lower id" holes as
with insert-ordered ids), and the sequence is gap-free per company. version counts the record's changes; committed_at is the time
the committed change was numbered.
Retention: an event superseded (same record, later event) for longer than SYNC_FEED_RETENTION_DAYS is pruned; the latest event of
every record (incl. tombstones) is kept, so a snapshot can always be rebuilt. A cursor that points before a pruned event, or past
the end (e.g. after a restore), is `cursor_expired` (410): the client takes a snapshot and resumes from its resume_cursor.
Snapshot: the latest event of every record with sequence <= as_of (tombstones excluded), paged by record id, for
SYNC_SNAPSHOT_TTL_MINUTES (kept far below the retention so its rows cannot be pruned while it is open).
"""
from __future__ import annotations

import base64
import math
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

FEED_ENTITIES = ("product", "product_barcode", "material", "packaging_item", "supplier", "supplier_price", "warehouse", "fx_rate", "crosswalk",
                 "bom", "bom_line", "lot", "stock_balance", "filling_target",
                 "pilot_batch_result", "formula_release_decision", "coa_result")   # M60: FormuLab chain
PAGE_MAX, SNAPSHOT_PAGE = 1000, 500


def _cfg(name: str, default: int) -> int:
    return int(getattr(settings, name, default) or default)


class FeedError(HTTPException):
    """Carries the contract error code; the endpoint renders the contract error envelope."""
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(status, detail=detail)
        self.code = code


def encode_cursor(company_id, sequence: int) -> str:
    return base64.urlsafe_b64encode(f"v1:{company_id}:{sequence}".encode()).decode().rstrip("=")


def decode_cursor(company_id, cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        tag, cid, seq = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode().split(":")
        seq = int(seq)
        if tag != "v1" or seq < 0:
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        raise FeedError(422, "validation_failed", "The cursor is not a cursor of this feed.")
    if cid != str(company_id):
        raise FeedError(422, "validation_failed", "The cursor belongs to another company.")
    return seq


def _ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _event(row, company_id) -> dict:
    ev = {"sequence": row.sequence, "event_id": str(row.event_id), "company_id": str(company_id), "entity": row.entity,
          "record_id": str(row.record_id), "op": row.op, "version": row.version, "committed_at": _ts(row.committed_at)}
    if row.op == "upsert":
        ev["data"] = row.data
    return ev


async def sequence_pending(db: AsyncSession, company_id) -> int:
    """Number this company's committed, unnumbered events; prune superseded old ones. Returns the high watermark."""
    c = {"c": company_id}
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"sync_feed:{company_id}"})
    # a new statement after the lock: it sees every row committed before the lock was granted (READ COMMITTED)
    await db.execute(text("""
        WITH pending AS (
          SELECT id, record_id, row_number() OVER (ORDER BY id) AS rn,
                 row_number() OVER (PARTITION BY record_id ORDER BY id) AS vrn
          FROM sync_change_events WHERE company_id = :c AND sequence IS NULL),
        base AS (SELECT COALESCE(max(sequence), 0) AS s FROM sync_change_events WHERE company_id = :c),
        prior AS (SELECT record_id, max(version) AS v FROM sync_change_events
                  WHERE company_id = :c AND sequence IS NOT NULL AND record_id IN (SELECT record_id FROM pending) GROUP BY record_id)
        UPDATE sync_change_events e SET sequence = base.s + p.rn, version = COALESCE(prior.v, 0) + p.vrn,
                                        committed_at = clock_timestamp()
        FROM pending p CROSS JOIN base LEFT JOIN prior ON prior.record_id = p.record_id
        WHERE e.id = p.id"""), c)
    cutoff = datetime.now(timezone.utc) - timedelta(days=_cfg("SYNC_FEED_RETENTION_DAYS", 30))
    await db.execute(text("""
        DELETE FROM sync_change_events e WHERE e.company_id = :c AND e.sequence IS NOT NULL AND EXISTS (
          SELECT 1 FROM sync_change_events s WHERE s.company_id = :c AND s.record_id = e.record_id
            AND s.sequence > e.sequence AND s.committed_at < :cut)"""), {**c, "cut": cutoff})
    return (await db.execute(text("SELECT COALESCE(max(sequence), 0) FROM sync_change_events WHERE company_id = :c"), c)).scalar()


async def feed_page(db: AsyncSession, company_id, cursor: str | None, limit: int = 500) -> dict:
    after = decode_cursor(company_id, cursor)
    limit = max(1, min(int(limit), PAGE_MAX))
    high = await sequence_pending(db, company_id)
    kept = (await db.execute(text("SELECT count(*) FROM sync_change_events WHERE company_id = :c AND sequence > :a"),
                             {"c": company_id, "a": after})).scalar()
    if after > high or kept != high - after:   # past the end (restore) or events after the cursor were pruned
        raise FeedError(410, "cursor_expired", "The cursor is outside the retained feed; take a snapshot and resume from it.")
    rows = (await db.execute(text(
        "SELECT * FROM sync_change_events WHERE company_id = :c AND sequence > :a ORDER BY sequence LIMIT :l"),
        {"c": company_id, "a": after, "l": limit})).all()
    last = rows[-1].sequence if rows else after
    return {"company_id": str(company_id), "events": [_event(r, company_id) for r in rows], "next_cursor": encode_cursor(company_id, last),
            "has_more": last < high, "high_watermark": high}




async def create_snapshot(db: AsyncSession, company_id) -> dict:
    from app.models.ecosystem_sync import SyncSnapshot
    high = await sequence_pending(db, company_id)
    counts = dict((await db.execute(text("""
    SELECT entity, count(*) FROM (SELECT DISTINCT ON (record_id) entity, op FROM sync_change_events
                                  WHERE company_id = :c AND sequence IS NOT NULL AND sequence <= :s
                                  ORDER BY record_id, sequence DESC) latest
    WHERE op = 'upsert' GROUP BY entity"""),
                                    {"c": company_id, "s": high})).all())
    snap = SyncSnapshot(id=uuid.uuid4(), as_of_sequence=high,
                        expires_at=datetime.now(timezone.utc) + timedelta(minutes=_cfg("SYNC_SNAPSHOT_TTL_MINUTES", 60)))
    db.add(snap)
    await db.flush()
    return {"company_id": str(company_id), "snapshot_id": str(snap.id), "as_of_sequence": high,
            "entities": [{"entity": e, "count": counts.get(e, 0), "pages": math.ceil(counts.get(e, 0) / SNAPSHOT_PAGE)}
                         for e in FEED_ENTITIES],
            "resume_cursor": encode_cursor(company_id, high), "expires_at": _ts(snap.expires_at)}


async def snapshot_page(db: AsyncSession, company_id, snapshot_id: uuid.UUID, entity: str, page: int) -> dict:
    from app.models.ecosystem_sync import SyncSnapshot
    snap = await db.get(SyncSnapshot, snapshot_id)
    if snap is None:
        raise FeedError(404, "not_found", "Unknown snapshot.")
    if snap.expires_at <= datetime.now(timezone.utc):
        raise FeedError(410, "cursor_expired", "The snapshot has expired; take a new snapshot.")
    if entity not in FEED_ENTITIES or page < 1:
        raise FeedError(422, "validation_failed", "Unknown entity or page.")
    rows = (await db.execute(text("""
    SELECT * FROM (SELECT DISTINCT ON (record_id) * FROM sync_change_events
                   WHERE company_id = :c AND sequence IS NOT NULL AND sequence <= :s ORDER BY record_id, sequence DESC) latest
    WHERE op = 'upsert' AND entity = :e ORDER BY record_id LIMIT :l OFFSET :o"""),
                             {"c": company_id, "s": snap.as_of_sequence, "e": entity, "l": SNAPSHOT_PAGE,
                              "o": (page - 1) * SNAPSHOT_PAGE})).all()
    return {"snapshot_id": str(snap.id), "as_of_sequence": snap.as_of_sequence, "entity": entity, "page": page,
            "events": [_event(r, company_id) for r in rows]}
