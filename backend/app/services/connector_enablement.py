"""Switch connectors that are DISABLED by default on or off (M60 G1b, owner decision 2026-12-16).

Gmail, Google Calendar, cloud warehouse export (Snowflake / BigQuery) and similar adapters ship disabled. An integrations
administrator (integrations.admin, or the provider-keys owner right) enables one for the company with a written reason of at
least 10 characters; turning it off again needs a reason too. Every change is an audit-log entry. The switch is stored per
company in system_configs (key connector_enabled.<PROVIDER>) and applied to the registry's in-memory view
(integration_capabilities.ENABLED_OVERRIDES) on startup, after a change and in the 60-second refresh loop of every worker.
Enabling never makes a connector production-ready: can_execute_in_environment still applies (production_execution_allowed)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, text

from app.core import integration_capabilities as caps

KEY_PREFIX = "connector_enabled."
MIN_REASON = 10


CODE = "connector_disabled"
MESSAGE = "This connector is switched off. An integrations administrator can turn it on under Integrations > Marketplace."
GOOGLE_PURPOSE = {"mail": "GMAIL_SYNC", "calendar": "CALENDAR_SYNC_GOOGLE"}   # Google OAuth purposes that are off by default


def is_enabled(provider: str) -> bool:
    """True when the connector is not off by default, or an administrator switched it on for the active company."""
    cap = caps.get_integration_capability(provider)
    return cap is None or cap.status != caps.IntegrationCapabilityStatus.DISABLED or caps.is_enabled_override(provider)


def require_enabled(provider: str) -> None:
    """Runtime gate for the adapters that are off by default: refuses with HTTP 409 and the code connector_disabled."""
    if not is_enabled(provider):
        raise HTTPException(409, detail={"code": CODE, "message": MESSAGE})


def may_administer(user) -> bool:
    from app.core.access_control import has_permission
    return bool(getattr(user, "is_superuser", False) or has_permission(user, "integrations.admin")
                or has_permission(user, "integrations.provider_keys"))


async def _rows(db) -> dict[str, dict]:
    from app.models.utilities import SystemConfig
    out = {}
    for cfg in (await db.execute(select(SystemConfig).where(SystemConfig.key.like(f"{KEY_PREFIX}%")))).scalars():
        try:
            out[cfg.key[len(KEY_PREFIX):]] = json.loads(cfg.value or "{}")
        except ValueError:
            continue
    return out


async def refresh(db) -> None:
    """Load this company's switches into the registry's in-memory view."""
    from app.core.tenant_context import current_company_id
    cid = current_company_id.get() or (await db.execute(text("SELECT app_default_company_id()"))).scalar()
    caps.ENABLED_OVERRIDES[cid] = {p for p, v in (await _rows(db)).items() if v.get("enabled")}


async def states(db) -> list[dict]:
    """Every connector that is off by default, with its current switch, the last reason, who and when."""
    stored = await _rows(db)
    out = []
    for cap in caps.CAPABILITIES:
        if cap.status != caps.IntegrationCapabilityStatus.DISABLED:
            continue
        s = stored.get(cap.provider, {})
        out.append({"provider": cap.provider, "connector_code": cap.connector_code, "label": cap.label, "notes": cap.notes,
                    "enabled": bool(s.get("enabled")), "reason": s.get("reason"), "by": s.get("by"), "at": s.get("at"),
                    "effective_status": caps.effective_capability_status(cap).value,
                    "can_execute_in_production": caps.can_execute_in_environment(cap, environment="production"),
                    "production_blocked_reason": caps.production_block_reason(cap)})
    return out


async def set_enabled(db, connector_code: str, enabled: bool, reason: str, user) -> dict:
    from app.models.audit_log import AuditLog
    from app.models.utilities import ConfigCategory, SystemConfig
    cap = caps.get_capability_by_connector_code(connector_code)
    if cap is None:
        raise HTTPException(404, f"Connector '{connector_code}' not found in registry")
    if cap.status != caps.IntegrationCapabilityStatus.DISABLED:
        raise HTTPException(409, "This connector is not off by default; there is nothing to enable.")
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise HTTPException(422, "Give a written reason of at least 10 characters.")
    key = KEY_PREFIX + cap.provider
    cfg = (await db.execute(select(SystemConfig).where(SystemConfig.key == key))).scalar_one_or_none()
    before = bool(json.loads(cfg.value).get("enabled")) if cfg is not None and cfg.value else False
    value = {"enabled": enabled, "reason": reason[:500], "by": getattr(user, "username", None),
             "at": datetime.now(timezone.utc).isoformat()}
    if cfg is None:
        cfg = SystemConfig(key=key, category=ConfigCategory.SYSTEM, is_editable=False, description=f"{cap.label}: switched on or off by an administrator")
        db.add(cfg)
    cfg.value = json.dumps(value)
    cfg.updated_by_id = getattr(user, "id", None)
    db.add(AuditLog(actor_id=getattr(user, "id", None), actor_email=getattr(user, "email", None), actor_name=getattr(user, "full_name", None),
                    event_type="CONNECTOR_ENABLED" if enabled else "CONNECTOR_DISABLED", module="integrations",
                    target_type="connector", target_id=cap.provider,
                    details={"connector_code": cap.connector_code, "enabled_before": before, "enabled_after": enabled, "reason": reason[:500]}))
    await db.flush()
    await refresh(db)
    return next(s for s in await states(db) if s["provider"] == cap.provider)
