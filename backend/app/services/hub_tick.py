"""Background jobs added in M45/M46, run from the CRM automation loop (every 15 s). Each job uses its own session and
is isolated: one failing job never stops the others. Jobs are idempotent and cheap when there is nothing to do.

Daily steps keep a per-step ledger (ci_settings key "daily_ledger": {step: last successful day}), claimed under an
advisory lock, so one failing step is retried on the next tick without skipping the others, and two workers never
run the same step twice (M46.S01.T008).
"""
from __future__ import annotations

import logging
from datetime import date

logger = logging.getLogger(__name__)


async def _step_customer_intel(db) -> None:
    from app.services import customer_intel_service as ci
    await ci.run_daily(db)


async def _step_source_retention(db) -> None:
    from app.services.customer_data_service import purge_expired
    await purge_expired(db)


async def _step_sensitive_retention(db) -> None:
    from app.services.sensitive_service import apply_retention
    await apply_retention(db)


async def _step_dq_snapshot(db) -> None:
    from app.services.data_sync_service import snapshot
    await snapshot(db)


async def _step_renewals(db) -> None:
    from app.services import cpq_service
    await cpq_service.renewals_tick(db)


async def _step_billing(db) -> None:
    from app.services import cpq_service
    await cpq_service.billing_tick(db)


async def _step_smart_properties(db) -> None:     # M47.S01.T010 rule-filled contact properties
    from app.services import crm_contact_service
    await crm_contact_service.recompute_smart_properties(db)


async def _step_expire_payment_attempts(db) -> None:
    from app.services import payment_link_service
    await payment_link_service.expire_stale(db)


async def _step_field_timing_retention(db) -> None:   # P-5: phone screen timings are kept 60 days
    from datetime import datetime, timezone
    from sqlalchemy import delete
    from app.api.v1.endpoints.field_app import TIMING_KEEP
    from app.models.field_ops import FieldScreenTiming
    await db.execute(delete(FieldScreenTiming).where(FieldScreenTiming.measured_at < datetime.now(timezone.utc) - TIMING_KEEP))


async def _step_kebs_expiry_alerts(db) -> None:   # M60 INT-097: 90/60/30 day KEBS permit alerts
    from app.services.kebs_compliance import run_expiry_alerts
    await run_expiry_alerts(db)


async def _step_integration_log_retention(db) -> None:   # M60 INT-001: integration_logs kept INTEGRATION_LOG_RETENTION_DAYS
    from app.core.tenant_context import for_each_company
    from app.db.session import AsyncSessionLocal
    from app.services.integration_service import purge_old_logs

    async def _one():
        async with AsyncSessionLocal() as s:
            await purge_old_logs(s)
            await s.commit()
    await for_each_company(_one)


async def _step_sync_input_retention(db) -> None:   # M60 INT-R023: stored sync inputs kept SYNC_INPUT_RETENTION_DAYS
    from app.core.tenant_context import for_each_company
    from app.db.session import AsyncSessionLocal
    from app.services.data_sync_service import purge_old_inputs

    async def _one():
        async with AsyncSessionLocal() as s:
            await purge_old_inputs(s)
            await s.commit()
    await for_each_company(_one)


DAILY = {"customer_intel": _step_customer_intel, "source_retention": _step_source_retention,
         "sensitive_retention": _step_sensitive_retention, "dq_snapshot": _step_dq_snapshot,
         "renewals": _step_renewals, "billing": _step_billing, "smart_properties": _step_smart_properties,
         "field_timing_retention": _step_field_timing_retention, "kebs_expiry_alerts": _step_kebs_expiry_alerts,
         "integration_log_retention": _step_integration_log_retention, "sync_input_retention": _step_sync_input_retention}


async def run_daily_steps(db, today: date | None = None) -> dict:
    """Run each daily step at most once per day; a failure is logged and retried later. Returns {step: status}."""
    from sqlalchemy import text
    from app.models.customer_intel import CISetting
    today = today or date.today()
    out = {}
    for name, fn in DAILY.items():
        got = (await db.execute(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": f"daily:{name}"})).scalar()
        if not got:
            out[name] = "busy"
            await db.rollback()
            continue
        row = await db.get(CISetting, "daily_ledger")
        ledger = dict(row.value) if row else {}
        if ledger.get(name) == today.isoformat():
            out[name] = "done"
            await db.rollback()
            continue
        try:
            await fn(db)
            row = await db.get(CISetting, "daily_ledger")
            ledger = dict(row.value) if row else {}
            ledger[name] = today.isoformat()
            if row is None:
                db.add(CISetting(key="daily_ledger", value=ledger, updated_by="scheduler"))
            else:
                row.value = ledger
            await db.commit()
            out[name] = "ran"
        except Exception:
            await db.rollback()
            logger.exception("daily step %s failed; it is retried on the next tick", name)
            out[name] = "failed"
    return out


async def _daily(db) -> None:
    await run_daily_steps(db)


async def _payment_attempts(db) -> None:
    """Every company's payment attempts (INT-R019: the tick session alone sees only the default company)."""
    from app.core.tenant_context import for_each_company
    from app.db.session import AsyncSessionLocal
    from app.services import card_payment_service   # M48.S01.T010: verify card payments whose IPN never came

    async def _one():
        async with AsyncSessionLocal() as s:
            await _step_expire_payment_attempts(s)
            await s.commit()
            await card_payment_service.poll_open(s)
    await for_each_company(_one)


async def _agents(db) -> None:
    from app.services import agent_service
    await agent_service.tick(db)


async def _warehouse_exports(db) -> None:
    from app.services import warehouse_export_service
    await warehouse_export_service.tick(db)


async def _sla(db) -> None:
    from app.services import service_desk_service
    await service_desk_service.tick(db)
    await db.commit()


async def _data_sync(db) -> None:
    from app.services import data_sync_service
    await data_sync_service.tick(db)
    from app.services import m60_sync_channels   # M60.G4: syncs bound to a Google Sheet / SFTP channel
    await m60_sync_channels.tick(db)
    from app.services import m60_accountant_package   # M60.G4: scheduled accountant package
    await m60_accountant_package.tick(db)


async def _reconcile(db) -> None:
    """M52.S01.T003: scheduled reconcile of M-Pesa pushes, e-sign envelopes and stale media jobs (each isolated)."""
    from app.services import m52_reconcile as rc
    for name, fn in (("mpesa", rc.mpesa_pending_tick), ("esign", rc.esign_open_tick), ("media", rc.media_recovery_tick), ("dead_letters", rc.dead_letter_recovery_tick)):
        try:
            await fn(db)
        except Exception:
            await db.rollback()
            logger.exception("reconcile %s failed", name)


async def _pos_holds(db) -> None:
    """M56.S02.T001: held POS carts past their expiry are released."""
    from app.api.v1.endpoints.pos import release_expired_holds
    await release_expired_holds(db)


async def _social_dm(db) -> None:
    """M56.S04.T001: due comment-to-DM replies (requeued ones after their backoff)."""
    from app.services import social_automation_service as sas
    await sas.process_due(db)


async def _textbacks(db) -> None:
    """M56.S04.T002: due missed-call text-backs (retries after their backoff)."""
    from app.services import textback_service
    await textback_service.process_due(db)


async def _voice_ai_stale(db) -> None:
    """M56.S06.T001: close voice-agent calls whose worker went away (no orphan CallLog)."""
    from app.services import voice_ai_service
    await voice_ai_service.close_stale(db)
    await db.commit()


async def _voice_campaigns(db) -> None:
    """M56.S06.T002: outbound AI campaign dials (write-ahead, calling hours, DNC); commits itself."""
    from app.services import voice_campaign_service
    await voice_campaign_service.tick(db)


async def _integration_sla(db) -> None:   # M60 INT-055: connectors past their SLA target alert the integration admins
    from app.core.tenant_context import for_each_company
    from app.db.session import AsyncSessionLocal
    from app.services.integration_resilience import check_sla

    async def _one():
        async with AsyncSessionLocal() as s:
            await check_sla(s)
    await for_each_company(_one)


async def _ecommerce_reconcile(db) -> None:
    """M60 INT-080: web-shop orders cancelled / edited / refunded after import (webhooks are the fast path, this is the safety net)."""
    from app.services import ecommerce_jobs
    await ecommerce_jobs.hub_job(db)


async def _etims_retry(db) -> None:
    """M60 INT-077: invoices KRA could not take (offline) are resent; does nothing in simulation mode."""
    from app.core.config import settings
    if (settings.ETIMS_PROVIDER or "simulation") == "simulation":
        return
    from app.core.tenant_context import for_each_company
    from app.db.session import AsyncSessionLocal
    from app.services.etims_connector import get_etims_connector
    from app.services.etims_retry_queue import run_retry_queue

    async def _one():                               # INT-R019: every company's queue, not only the default company's
        async with AsyncSessionLocal() as s:
            await run_retry_queue(s, get_etims_connector(settings))
    await for_each_company(_one)


JOBS = [_reconcile, _daily, _payment_attempts, _agents, _warehouse_exports, _sla, _data_sync, _pos_holds, _social_dm, _textbacks,
        _voice_ai_stale, _voice_campaigns, _ecommerce_reconcile, _etims_retry, _integration_sla]


async def tick() -> None:
    from app.db.session import AsyncSessionLocal
    from app.services.job_heartbeats import beat   # M56.S05.T001
    for job in JOBS:
        name = "hub." + job.__name__.lstrip("_")
        try:
            async with AsyncSessionLocal() as db:
                await job(db)
        except Exception:
            logger.exception("hub job %s failed", job.__name__)
            await beat(name, ok=False)
            continue
        await beat(name)
