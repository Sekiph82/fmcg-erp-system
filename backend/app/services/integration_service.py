"""
Base integration service: unified logging and config helpers.
All provider-specific services import and use log_call() for traceability.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select, func, and_, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secret_masking import mask_json_text, mask_pii, mask_pii_text, mask_secrets, mask_text
from app.models.integrations import (
    IntegrationConfig, IntegrationLog, IntegrationProvider,
    IntegrationLogStatus, IntegrationStatus,
    ConnectorRegistry, ConnectorStatus, PluginInstallation,
    PluginInstallStatus, PluginLifecycleEvent, PluginLifecycleAction, IntegrationConfigVersion,
)


async def log_call(
    db: AsyncSession,
    *,
    provider: IntegrationProvider,
    integration_type: str,
    endpoint: Optional[str] = None,
    request_payload: Optional[Dict[str, Any]] = None,
    response_payload: Optional[Dict[str, Any]] = None,
    status: IntegrationLogStatus = IntegrationLogStatus.SUCCESS,
    error_message: Optional[str] = None,
    duration_ms: Optional[int] = None,
    reference: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    retry_count: int = 0,
) -> IntegrationLog:
    """Write one integration audit log row. Call at every external API boundary."""

    log = IntegrationLog(
        provider=provider,
        integration_type=integration_type,
        endpoint=mask_text(endpoint),
        # M60 INT-R023: personal data (phones, e-mails, names, M-Pesa callback items) is masked as well as credentials
        request_payload=json.dumps(mask_pii(mask_secrets(request_payload))) if request_payload is not None else None,
        response_payload=json.dumps(mask_pii(mask_secrets(response_payload))) if response_payload else None,
        status=status,
        error_message=mask_pii_text(mask_text(error_message)),
        duration_ms=duration_ms,
        reference=reference,
        idempotency_key=idempotency_key,
        retry_count=retry_count,
    )
    db.add(log)
    await db.flush()
    if not (reference or "").startswith(("console:", "console-test:")):    # console runs meter themselves with their row counts
        from app.services.integration_usage_service import record_usage
        await record_usage(db, _USAGE_KEY.get(provider.value, provider.value),
                           bytes_=len(log.request_payload or "") + len(log.response_payload or ""),
                           errors=1 if status == IntegrationLogStatus.FAILED else 0)
    return log


_USAGE_KEY = {"MPESA": "MPESA_DARAJA"}    # log provider -> capability registry name, so usage lines up with the console (INT-R018)


async def purge_old_logs(db: AsyncSession, days: Optional[int] = None) -> int:
    """Delete integration_logs older than `days` (default settings.INTEGRATION_LOG_RETENTION_DAYS, 180). Returns rows deleted."""
    from datetime import timedelta
    from sqlalchemy import delete
    from app.core.config import settings
    keep = int(days if days is not None else settings.INTEGRATION_LOG_RETENTION_DAYS)
    if keep < 1:
        raise ValueError("retention days must be at least 1")
    res = await db.execute(delete(IntegrationLog).where(
        IntegrationLog.created_at < datetime.now(timezone.utc) - timedelta(days=keep)))
    return res.rowcount or 0


async def get_config(
    db: AsyncSession,
    provider: IntegrationProvider,
) -> Optional[IntegrationConfig]:
    result = await db.execute(
        select(IntegrationConfig)
        .where(
            and_(
                IntegrationConfig.provider == provider,
                IntegrationConfig.is_active == True,
            )
        )
        .order_by(IntegrationConfig.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def list_configs(db: AsyncSession) -> List[IntegrationConfig]:
    result = await db.execute(
        select(IntegrationConfig).order_by(IntegrationConfig.provider, IntegrationConfig.name)
    )
    return list(result.scalars().all())


async def create_config(db: AsyncSession, data: dict) -> IntegrationConfig:
    cfg = IntegrationConfig(**data)
    db.add(cfg)
    await db.flush()
    await db.refresh(cfg)
    return cfg


async def update_config(db: AsyncSession, cfg: IntegrationConfig, data: dict) -> IntegrationConfig:
    for k, v in data.items():
        setattr(cfg, k, v)
    await db.flush()
    await db.refresh(cfg)
    return cfg


async def list_logs(
    db: AsyncSession,
    provider: Optional[IntegrationProvider] = None,
    status: Optional[IntegrationLogStatus] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[IntegrationLog]:
    q = select(IntegrationLog).order_by(IntegrationLog.created_at.desc())
    if provider:
        q = q.where(IntegrationLog.provider == provider)
    if status:
        q = q.where(IntegrationLog.status == status)
    result = await db.execute(q.limit(limit).offset(offset))
    return list(result.scalars().all())


async def get_provider_stats(
    db: AsyncSession,
    provider: IntegrationProvider,
    hours: int = 24,
) -> Dict[str, int]:
    from datetime import timedelta
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    q = (
        select(IntegrationLog.status, func.count(IntegrationLog.id))
        .where(
            and_(
                IntegrationLog.provider == provider,
                IntegrationLog.created_at >= since,
            )
        )
        .group_by(IntegrationLog.status)
    )
    result = await db.execute(q)
    stats = {r[0]: r[1] for r in result}
    return {
        "success": stats.get(IntegrationLogStatus.SUCCESS, 0),
        "failed": stats.get(IntegrationLogStatus.FAILED, 0),
        "pending": stats.get(IntegrationLogStatus.PENDING, 0),
    }


def _loads_list(value: Optional[str]) -> list[str]:
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


NEEDS_REENTRY = "NEEDS_REENTRY"


def split_connector_config(connector_code: str, config: Optional[Dict[str, Any]]) -> tuple[dict, dict]:
    """Split marketplace config into (non-secret settings, credential values for the central encrypted store).

    A key that names a field of the connector's provider-credentials form (field name or settings attribute) goes to the
    store; any other secret-looking key is refused (HTTP 400): secrets are never kept in config_json (INT-002 / INT-043)."""
    from fastapi import HTTPException
    from app.core.integration_capabilities import get_capability_by_connector_code
    from app.core.secret_masking import is_secret_key
    from app.services.provider_credentials import PROVIDERS

    plain: dict = {}
    creds: dict = {}
    cap = get_capability_by_connector_code(connector_code)
    fields = {}
    if cap is not None and cap.credential_provider in PROVIDERS:
        for field, attr, _label, _secret in PROVIDERS[cap.credential_provider]["fields"]:
            fields[field.lower()] = field
            fields[attr.lower()] = field
    for key, value in (config or {}).items():
        if str(key).lower() in fields:
            if value not in (None, "", MASK_PLACEHOLDER):
                creds[fields[str(key).lower()]] = value
        elif key == "credentials":
            continue                      # reference block written by the server
        elif is_secret_key(key) or (isinstance(value, (dict, list)) and mask_secrets(value) != value):
            raise HTTPException(400, f"'{key}' is a secret: enter credentials under Integrations > Provider keys, not in the connector config.")
        else:
            plain[key] = value
    return plain, creds


MASK_PLACEHOLDER = "***"


async def store_connector_config(db: AsyncSession, connector_code: str, config: Optional[Dict[str, Any]],
                                 actor_id: Optional[uuid.UUID], previous: Optional[str] = None) -> Optional[str]:
    """JSON for config_json: non-secret settings plus a credential REFERENCE; credential values go to the encrypted store."""
    if config is None:
        return None
    from app.core.integration_capabilities import get_capability_by_connector_code
    from app.services import provider_credentials as pc

    plain, creds = split_connector_config(connector_code, config)
    cap = get_capability_by_connector_code(connector_code)
    if creds:
        await pc.save(db, cap.credential_provider, creds, actor_id, commit=False)
    if cap is not None and cap.credential_provider:
        plain["credentials"] = {"store": "provider_credentials", "provider": cap.credential_provider}
    return json.dumps(mask_secrets(plain))


async def credential_states(db: AsyncSession) -> Dict[str, str]:
    """connector_code -> SET | NOT_SET | NOT_REQUIRED for every marketplace connector (one read of the central store)."""
    from app.core.integration_capabilities import marketplace_capabilities
    from app.services import provider_credentials as pc
    configured = {p["provider"]: p["configured"] for p in await pc.status(db)}
    return {c.connector_code: ("NOT_REQUIRED" if not c.credential_provider else
                               "SET" if configured.get(c.credential_provider) else "NOT_SET")
            for c in marketplace_capabilities()}


async def credentials_state(db: AsyncSession, connector_code: str, config_json: Optional[str] = None) -> str:
    """SET | NOT_SET | NEEDS_REENTRY | NOT_REQUIRED for a connector, from the central store (never the values)."""
    from app.core.integration_capabilities import get_capability_by_connector_code
    from app.services import provider_credentials as pc

    cap = get_capability_by_connector_code(connector_code)
    if cap is None or not cap.credential_provider:
        return "NOT_REQUIRED"
    row = next((p for p in await pc.status(db) if p["provider"] == cap.credential_provider), None)
    if row and row["configured"]:
        return "SET"
    try:
        marker = (json.loads(config_json or "{}").get("credentials") or {}).get("needs_reentry")
    except ValueError:
        marker = None
    return NEEDS_REENTRY if marker else "NOT_SET"


def parse_version(v: str) -> tuple[int, ...]:
    out = []
    for part in str(v or "0").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits or 0))
    return tuple(out)


def check_compatibility(connector_code: str, erp_version: Optional[str] = None) -> None:
    """The connector's minimum ERP version must not be above this server's version (INT-045)."""
    from fastapi import HTTPException
    from app.core.config import settings
    from app.core.integration_capabilities import get_capability_by_connector_code
    cap = get_capability_by_connector_code(connector_code)
    have = erp_version or settings.VERSION
    if cap is not None and parse_version(cap.min_erp_version) > parse_version(have):
        raise HTTPException(400, f"This connector needs ERP version {cap.min_erp_version} or newer; this server runs {have}.")


async def record_config_version(db: AsyncSession, installation: PluginInstallation, reason: str,
                                actor_id: Optional[uuid.UUID]) -> IntegrationConfigVersion:
    last = (await db.execute(select(func.max(IntegrationConfigVersion.version_no)).where(
        IntegrationConfigVersion.connector_code == installation.connector_code,
        IntegrationConfigVersion.tenant_key == installation.tenant_key))).scalar() or 0
    row = IntegrationConfigVersion(connector_code=installation.connector_code, tenant_key=installation.tenant_key,
                                   version_no=last + 1, config_json=installation.config_json, environment=installation.environment,
                                   installed_version=installation.installed_version, reason=reason[:200], created_by_id=actor_id)
    db.add(row)
    await db.flush()
    return row


async def list_config_versions(db: AsyncSession, connector_code: str, tenant_key: str = "default") -> List[IntegrationConfigVersion]:
    return list((await db.execute(select(IntegrationConfigVersion).where(
        IntegrationConfigVersion.connector_code == connector_code, IntegrationConfigVersion.tenant_key == tenant_key)
        .order_by(IntegrationConfigVersion.version_no.desc()))).scalars().all())


async def rollback_plugin_config(db: AsyncSession, *, connector_code: str, version_no: int, tenant_key: str = "default",
                                 actor_id: Optional[uuid.UUID] = None) -> PluginInstallation:
    """Restore config, environment and connector version of an earlier version (kept as a NEW version, history is never rewritten).
    Secrets are not versioned: they stay in the encrypted store."""
    from fastapi import HTTPException
    installation = await get_installation(db, connector_code, tenant_key=tenant_key)
    if not installation or installation.status == PluginInstallStatus.UNINSTALLED:
        raise HTTPException(404, "Plugin installation not found")
    target = (await db.execute(select(IntegrationConfigVersion).where(
        IntegrationConfigVersion.connector_code == connector_code, IntegrationConfigVersion.tenant_key == tenant_key,
        IntegrationConfigVersion.version_no == version_no))).scalar_one_or_none()
    if target is None:
        raise HTTPException(404, "Config version not found")
    installation.config_json, installation.environment = target.config_json, target.environment
    installation.installed_version = target.installed_version
    installation.last_updated_at = datetime.now(timezone.utc)
    await db.flush()
    new = await record_config_version(db, installation, f"rollback to version {version_no}", actor_id)
    await record_plugin_event(db, installation=installation, connector_code=connector_code, tenant_key=tenant_key,
                              action=PluginLifecycleAction.CONFIGURE, previous_status=installation.status.value,
                              new_status=installation.status.value, actor_id=actor_id,
                              message=f"Config rolled back to version {version_no}", metadata={"restored": version_no, "new_version": new.version_no})
    await db.refresh(installation)
    return installation


async def dependency_map(db: AsyncSession, tenant_key: str = "default") -> dict:
    """Connector graph from the registry: what each needs, what needs it, and the installed state."""
    from app.core.integration_capabilities import get_integration_capability, marketplace_capabilities, marketplace_status
    installed = {i.connector_code: i for i in await list_installations(db, tenant_key=tenant_key)
                 if i.status in (PluginInstallStatus.INSTALLED, PluginInstallStatus.UPDATE_AVAILABLE, PluginInstallStatus.DISABLED)}
    nodes: dict[str, dict] = {}
    for cap in marketplace_capabilities():
        needs = [c.connector_code for d in cap.depends_on if (c := get_integration_capability(d)) and c.connector_code]
        nodes[cap.connector_code] = {"connector_code": cap.connector_code, "label": cap.label, "status": marketplace_status(cap),
                                     "depends_on": needs, "required_by": [], "min_erp_version": cap.min_erp_version,
                                     "installed": cap.connector_code in installed,
                                     "installed_status": installed[cap.connector_code].status.value if cap.connector_code in installed else None}
    for code, n in nodes.items():
        for need in n["depends_on"]:
            if need in nodes:
                nodes[need]["required_by"].append(code)
    edges = [{"from": c, "to": d} for c, n in nodes.items() for d in n["depends_on"]]
    return {"nodes": list(nodes.values()), "edges": edges}


async def get_connector(db: AsyncSession, connector_code: str) -> ConnectorRegistry:
    result = await db.execute(
        select(ConnectorRegistry).where(ConnectorRegistry.connector_code == connector_code)
    )
    connector = result.scalar_one_or_none()
    if not connector:
        from fastapi import HTTPException
        raise HTTPException(404, f"Connector '{connector_code}' not found in registry")
    return connector


async def get_installation(
    db: AsyncSession,
    connector_code: str,
    tenant_key: str = "default",
) -> Optional[PluginInstallation]:
    result = await db.execute(
        select(PluginInstallation).where(
            PluginInstallation.connector_code == connector_code,
            PluginInstallation.tenant_key == tenant_key,
        )
    )
    return result.scalar_one_or_none()


async def list_installations(
    db: AsyncSession,
    tenant_key: Optional[str] = None,
    status: Optional[PluginInstallStatus] = None,
) -> List[PluginInstallation]:
    q = select(PluginInstallation).order_by(PluginInstallation.connector_code, PluginInstallation.tenant_key)
    if tenant_key:
        q = q.where(PluginInstallation.tenant_key == tenant_key)
    if status:
        q = q.where(PluginInstallation.status == status)
    result = await db.execute(q)
    return list(result.scalars().all())


async def record_plugin_event(
    db: AsyncSession,
    *,
    installation: Optional[PluginInstallation],
    connector_code: str,
    tenant_key: str,
    action: PluginLifecycleAction,
    previous_status: Optional[str],
    new_status: Optional[str],
    actor_id: Optional[uuid.UUID],
    message: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> PluginLifecycleEvent:
    event = PluginLifecycleEvent(
        installation_id=installation.id if installation else None,
        connector_code=connector_code,
        tenant_key=tenant_key,
        action=action,
        previous_status=previous_status,
        new_status=new_status,
        actor_id=actor_id,
        message=message,
        metadata_json=json.dumps(mask_secrets(metadata)) if metadata else None,
    )
    db.add(event)
    await db.flush()
    return event


def enforce_production_allowed(connector_code: str, environment: Optional[str] = None) -> None:
    """production_execution_allowed is enforced for live-capable connectors (M60 YENİ-2): a connector whose registry entry is
    not approved for production cannot be installed or run in a production environment."""
    from fastapi import HTTPException
    from app.core.integration_capabilities import (
        can_execute_in_environment, get_capability_by_connector_code, production_block_reason)
    cap = get_capability_by_connector_code(connector_code) or None
    if cap is None or not cap.live_capable:
        return
    env = (environment or "").lower()
    if env == "production" and not can_execute_in_environment(cap, environment="production"):
        raise HTTPException(400, production_block_reason(cap) or "Connector is not approved for production execution.")


async def install_plugin(
    db: AsyncSession,
    *,
    connector_code: str,
    tenant_key: str = "default",
    environment: str = "sandbox",
    config: Optional[Dict[str, Any]] = None,
    notes: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> PluginInstallation:
    from fastapi import HTTPException

    connector = await get_connector(db, connector_code)
    if connector.status in (ConnectorStatus.COMING_SOON, ConnectorStatus.DEPRECATED):
        raise HTTPException(400, "Connector is not installable in its current lifecycle status")

    enforce_production_allowed(connector_code, environment)
    check_compatibility(connector_code)

    missing = []
    for dep_code in _loads_list(connector.dependency_codes):
        dep = await get_installation(db, dep_code, tenant_key=tenant_key)
        if not dep or dep.status not in (PluginInstallStatus.INSTALLED, PluginInstallStatus.UPDATE_AVAILABLE):
            missing.append(dep_code)
    if missing:
        raise HTTPException(400, f"Missing required dependency installation(s): {', '.join(missing)}")

    now = datetime.now(timezone.utc)
    installation = await get_installation(db, connector_code, tenant_key=tenant_key)
    previous = installation.status.value if installation else None
    if installation:
        installation.status = PluginInstallStatus.INSTALLED
        installation.installed_version = connector.current_version
        installation.environment = environment
        installation.config_json = await store_connector_config(db, connector_code, config, actor_id)
        installation.installed_by_id = actor_id
        installation.installed_at = installation.installed_at or now
        installation.disabled_at = None
        installation.last_updated_at = now
        installation.notes = notes
    else:
        installation = PluginInstallation(
            connector_id=connector.connector_id,
            connector_code=connector.connector_code,
            tenant_key=tenant_key,
            installed_version=connector.current_version,
            status=PluginInstallStatus.INSTALLED,
            environment=environment,
            config_json=await store_connector_config(db, connector_code, config, actor_id),
            installed_by_id=actor_id,
            installed_at=now,
            last_updated_at=now,
            notes=notes,
        )
        db.add(installation)
    connector.is_configured = True
    await db.flush()
    await record_config_version(db, installation, "install", actor_id)
    await record_plugin_event(
        db,
        installation=installation,
        connector_code=connector_code,
        tenant_key=tenant_key,
        action=PluginLifecycleAction.INSTALL,
        previous_status=previous,
        new_status=PluginInstallStatus.INSTALLED.value,
        actor_id=actor_id,
        message="Marketplace connector installed",
        metadata={"version": connector.current_version},
    )
    await db.refresh(installation)
    return installation


async def transition_plugin(
    db: AsyncSession,
    *,
    connector_code: str,
    action: PluginLifecycleAction,
    tenant_key: str = "default",
    actor_id: Optional[uuid.UUID] = None,
) -> PluginInstallation:
    from fastapi import HTTPException

    installation = await get_installation(db, connector_code, tenant_key=tenant_key)
    if not installation or installation.status == PluginInstallStatus.UNINSTALLED:
        raise HTTPException(404, "Plugin installation not found")

    previous = installation.status.value
    now = datetime.now(timezone.utc)
    if action in (PluginLifecycleAction.DISABLE, PluginLifecycleAction.UNINSTALL):
        needed_by = [n["connector_code"] for n in (await dependency_map(db, tenant_key))["nodes"]
                     if connector_code in n["depends_on"] and n["installed_status"] in ("installed", "update_available")]
        if needed_by:
            raise HTTPException(400, f"Other installed connectors need this one: {', '.join(needed_by)}.")
    if action == PluginLifecycleAction.DISABLE:
        installation.status = PluginInstallStatus.DISABLED
        installation.disabled_at = now
    elif action == PluginLifecycleAction.ENABLE:
        installation.status = PluginInstallStatus.INSTALLED
        installation.disabled_at = None
    elif action == PluginLifecycleAction.UNINSTALL:
        installation.status = PluginInstallStatus.UNINSTALLED
        installation.disabled_at = now
    elif action == PluginLifecycleAction.UPDATE:
        check_compatibility(connector_code)
        connector = await get_connector(db, connector_code)
        installation.installed_version = connector.current_version
        installation.status = PluginInstallStatus.INSTALLED
    else:
        raise HTTPException(400, "Unsupported lifecycle action")

    installation.last_updated_at = now
    await db.flush()
    if action == PluginLifecycleAction.UPDATE:
        await record_config_version(db, installation, f"upgrade to {installation.installed_version}", actor_id)
    await record_plugin_event(
        db,
        installation=installation,
        connector_code=connector_code,
        tenant_key=tenant_key,
        action=action,
        previous_status=previous,
        new_status=installation.status.value,
        actor_id=actor_id,
        message=f"Marketplace connector {action.value}",
    )
    await db.refresh(installation)
    return installation


async def update_plugin_config(
    db: AsyncSession,
    *,
    connector_code: str,
    tenant_key: str = "default",
    environment: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    notes: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> PluginInstallation:
    from fastapi import HTTPException

    installation = await get_installation(db, connector_code, tenant_key=tenant_key)
    if not installation or installation.status == PluginInstallStatus.UNINSTALLED:
        raise HTTPException(404, "Plugin installation not found")
    previous = installation.status.value
    if environment is not None:
        installation.environment = environment
    if config is not None:
        installation.config_json = await store_connector_config(db, connector_code, config, actor_id, installation.config_json)
    if notes is not None:
        installation.notes = notes
    installation.last_updated_at = datetime.now(timezone.utc)
    await db.flush()
    await record_config_version(db, installation, "configuration changed", actor_id)
    await record_plugin_event(
        db,
        installation=installation,
        connector_code=connector_code,
        tenant_key=tenant_key,
        action=PluginLifecycleAction.CONFIGURE,
        previous_status=previous,
        new_status=installation.status.value,
        actor_id=actor_id,
        message="Marketplace connector configuration updated",
    )
    await db.refresh(installation)
    return installation


async def list_plugin_events(
    db: AsyncSession,
    connector_code: Optional[str] = None,
    tenant_key: Optional[str] = None,
    limit: int = 100,
) -> List[PluginLifecycleEvent]:
    q = select(PluginLifecycleEvent).order_by(desc(PluginLifecycleEvent.created_at)).limit(limit)
    if connector_code:
        q = q.where(PluginLifecycleEvent.connector_code == connector_code)
    if tenant_key:
        q = q.where(PluginLifecycleEvent.tenant_key == tenant_key)
    result = await db.execute(q)
    return list(result.scalars().all())
