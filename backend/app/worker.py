"""Background worker process (M57.S01.T013): runs the ERP's background loops outside the web workers.

Production runs `python -m app.worker` as its own service and sets RUN_BACKGROUND_JOBS_IN_WEB=false on the web service, so N web
workers no longer run N copies of every loop (the loops stay safe with several copies, see docs/JOBS_AUDIT.md, so more than one
worker process is allowed). Development keeps the default (loops inside the single web process).
"""
from __future__ import annotations

import asyncio
import logging
import signal
from contextlib import suppress


def job_factories():
    """(task name, coroutine factory) for every background loop. Per-process settings refresh is not here: every web process
    keeps its own (app.main.run_provider_credentials_refresh)."""
    from app.services.approval_inbox_service import run_approval_notifier
    from app.services.booking_service import run_reminders
    from app.services.brand_vault_service import run_brand_vault_sync
    from app.services.calendar_sync_service import run_calendar_sync
    from app.services.cbk_rates import run_cbk_rates
    from app.services.connect_assistant import run_connect_assistant
    from app.services.connect_directory import run_connect_deprovision, run_connect_team_rooms
    from app.services.crm_automation_service import run_crm_automation
    from app.services.crm_chat_service import run_purge
    from app.services.ecosystem_feed import run_feed_maintainer
    from app.services.email_mailbox_service import run_mailbox_sync
    from app.services.field_daily_summary import run_field_daily_summary
    from app.services.mqtt_bridge import run_mqtt_bridge
    from app.services.quota_service import run_weekly_snapshots
    from app.services.formulab_reconciliation import run_reconciliation_loop
    from app.services.shelf_life_service import run_retest_sweep
    from app.services.transcription_service import run_pending as run_transcriptions
    from app.services.web_push_service import run_push_retry
    from app.services.webhook_dispatcher import run_webhook_dispatcher

    return [
        ("webhook-dispatcher", run_webhook_dispatcher), ("mqtt-bridge", run_mqtt_bridge), ("crm-automation", run_crm_automation),
        ("cbk-rates", run_cbk_rates), ("mailbox-sync", run_mailbox_sync), ("calendar-sync", run_calendar_sync),
        ("booking-reminders", run_reminders), ("quota-snapshots", run_weekly_snapshots),
        ("call-transcription", run_transcriptions), ("chat-purge", run_purge), ("approval-notifier", run_approval_notifier),
        ("connect-deprovision", run_connect_deprovision),
        ("connect-team-rooms", run_connect_team_rooms), ("web-push-retry", run_push_retry),
        ("connect-assistant", run_connect_assistant), ("field-daily-summary", run_field_daily_summary),
        ("brand-vault-sync", run_brand_vault_sync),
        ("sync-feed-maintainer", run_feed_maintainer),
        ("lot-retest-sweep", run_retest_sweep),
        ("formulab-reconciliation", run_reconciliation_loop),
    ]


def start_jobs() -> list[asyncio.Task]:
    return [asyncio.create_task(factory(), name=name) for name, factory in job_factories()]


async def stop_jobs(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


async def main() -> None:
    from app.core.config import settings
    from app.main import run_provider_credentials_refresh

    logging.basicConfig(level=logging.INFO)
    logging.getLogger(__name__).info("Starting %s background worker", settings.PROJECT_NAME)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):   # Windows: Ctrl+C still raises KeyboardInterrupt
            loop.add_signal_handler(sig, stop.set)
    tasks = start_jobs() + [asyncio.create_task(run_provider_credentials_refresh(), name="provider-credentials")]
    try:
        await stop.wait()
    finally:
        await stop_jobs(tasks)


if __name__ == "__main__":
    asyncio.run(main())
