"""eTIMS offline retry queue (M60 INT-077): resend invoices that could not reach KRA (status RETRY_PENDING).

Each submission keeps its request payload, so a resend is the same invoice number. Backoff doubles from 1 minute up to 60;
after max_attempts the submission is left as ERROR for a person (the manual retry endpoint still works)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Text, cast, func, literal, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tax_regulatory import ETimsStatus, ETimsSubmission

log = logging.getLogger(__name__)


def due_for_retry(sub: Any, now: datetime, max_attempts: int) -> bool:
    attempts = sub.attempt_count or 0
    if sub.status != ETimsStatus.RETRY_PENDING or attempts >= max_attempts or not sub.request_payload:
        return False
    wait = min(60, 2 ** max(attempts - 1, 0))  # minutes
    return sub.last_attempt_at is None or now - sub.last_attempt_at >= timedelta(minutes=wait)


async def run_retry_queue(db: AsyncSession, connector: Any, now: Optional[datetime] = None, max_attempts: int = 8,
                          limit: int = 50) -> Dict[str, Any]:
    from app.api.v1.endpoints.tax_regulatory import _apply_etims_response_to_submission
    now = now or datetime.now(timezone.utc)
    # INT-N018: only rows that are due (or to be given up) are selected, so rows still in back-off never fill the batch and starve a due
    # one behind them; the longest-waiting first
    t = ETimsSubmission.__table__
    due = or_(ETimsSubmission.attempt_count >= max_attempts, ETimsSubmission.request_payload.is_(None),
              cast(ETimsSubmission.request_payload, Text).in_(("null", "{}")), ETimsSubmission.last_attempt_at.is_(None),
              ETimsSubmission.last_attempt_at <= literal(now) - literal_column("interval '1 minute'") * func.least(
                  60, func.power(2, func.greatest(t.c.attempt_count - 1, 0))))
    ids: List = (await db.execute(select(ETimsSubmission.id).where(ETimsSubmission.status == ETimsStatus.RETRY_PENDING, due)
                                  .order_by(ETimsSubmission.last_attempt_at.asc().nullsfirst(), ETimsSubmission.created_at)
                                  .limit(limit))).scalars().all()
    sent = accepted = still_pending = gave_up = errors = 0
    for sid in ids:
        # own audit A10: claim the row (another process running the same queue skips it) and commit each submission on its own,
        # so KRA never receives the same invoice twice from two workers and a finished answer is never overwritten
        sub = (await db.execute(select(ETimsSubmission).where(
            ETimsSubmission.id == sid, ETimsSubmission.status == ETimsStatus.RETRY_PENDING)
            .with_for_update(skip_locked=True))).scalar_one_or_none()
        if sub is None:
            continue
        try:
            if (sub.attempt_count or 0) >= max_attempts:
                sub.status, sub.error_code = ETimsStatus.ERROR, "RETRIES_EXHAUSTED"
                gave_up += 1
            elif not sub.request_payload:      # INT-N018: nothing to resend; a person re-submits it
                sub.status, sub.error_code = ETimsStatus.ERROR, "NO_PAYLOAD"
                gave_up += 1
            elif due_for_retry(sub, now, max_attempts):
                result = await connector.submit_invoice(sub.request_payload)
                _apply_etims_response_to_submission(sub, sub.request_payload, result, now, increment_attempt=True,
                                                    update_transmitted=True)
                sent += 1
                accepted += result.status == "ACCEPTED"
                still_pending += result.status == "RETRY_PENDING"
            await db.commit()
        except Exception as e:  # noqa: BLE001 - INT-N018: one bad row never stops the rest of the queue
            log.exception("eTIMS retry of submission %s failed", sid)
            await db.rollback()
            errors += 1
            row = (await db.execute(select(ETimsSubmission).where(
                ETimsSubmission.id == sid, ETimsSubmission.status == ETimsStatus.RETRY_PENDING)
                .with_for_update(skip_locked=True))).scalar_one_or_none()
            if row is not None:                # counted as a try, so it backs off instead of being retried at once
                row.attempt_count, row.last_attempt_at = (row.attempt_count or 0) + 1, now
                row.error_code, row.error_message = "RETRY_ERROR", f"{type(e).__name__}: {e}"[:500]
                await db.commit()
    return {"examined": len(ids), "sent": sent, "accepted": accepted, "still_pending": still_pending, "gave_up": gave_up,
            "errors": errors}
