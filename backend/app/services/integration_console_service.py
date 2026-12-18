"""Integration console (M36.S05.T003): one evidence-based health row per connector, mapping health,
retry with exponential backoff and scoped manual sync.

Health is never assumed: a connector is HEALTHY only when its most recent recorded run succeeded;
without credentials it is NOT_CONNECTED; stub connectors are STUB_ONLY; with no recorded run it is NO_DATA.
Secrets are never returned (credential status is set / not set only) and error texts are scrubbed.
"""
from __future__ import annotations

import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.secret_masking import mask_text
from app.core.integration_capabilities import (
    IntegrationCapabilityStatus as Cap,
    effective_capability_status,
    list_integration_capabilities,
)
from app.models.integrations import (
    EcommerceOrderMapping,
    EcommerceProductMapping,
    IntegrationLog,
    IntegrationLogStatus,
    IntegrationProvider,
)

BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 6 * 3600
LOG_REF = "console:"  # IntegrationLog.reference prefix for console-run syncs

# capability → (credential store key, IntegrationLog provider used for its runs)
CRED_KEY = {"MPESA_DARAJA": "mpesa", "WHATSAPP": "whatsapp"}
LOG_PROVIDER = {"ECOMMERCE_SYNC": IntegrationProvider.SHOPIFY,
                "IOT": IntegrationProvider.IOT,
                "BARCODE_PRINTING": IntegrationProvider.BARCODE}
ADS_ADAPTER = {"META_ADS": "meta", "GOOGLE_ADS": "google", "LINKEDIN_ADS": "linkedin", "TIKTOK_ADS": "tiktok"}
ROW_KEYS = ("imported", "rows", "published", "reconciled", "rechecked")  # result counters that count as rows moved
TEST_REF = "console-test:"  # IntegrationLog.reference prefix for console connection tests

def scrub(text: Optional[str]) -> Optional[str]:
    """Error text safe to show: no credential-looking values, no user:pass@ in URLs, bounded length."""
    return mask_text(text, 300) if text else None


def backoff_until(consecutive_failures: int, last_failure_at: Optional[datetime]) -> Optional[datetime]:
    """Exponential backoff after failures: 1, 2, 4 … minutes, capped at 6 hours. None when no wait applies."""
    if consecutive_failures <= 0 or last_failure_at is None:
        return None
    wait = min(BACKOFF_BASE_SECONDS * 2 ** (consecutive_failures - 1), BACKOFF_MAX_SECONDS)
    return last_failure_at + timedelta(seconds=wait)


def _ok(status) -> bool:
    return status == IntegrationLogStatus.SUCCESS


async def _runs(db: AsyncSession, key: str) -> list[IntegrationLog]:
    """Most recent recorded runs of a connector (its own provider logs, or console runs for it)."""
    prov = LOG_PROVIDER.get(key)
    cond = IntegrationLog.reference == LOG_REF + key
    if prov is not None:
        cond = cond | (IntegrationLog.provider == prov)
    q = select(IntegrationLog).where(cond, IntegrationLog.integration_type != "TEST", IntegrationLog.status.in_(
        [IntegrationLogStatus.SUCCESS, IntegrationLogStatus.FAILED])).order_by(IntegrationLog.created_at.desc()).limit(20)
    return list((await db.execute(q)).scalars().all())


def _streak(runs: list[IntegrationLog]) -> int:
    n = 0
    for r in runs:
        if _ok(r.status):
            break
        n += 1
    return n


async def _mailboxes(db: AsyncSession) -> dict:
    from app.models.email_integration import EmailAccount
    rows = (await db.execute(select(EmailAccount).where(EmailAccount.is_active.is_(True),
                                                        EmailAccount.imap_host.is_not(None)))).scalars().all()
    return {"connected": len(rows), "with_errors": sum(1 for a in rows if a.sync_error),
            "last_sync_at": max((a.last_sync_at for a in rows if a.last_sync_at), default=None),
            "last_error": scrub(next((a.sync_error for a in rows if a.sync_error), None))}


async def _counts(db: AsyncSession, model, *where) -> dict:
    rows = (await db.execute(select(model.sync_status, func.count()).where(*where).group_by(model.sync_status))).all()
    return {getattr(s, "value", str(s)): n for s, n in rows}


async def _webhooks(db: AsyncSession) -> dict:
    from app.models.webhook import DeliveryAttempt, DeliveryStatus
    rows = (await db.execute(select(DeliveryAttempt.status, func.count()).group_by(DeliveryAttempt.status))).all()
    by = {getattr(s, "value", str(s)): n for s, n in rows}
    nxt = (await db.execute(select(func.min(DeliveryAttempt.next_retry_at)).where(
        DeliveryAttempt.status == DeliveryStatus.RETRYING))).scalar_one()
    return {"by_status": by, "next_retry_at": nxt}


# where each connector's credentials are entered when that is NOT Provider keys (they stay in their own encrypted tables)
CONFIGURED_IN = {
    "PESAPAL": ("card_payments", "/dashboard/sales/invoices"), "FLUTTERWAVE": ("card_payments", "/dashboard/sales/invoices"),
    "STRIPE": ("card_payments", "/dashboard/sales/invoices"), "ESIGN": ("esign", "/dashboard/esign"),
    "SSO": ("sso", "/dashboard/security/sso"), "DATA_SYNC": ("data_sync", "/dashboard/crm/data-sync"),
    "WAREHOUSE_EXPORT": ("warehouse_exports", "/dashboard/security/warehouse-exports"), "EMAIL_SYNC": ("mailboxes", "/dashboard/email"),
}


def configured_in(cap) -> Optional[dict]:
    """Pointer shown on the console: which screen holds this connector's credentials (key is translated by the frontend)."""
    if cap.provider in CONFIGURED_IN:
        key, route = CONFIGURED_IN[cap.provider]
        return {"key": key, "route": route}
    if cap.credential_store == "provider_credentials":
        return {"key": "provider_keys", "route": "/dashboard/integrations"}
    return None


def _configured(key: str, creds: dict, mail: dict) -> Optional[bool]:
    if key in ("AFRICAS_TALKING_SMS", "TWILIO_SMS"):   # one SMS credential set; only the selected provider is "connected"
        want = "africastalking" if key == "AFRICAS_TALKING_SMS" else "twilio"
        return bool(creds.get("sms")) and settings.SMS_PROVIDER == want
    if key in CRED_KEY:
        return creds.get(CRED_KEY[key], False)
    from app.core.integration_capabilities import get_integration_capability
    cap = get_integration_capability(key)
    if cap is not None and cap.credential_provider and cap.credential_provider in creds and key not in ("EMAIL_SYNC", "ECOMMERCE_SYNC"):
        return creds[cap.credential_provider]
    if key == "EMAIL_SYNC":
        return mail["connected"] > 0
    if key == "ECOMMERCE_SYNC":
        from app.services import ecommerce_platforms
        return bool(ecommerce_platforms.configured_platforms())
    if key == "ETIMS":
        return bool(settings.ETIMS_CONFIGURED)
    if key == "AI_PROVIDERS":
        return bool(settings.AI_CONFIGURED)
    return None  # built-in / file-based: no credential to set


async def _last_test(db: AsyncSession, key: str) -> Optional[dict]:
    row = (await db.execute(select(IntegrationLog).where(IntegrationLog.reference == TEST_REF + key)
                            .order_by(IntegrationLog.created_at.desc()).limit(1))).scalar_one_or_none()
    if row is None:
        return None
    import json
    try:
        state = json.loads(row.response_payload or "{}").get("state")
    except ValueError:
        state = None
    return {"state": state, "at": row.created_at, "detail": scrub(row.error_message)}


async def _ads_runs(db: AsyncSession, key: str) -> dict:
    """Ad-account sync evidence (each account records its last sync / error)."""
    from app.models.crm import AdAccount
    rows = (await db.execute(select(AdAccount).where(AdAccount.provider == ADS_ADAPTER[key]))).scalars().all()
    bad = next((a for a in rows if a.status != "ACTIVE" or a.last_error), None)
    return {"accounts": len(rows), "last_ok": max((a.last_sync_at for a in rows if a.last_sync_at and a.status == "ACTIVE"), default=None),
            "error": scrub(bad.last_error or bad.status) if bad else None}


async def _ecosystem_runs(db: AsyncSession, key: str) -> Optional[dict]:
    """M60 INT-R014: the ecosystem servers keep their own sync state (no integration_logs rows): the Brand Vault its feed poll,
    FormuLab/PackLab their service accounts' acknowledgements (INT-N015)."""
    if key == "BRAND_VAULT":
        from app.models.m60_brand_vault import VaultSyncState
        st = (await db.execute(select(VaultSyncState).limit(1))).scalar_one_or_none()
        if st is None:
            return {"connected": None, "last_ok": None, "error": None}
        failing = bool(st.last_error) and (st.last_ok_at is None or (st.last_poll_at and st.last_poll_at > st.last_ok_at))
        return {"connected": None, "last_ok": st.last_ok_at, "error": scrub(st.last_error) if failing else None}
    if key in ("FORMULAB", "PACKLAB"):
        from app.models.ecosystem_identity import ServiceAccount
        rows = (await db.execute(select(ServiceAccount).where(ServiceAccount.app == key.lower(), ServiceAccount.is_active.is_(True),
                                                              ServiceAccount.company_id == text("app_default_company_id()")))).scalars().all()
        # INT-N015: reading the feed is not applying it. Health follows each client's acknowledgement (what it applied): the oldest
        # acknowledgement is the last moment every client was known to be current, and a client that has left changes unapplied for
        # longer than the SLA makes the connector fail (by name), even while another client is fine
        head = int((await db.execute(text("SELECT COALESCE(max(sequence), 0) FROM sync_change_events "
                                          "WHERE company_id = app_default_company_id()"))).scalar() or 0)
        sla = int(getattr(settings, "SYNC_ACK_SLA_MINUTES", 30) or 30)
        now = datetime.now(timezone.utc)
        behind = [(a, head - int(a.acked_sequence or 0)) for a in rows
                  if head - int(a.acked_sequence or 0) > 0 and (a.acked_at is None or a.acked_at < now - timedelta(minutes=sla))]
        acked = [a.acked_at for a in rows if a.acked_at]
        error = (f"{behind[0][0].name}: {behind[0][1]} change(s) not applied for more than {sla} minutes"
                 + (f" (+{len(behind) - 1} more client(s))" if len(behind) > 1 else "")) if behind else None
        return {"connected": bool(rows), "last_ok": min(acked) if rows and len(acked) == len(rows) else None, "error": error}
    return None


async def overview(db: AsyncSession) -> dict:
    from app.services.provider_credentials import status as creds_status
    creds = {p["provider"]: p["configured"] for p in await creds_status(db)}
    mail = await _mailboxes(db)
    from app.services.integration_resilience import circuit_view, sla_missed
    circuits = await circuit_view(db)
    now = datetime.now(timezone.utc)
    rows = []
    for cap in list_integration_capabilities():
        key = cap.provider
        status = effective_capability_status(cap)
        if status == Cap.PLANNED:
            continue  # catalog-only entries have no adapter: nothing to monitor
        configured = _configured(key, creds, mail)
        runs = await _runs(db, key)
        last_ok = next((r.created_at for r in runs if _ok(r.status)), None)
        last_fail = next((r for r in runs if not _ok(r.status)), None)
        streak = _streak(runs)
        if key == "EMAIL_SYNC" and streak and not mail["with_errors"] and mail["last_sync_at"] and last_fail \
                and mail["last_sync_at"] > last_fail.created_at:
            streak = 0  # mailboxes synced fine after the failed manual run
        if key == "EMAIL_SYNC" and mail["connected"]:  # the mailbox loop records its result on each account
            last_ok = mail["last_sync_at"] or last_ok
        ads = await _ads_runs(db, key) if key in ADS_ADAPTER else await _ecosystem_runs(db, key)
        if ads and ads["last_ok"] and (last_ok is None or ads["last_ok"] > last_ok):
            last_ok = ads["last_ok"]
        if ads and ads.get("connected") is not None:
            configured = ads["connected"]
        if status == Cap.DISABLED:
            health = "DISABLED"   # off by default (owner decision) until enabled
        elif status == Cap.STUB_ONLY:
            health = "STUB_ONLY"
        elif status == Cap.SIMULATED_ONLY:
            health = "SIMULATED"  # works only against a simulator: never presented as a live connection
        elif configured is False:
            health = "NOT_CONNECTED"
        elif key == "EMAIL_SYNC" and mail["with_errors"]:
            health = "FAILING"
        elif ads and ads["error"]:
            health = "FAILING"
        elif streak:
            health = "FAILING"
        elif last_ok:
            health = "HEALTHY"
        else:
            health = "NO_DATA"
        retry_at = backoff_until(streak, last_fail.created_at if last_fail else None)
        rows.append({
            "provider": key, "label": cap.label, "capability": status.value, "health": health,
            "credentials": None if configured is None else ("SET" if configured else "NOT_SET"),
            "last_success_at": last_ok, "last_failure_at": last_fail.created_at if last_fail else None,
            "last_error": scrub(mail["last_error"] if key == "EMAIL_SYNC" and mail["with_errors"] else
                                ads["error"] if ads and ads["error"] else
                                (last_fail.error_message if last_fail and streak else None)),
            "consecutive_failures": streak,
            "next_retry_at": retry_at if retry_at and retry_at > now else None,
            "needs_target": key in TARGETED,
            "can_sync": key in SYNC_OPS and health not in ("STUB_ONLY", "NOT_CONNECTED", "DISABLED"),
            "can_test": cap.live_capable and health not in ("STUB_ONLY", "DISABLED"),
            "last_test": await _last_test(db, key),
            "connector_code": cap.connector_code or None, "category": cap.category,
            "sla_minutes": cap.sla_minutes, "version": cap.version,
            "sla_missed": bool(last_ok and sla_missed(last_ok, cap.sla_minutes, now)) or health == "FAILING",
            "circuit": circuits.get(key, {}).get("state", "CLOSED"),
            "circuit_retry_at": (circuits.get(key) or {}).get("next_attempt_at") if circuits.get(key, {}).get("state") == "OPEN" else None,
            "screen": cap.frontend_route, "notes": cap.notes, "configured_in": configured_in(cap),
        })
    mappings = {
        "ecommerce_orders": await _counts(db, EcommerceOrderMapping),
        "ecommerce_products": await _counts(db, EcommerceProductMapping),
        "mailboxes": {k: v for k, v in mail.items() if k != "last_error"},
        "webhooks": await _webhooks(db),
    }
    return {"connectors": rows, "mappings": mappings, "generated_at": now}


# ── manual sync operations, one per connector that has a real sync (M60 INT-042 / G-01) ──────────────────────────
# each returns (ok, result dict, error text or None); a failed or partial run is reported as failed

async def _op_email(db, user):
    from app.services.email_mailbox_service import sync_all
    r = await sync_all(db)
    ok = r["failed"] == 0
    return ok, {"accounts": r["accounts"], "imported": r["imported"], "failed": r["failed"]}, \
        None if ok else f"{r['failed']} mailbox(es) failed; see the mailbox error."


async def _op_ecommerce(db, user):  # order import for every configured store (Shopify, WooCommerce, Jumia: several can be active)
    from app.services import ecommerce_platforms
    imported = failed = 0
    errors: list[str] = []
    platforms = ecommerce_platforms.configured_platforms()
    for plat in platforms:
        client = None
        try:
            client = plat.client()
            res = await plat.module.import_orders(db, client, None, user.id, limit=50)
            await db.commit()
            imported, failed = imported + res.imported, failed + res.failed
            errors += [f"{plat.label}: {e}" for e in res.errors[:3]]
        except Exception as e:  # one store failing never hides the others
            await db.rollback()
            failed += 1
            errors.append(f"{plat.label}: {type(e).__name__}: {e}")
        finally:
            if client is not None:
                await client.aclose()
    ok = not errors and not failed  # a partial import is reported as failed, with its errors
    return ok, {"imported": imported, "failed": failed, "stores": len(platforms)}, None if ok else "; ".join(errors[:3])


def _op_ads(key: str):
    async def op(db, user):
        from datetime import date, timedelta
        from app.models.crm import AdAccount
        from app.services import ads_service
        from app.services.ads_adapters import AdsError
        accounts = (await db.execute(select(AdAccount).where(AdAccount.provider == ADS_ADAPTER[key]))).scalars().all()
        if not accounts:
            return False, {"accounts": 0}, "No ad account is registered for this platform yet."
        rows, errors = 0, []
        for acct in accounts:
            try:
                rows += (await ads_service.sync(db, acct, date.today() - timedelta(days=7), date.today()))["rows"]
            except AdsError as e:
                errors.append(f"{acct.name}: {e}")
        return not errors, {"accounts": len(accounts), "rows": rows}, "; ".join(errors[:3]) or None
    return op


async def _op_cbk(db, user):
    from app.services import cbk_rates
    r = await cbk_rates.fetch_and_store(db)
    return True, {k: (str(v) if not isinstance(v, (int, float, str, bool, type(None))) else v) for k, v in r.items()}, None


async def _op_pesapal(db, user):  # re-query card payments that are not final, so a missed IPN still settles
    from app.services import card_payment_service
    return True, {"rechecked": await card_payment_service.poll_open(db)}, None


async def _op_social(db, user):
    from app.services import social_service
    return True, {"published": await social_service.publish_due(db), "reconciled": await social_service.reconcile_due(db)}, None


# ── operations that act on one chosen item (M60 G1b): the caller names the sync / export job; the right to run it is checked here ──

def _may(user, *perms: str) -> bool:
    from app.core.access_control import has_any_permission
    return bool(getattr(user, "is_superuser", False) or has_any_permission(user, perms))


# who may see and run the items of a targeted connector (one list for the console rows, the item list and the run)
TARGET_PERMS = {"DATA_SYNC": ("crm.view_all", "crm.edit_all"), "WAREHOUSE_EXPORT": ("reports.admin",)}
TARGET_REFUSAL = {"DATA_SYNC": "Only CRM administrators see data syncs.", "WAREHOUSE_EXPORT": "Only report administrators run warehouse exports."}


def for_user(view: dict, user) -> dict:
    """The console as this person sees it: a connector that runs a chosen item is offered only to people who may run its items."""
    for row in view["connectors"]:
        perms = TARGET_PERMS.get(row["provider"])
        if perms and not _may(user, *perms):
            row["can_sync"] = False
    return view


async def _op_data_sync(db, user, target=None):
    """Run one chosen data sync now (the same service calls as POST /data-sync/{id}/run, dry_run off). Needs the target's own right."""
    import uuid as _uuid
    from app.models.data_sync import SyncDefinition
    from app.services import data_sync_service as dss, pat_service as pats
    try:
        sid = _uuid.UUID(str(target))
    except ValueError:
        raise SyncRefused(422, "Choose which data sync to run.")
    s = await db.get(SyncDefinition, sid)
    if s is None:
        raise SyncRefused(404, "Sync not found")
    if not s.active:
        raise SyncRefused(409, "This sync is switched off.")
    try:
        dss.check_run_permission(user, s.target, getattr(s, "direction", "IN"), s.mapping)
        if s.direction == "OUT":
            r = await dss.run_out(db, s, dry_run=False, user=user.username, actor=user)
        elif s.source_kind in ("UPLOAD", "MANUAL") or not s.source_url:
            raise SyncRefused(422, "This sync has no source address; upload its file on the Sync screen.")
        else:
            r = await dss.run_in(db, s, await dss.pull(s), dry_run=False, user=user.username, full_snapshot=True, actor=user)
    except dss.SyncError as e:
        raise SyncRefused(e.status, str(e))
    pats.audit(db, user, "DATA_SYNC_RUN", "ds_sync", str(s.id), {"target": s.target, "direction": s.direction, "counts": r.counts,
                                                              "run": str(r.id), "via": "integration console"})
    counts = {k: v for k, v in (r.counts or {}).items() if isinstance(v, (int, float))}
    ok = r.status == "SUCCESS"                          # a partial run is reported as failed, never as synced
    return ok, {"sync": s.name, "status": r.status, **counts}, None if ok else f"The run ended as {r.status}; open the run on the Sync screen."


async def _op_warehouse(db, user, target=None):
    """Run one chosen export job now (the same service call as POST /warehouse-exports/jobs/{id}/run). Needs reports.admin."""
    import uuid as _uuid
    from app.models.warehouse_export import ExportJob, ExportTarget
    from app.services import pat_service as pats, warehouse_export_service as wes
    if not _may(user, *TARGET_PERMS["WAREHOUSE_EXPORT"]):
        raise SyncRefused(403, TARGET_REFUSAL["WAREHOUSE_EXPORT"])
    try:
        jid = _uuid.UUID(str(target))
    except ValueError:
        raise SyncRefused(422, "Choose which export job to run.")
    j = await db.get(ExportJob, jid)
    if j is None:
        raise SyncRefused(404, "Job not found")
    t = await db.get(ExportTarget, j.target_id)
    if t is not None and t.kind in wes.CLOUD_KINDS:
        raise SyncRefused(409, "Snowflake / BigQuery exports are disabled by default; use the own S3-compatible or PostgreSQL target.")
    jid_s = str(j.id)
    r = await wes.run_job(db, j)
    pats.audit(db, user, "DW_JOB_RUN", "dw_job", jid_s, {"status": r.status, "rows": r.rows, "via": "integration console"})
    ok = r.status == "DONE"
    return ok, {"status": r.status, "rows": r.rows, "deleted": r.deleted or 0}, None if ok else (r.error or f"The export ended as {r.status}.")


async def _op_calendar(db, user, target=None):
    """Sync the caller's own connected Microsoft calendar now (the same delta sync a Graph notification triggers)."""
    from app.models.oauth_connection import OAuthConnection
    from app.services import calendar_sync_service as cal, oauth_service as oauth
    conns = (await db.execute(select(OAuthConnection).where(
        OAuthConnection.user_id == user.id, OAuthConnection.purpose == "calendar", OAuthConnection.provider == "microsoft",
        OAuthConnection.status == "CONNECTED"))).scalars().all()
    if not conns:
        raise SyncRefused(409, "Connect your Microsoft calendar first; nothing was synchronised.")
    pushed = pulled = 0
    errors: list[str] = []
    for c in conns:
        try:
            res = await cal.sync_connection(db, c)
            pushed += int(res.get("pushed", 0))
            pulled += int(res.get("pulled", res.get("imported", 0)) or 0)
        except (oauth.OAuthError, cal.CalendarApiError) as e:
            errors.append(str(e)[:150])
    await db.commit()
    return not errors, {"accounts": len(conns), "pushed": pushed, "rows": pulled}, "; ".join(errors) or None


TARGETED = {"DATA_SYNC": _op_data_sync, "WAREHOUSE_EXPORT": _op_warehouse}   # these need ?target=<id> of the sync / job to run


async def sync_targets(db: AsyncSession, key: str, user) -> list[dict]:
    """What the console can offer to run for a connector that acts on a chosen item."""
    from app.models.data_sync import SyncDefinition
    from app.models.warehouse_export import ExportJob, ExportTarget
    from app.services import warehouse_export_service as wes
    key = key.upper()
    if key == "DATA_SYNC":
        if not _may(user, *TARGET_PERMS["DATA_SYNC"]):
            raise SyncRefused(403, TARGET_REFUSAL["DATA_SYNC"])
        return [{"id": str(s.id), "label": f"{s.name} ({s.direction} {s.target})"}
                for s in (await db.execute(select(SyncDefinition).where(SyncDefinition.active.is_(True)).order_by(SyncDefinition.name))).scalars()]
    if key == "WAREHOUSE_EXPORT":
        if not _may(user, *TARGET_PERMS["WAREHOUSE_EXPORT"]):
            raise SyncRefused(403, TARGET_REFUSAL["WAREHOUSE_EXPORT"])
        out = []
        for j, t in (await db.execute(select(ExportJob, ExportTarget).join(ExportTarget, ExportTarget.id == ExportJob.target_id)
                                      .order_by(ExportTarget.name, ExportJob.dataset))).all():
            if t.kind not in wes.CLOUD_KINDS:
                out.append({"id": str(j.id), "label": f"{t.name}: {j.dataset} ({j.file_format})"})
        return out
    return []


SYNC_OPS = {"EMAIL_SYNC": _op_email, "CALENDAR_SYNC": _op_calendar, **TARGETED, "ECOMMERCE_SYNC": _op_ecommerce, "CBK_FOREX": _op_cbk, "PESAPAL": _op_pesapal,
            "SOCIAL_PUBLISHING": _op_social, **{k: _op_ads(k) for k in ADS_ADAPTER}}


async def run_connection_test(db: AsyncSession, key: str) -> dict:
    """Run a connector's real connection test and record it (never an `OK` without a probe)."""
    from app.core.integration_capabilities import get_integration_capability
    from app.services import connector_test_service as cts
    key = key.upper()
    cap = get_integration_capability(key)
    if cap is None or cap.status == Cap.PLANNED:
        raise SyncRefused(404, "Unknown connector.")
    out = await cts.test_connection(db, key)
    if out["state"] != cts.NOT_CONFIGURED:      # nothing was tried for a connector that has no credentials yet
        from app.services.integration_service import log_call
        await log_call(db, provider=LOG_PROVIDER.get(key, IntegrationProvider.GENERIC), integration_type="TEST",
                       endpoint=f"console-test/{key}", response_payload={"state": out["state"]}, reference=TEST_REF + key,
                       status=IntegrationLogStatus.SUCCESS if cts.works(out["state"]) else IntegrationLogStatus.FAILED,
                       error_message=None if cts.works(out["state"]) else scrub(out["detail"]),
                       duration_ms=out.get("latency_ms"))
        await db.commit()
    return {**out, "detail": scrub(out["detail"])}


class SyncRefused(Exception):
    def __init__(self, status: int, detail, retry_at: Optional[datetime] = None):
        super().__init__(str(detail))
        self.status, self.detail, self.retry_at = status, detail, retry_at


@asynccontextmanager
async def console_run_lock(db: AsyncSession, key: str):
    """Advisory lock for one connector run, keyed by company + connector (INT-039): two companies running the same connector never
    block each other; two runs of one company's connector do. Yields True when held.
    M60 INT-R016: the lock is session-level and lives on its OWN connection for the whole run. A transaction-scoped lock on the work
    session was released by the first commit or rollback inside the operation (most operations commit), letting a second run in."""
    from sqlalchemy import text as _sql
    from app.db.session import engine
    company = (await db.execute(_sql("SELECT coalesce(nullif(current_setting('app.company_id', true), ''), "
                                     "app_default_company_id()::text)"))).scalar_one()
    k = f"integration-console:{company}:{key.upper()}"
    async with engine.connect() as conn:
        got = bool((await conn.execute(_sql("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": k})).scalar())
        try:
            yield got
        finally:
            if got:
                await conn.execute(_sql("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": k})
            await conn.rollback()


async def run_sync(db: AsyncSession, key: str, user, target: Optional[str] = None) -> dict:
    """Manual sync of one connector. Refuses stubs (501), unconnected (409) and runs inside backoff (429).
    Each run is recorded; a run that did nothing is never reported as synced."""
    key = key.upper()
    async with console_run_lock(db, key) as got:
        if not got:
            raise SyncRefused(409, "A sync of this connector is already running.")
        return await _run_sync_locked(db, key, user, target)


async def _run_sync_locked(db: AsyncSession, key: str, user, target: Optional[str]) -> dict:
    rows = {r["provider"]: r for r in (await overview(db))["connectors"]}
    row = rows.get(key)
    if row is None:
        raise SyncRefused(404, "Unknown connector.")
    if row["health"] == "STUB_ONLY":
        raise SyncRefused(501, {"provider": key, "status": "STUB_ONLY", "detail": "This connector is not implemented; nothing was synchronised."})
    if key not in SYNC_OPS:
        raise SyncRefused(409, "This connector has no manual sync; it runs on its own events.")
    if row["health"] == "NOT_CONNECTED":
        raise SyncRefused(409, "Connect this provider first (credentials are not set); nothing was synchronised.")
    from app.core.integration_capabilities import can_execute_in_environment, get_integration_capability, production_block_reason
    cap = get_integration_capability(key)
    if cap is not None and cap.live_capable and not can_execute_in_environment(cap):
        raise SyncRefused(409, production_block_reason(cap) or "Connector is not approved for this environment.")
    if row["next_retry_at"]:
        raise SyncRefused(429, "Waiting before the next retry after failures.", row["next_retry_at"])

    from app.services import integration_resilience as res
    allowed, retry_at = await res.before_call(db, key)
    if not allowed:
        raise SyncRefused(503, "This connector is paused after repeated failures (circuit open); it is tried again automatically.", retry_at)
    await db.commit()      # INT-R017: a HALF_OPEN probe claim survives an operation that rolls back, so only one probe runs

    started = datetime.now(timezone.utc)
    prov = LOG_PROVIDER.get(key, IntegrationProvider.GENERIC)
    try:
        if key in TARGETED:     # an action on a chosen item is never repeated automatically
            ok, result, err = await SYNC_OPS[key](db, user, target)
        else:
            ok, result, err = await res.call_with_retry(lambda: SYNC_OPS[key](db, user), res.RetryPolicy(attempts=2))
    except SyncRefused:
        await db.rollback()
        raise
    except Exception as e:  # provider error: record it, never claim success
        await db.rollback()
        ok, result, err = False, {}, f"{type(e).__name__}: {e}"
    from app.services.integration_service import log_call
    await log_call(db, provider=prov, integration_type="SYNC", endpoint=f"console/{key}",
                   response_payload=result or None,
                   status=IntegrationLogStatus.SUCCESS if ok else IntegrationLogStatus.FAILED,
                   error_message=scrub(err), reference=LOG_REF + key,
                   duration_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000))
    from app.services.integration_usage_service import record_usage
    await record_usage(db, key, calls=0, runs=1,     # one business operation (runs); provider requests count where log_call meters them
                       rows=sum(int(v) for k, v in (result or {}).items() if k in ROW_KEYS and isinstance(v, (int, float))),
                       bytes_=len(str(result or "")), errors=0 if ok else 1)
    opened = False
    if ok:
        await res.record_success(db, key)
    else:
        opened = await res.record_failure(db, key, err)
    await db.commit()
    if opened:   # the breaker just opened: tell the integration admins once
        await res.alert_outage(db, key, rows[key]["label"], err)
    return {"provider": key, "status": "SUCCESS" if ok else "FAILED", "result": result, "error": scrub(err)}
