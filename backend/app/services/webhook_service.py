"""Webhook / Event Engine service."""
from __future__ import annotations
import hashlib
import hmac
import json
import logging
import random
import secrets
import time
from base64 import urlsafe_b64encode
from copy import deepcopy
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.provider_http import provider_client
from app.models.webhook import (
    AuthType, DeliveryAttempt, DeliveryStatus, EventDefinition, EventDefinitionVersion,
    EventLog, HttpMethod, InboundEndpoint, Subscription,
)
from app.schemas.webhook import (
    DomainEventEnvelope, DomainEventReference, EventDefinitionCreate, EventDefinitionUpdate, InboundEndpointCreate,
    PublishEventRequest, ReplayRequest, SubscriptionCreate, SubscriptionUpdate,
)
from app.models.audit_log import AuditLog
from app.core.config import settings
from app.core.observability import record_webhook_delivery

logger = logging.getLogger(__name__)

MAX_RESPONSE_BODY = 2000       # truncate stored response body
BACKOFF_BASE_SECONDS = 60      # first retry ceiling
BACKOFF_MAX_SECONDS = 3600     # one-hour ceiling
BACKOFF_JITTER_FLOOR = 0.5     # equal-jitter range: 50%-100% of the ceiling
MAX_PAYLOAD_BYTES = 1_048_576  # 1 MB
MAX_REPLAY_EVENTS = 200
MAX_REPLAY_SUBSCRIPTIONS = 100
MAX_REPLAY_DELIVERIES = 1000
WEBHOOK_SECRET_GRACE_PERIOD = timedelta(hours=24)
WEBHOOK_SIGNATURE_TOLERANCE_SECONDS = 300
WEBHOOK_SECRET_ENVELOPE_PREFIX = "enc:v2:"
LEGACY_WEBHOOK_SECRET_ENVELOPE_PREFIX = "enc:v1:"
WEBHOOK_RESERVED_HEADERS = {
    "authorization",
    "x-webhook-delivery-id",
    "x-webhook-event",
    "x-webhook-event-id",
    "x-webhook-key-version",
    "x-webhook-previous-key-version",
    "x-webhook-signature",
    "x-webhook-signature-previous",
    "x-webhook-timestamp",
    "x-webhook-test",
    "x-correlation-id",
    "x-causation-id",
}
EVENT_JSON_SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"


class EventSchemaGovernanceError(ValueError):
    """An event schema is invalid or its change lacks governance metadata."""


class EventPayloadValidationError(ValueError):
    """Business data does not conform to its registered event schema."""


class EventIdempotencyConflictError(ValueError):
    """An idempotency key was reused for a different event request."""


class EventIdentifierValidationError(ValueError):
    """An event tracing or idempotency identifier is invalid."""


class EventReplayLimitError(ValueError):
    """A replay request exceeds an explicit event, subscription, or fan-out limit."""


class WebhookSecretRotationError(ValueError):
    """A webhook secret cannot be safely rotated for the target configuration."""


def _webhook_secret_cipher(master_key: Optional[str] = None) -> Fernet:
    # Domain separation keeps webhook at-rest encryption independent of JWT HMAC use.
    # The dedicated key remains stable when the application's auth key changes.
    source_key = master_key or settings.WEBHOOK_SECRET_ENCRYPTION_KEY or settings.SECRET_KEY
    key = hashlib.sha256(
        b"fmcg-erp:webhook-secret:v1\0" + source_key.encode("utf-8")
    ).digest()
    return Fernet(urlsafe_b64encode(key))


def _store_webhook_secret(value: Optional[str]) -> Optional[str]:
    if not value or value.startswith(WEBHOOK_SECRET_ENVELOPE_PREFIX):
        return value
    token = _webhook_secret_cipher().encrypt(value.encode("utf-8")).decode("ascii")
    return WEBHOOK_SECRET_ENVELOPE_PREFIX + token


def _read_webhook_secret(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if value.startswith(LEGACY_WEBHOOK_SECRET_ENVELOPE_PREFIX):
        # Read envelopes written by the first T004 draft, which used SECRET_KEY.
        token = value[len(LEGACY_WEBHOOK_SECRET_ENVELOPE_PREFIX):].encode("ascii")
        try:
            return _webhook_secret_cipher(settings.SECRET_KEY).decrypt(token).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise WebhookSecretRotationError("Legacy webhook secret cannot be decrypted with the current application key.") from exc
    if not value.startswith(WEBHOOK_SECRET_ENVELOPE_PREFIX):
        # Existing plaintext rows remain readable and are upgraded on replacement/rotation.
        return value
    token = value[len(WEBHOOK_SECRET_ENVELOPE_PREFIX):].encode("ascii")
    candidate_keys = [settings.WEBHOOK_SECRET_ENCRYPTION_KEY or settings.SECRET_KEY]
    # Development instances without a dedicated key may later be promoted into
    # an environment that has one; retain read compatibility for that envelope.
    if settings.WEBHOOK_SECRET_ENCRYPTION_KEY and settings.SECRET_KEY != settings.WEBHOOK_SECRET_ENCRYPTION_KEY:
        candidate_keys.append(settings.SECRET_KEY)
    for candidate in candidate_keys:
        try:
            return _webhook_secret_cipher(candidate).decrypt(token).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError):
            continue
    raise WebhookSecretRotationError("Stored webhook secret cannot be decrypted with the configured webhook encryption keys.")


def _apply_custom_headers(headers: Dict[str, str], configured: Optional[Dict[str, str]]) -> None:
    if not configured:
        return
    for name, value in configured.items():
        if name.strip().lower() not in WEBHOOK_RESERVED_HEADERS:
            headers[name] = value


def _redact_auth_values(
    text: str,
    headers: Dict[str, str],
    configured_custom_headers: Optional[Dict[str, str]] = None,
) -> str:
    result = text
    values = [
        headers.get(name)
        for name in ("Authorization", "X-Webhook-Signature", "X-Webhook-Signature-Previous")
    ]
    # Custom header names are arbitrary (for example X-API-Key), so treat each
    # configured value as sensitive before storing or returning a peer response.
    values.extend((configured_custom_headers or {}).values())
    for value in sorted((item for item in values if item), key=len, reverse=True):
        result = result.replace(value, "[REDACTED]")
    return result


def _build_event_envelope(
    *,
    event_id: UUID,
    event_code: str,
    module: str,
    occurred_at: datetime,
    payload: Dict[str, Any],
    schema_version: int = 1,
    reference_type: Optional[str] = None,
    reference_id: Optional[str] = None,
    actor_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    causation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the canonical event contract without modifying caller-owned data."""
    return DomainEventEnvelope(
        id=event_id,
        type=event_code,
        module=module,
        schema_version=schema_version,
        occurred_at=occurred_at,
        actor_id=actor_id,
        correlation_id=correlation_id,
        causation_id=causation_id,
        reference=DomainEventReference(type=reference_type, id=reference_id),
        data=payload,
    ).model_dump(mode="json")


def _canonical_event_payload(event_log: EventLog) -> Dict[str, Any]:
    """Return canonical output for current rows and normalize legacy rows on read."""
    payload = event_log.payload if isinstance(event_log.payload, dict) else {}
    if (
        {"id", "type", "module", "occurred_at", "reference", "data"}.issubset(payload)
        and "_event" not in payload
        and payload.get("id") == str(event_log.id)
        and payload.get("type") == event_log.event_code
        and payload.get("module") == event_log.module
        and isinstance(payload.get("reference"), dict)
        and isinstance(payload.get("data"), dict)
    ):
        versioned_payload = dict(payload)
        versioned_payload.setdefault("schema_version", 1)
        versioned_payload.setdefault("correlation_id", None)
        versioned_payload.setdefault("causation_id", None)
        return versioned_payload

    legacy_metadata = payload.get("_event") if isinstance(payload.get("_event"), dict) else {}
    occurred_at = event_log.created_at or legacy_metadata.get("published_at") or datetime.now(timezone.utc)
    if isinstance(occurred_at, str):
        try:
            occurred_at = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
        except ValueError:
            occurred_at = datetime.now(timezone.utc)
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    data = {key: value for key, value in payload.items() if key != "_event"}
    return _build_event_envelope(
        event_id=event_log.id,
        event_code=event_log.event_code,
        module=event_log.module,
        schema_version=1,
        occurred_at=occurred_at,
        payload=data,
        reference_type=event_log.reference_type or legacy_metadata.get("reference_type"),
        reference_id=event_log.reference_id or legacy_metadata.get("reference_id"),
        actor_id=event_log.actor_id or legacy_metadata.get("actor_id"),
    )


def _normalize_event_schema(schema: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Validate and canonicalize the supported JSON Schema draft without remote refs."""
    if schema is None:
        return None
    if not isinstance(schema, dict):
        raise EventSchemaGovernanceError("Event payload schema must be a JSON object.")
    normalized = deepcopy(schema)
    declared_draft = normalized.get("$schema")
    if declared_draft not in (None, EVENT_JSON_SCHEMA_DRAFT):
        raise EventSchemaGovernanceError("Event schemas must use JSON Schema Draft 2020-12.")
    normalized["$schema"] = EVENT_JSON_SCHEMA_DRAFT
    if normalized.get("type") != "object":
        raise EventSchemaGovernanceError("Event payload schemas must declare type 'object'.")

    def reject_remote_refs(value: Any) -> None:
        if isinstance(value, dict):
            for key in ("$ref", "$dynamicRef", "$recursiveRef"):
                reference = value.get(key)
                if isinstance(reference, str) and not reference.startswith("#"):
                    raise EventSchemaGovernanceError(
                        "Event schemas may use local references only; remote references are disabled."
                    )
            for child in value.values():
                reject_remote_refs(child)
        elif isinstance(value, list):
            for child in value:
                reject_remote_refs(child)

    reject_remote_refs(normalized)
    try:
        Draft202012Validator.check_schema(normalized)
    except SchemaError as exc:
        path = ".".join(str(part) for part in exc.absolute_path) or "$"
        raise EventSchemaGovernanceError(f"Invalid JSON Schema near '{path}'.") from exc
    return normalized


def _validate_event_data(schema: Optional[Dict[str, Any]], data: Dict[str, Any]) -> None:
    normalized = _normalize_event_schema(schema)
    if normalized is None:
        return
    errors = sorted(
        Draft202012Validator(normalized).iter_errors(data),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        path = ".".join(str(part) for part in errors[0].absolute_path) or "$"
        keyword = errors[0].validator or "schema"
        raise EventPayloadValidationError(
            f"Event payload does not match its declared schema at '{path}' ({keyword})."
        )


def _normalize_event_identifier(value: Optional[str], *, name: str, max_length: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EventIdentifierValidationError(f"{name} must be a string.")
    normalized = value.strip()
    if not normalized:
        raise EventIdentifierValidationError(f"{name} must not be blank.")
    if len(normalized) > max_length:
        raise EventIdentifierValidationError(f"{name} exceeds the {max_length}-character limit.")
    return normalized


def _event_idempotency_fingerprint(
    *, event_code: str, payload: Dict[str, Any], reference_type: Optional[str],
    reference_id: Optional[str], actor_id: Optional[str], partition_key: Optional[str],
    correlation_id: Optional[str], causation_id: Optional[str], module: Optional[str],
) -> str:
    request = {
        "event_code": event_code,
        "payload": payload,
        "reference_type": reference_type,
        "reference_id": reference_id,
        "actor_id": actor_id,
        "partition_key": partition_key,
        "correlation_id": correlation_id,
        "causation_id": causation_id,
        "module": module,
    }
    canonical = json.dumps(request, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _same_idempotent_request(event_log: EventLog, fingerprint: str) -> bool:
    return event_log.idempotency_fingerprint == fingerprint


# ── Seeded event definitions ──────────────────────────────────────────────────

STANDARD_EVENTS = [
    ("record.created", "Record Created", "system"),
    ("record.updated", "Record Updated", "system"),
    ("record.deleted", "Record Deleted", "system"),
    ("status.changed", "Status Changed", "system"),
    ("approval.completed", "Approval Completed", "system"),
    ("payment.posted", "Payment Posted", "finance"),
    ("inventory.moved", "Inventory Moved", "inventory"),
    ("shipment.dispatched", "Shipment Dispatched", "logistics"),
    ("user.logged_in", "User Logged In", "auth"),
    ("sales_order.confirmed", "Sales Order Confirmed", "sales"),
    ("purchase_order.acknowledged", "Purchase Order Acknowledged", "procurement"),
    ("invoice.approved", "Invoice Approved", "finance"),
    ("production_order.completed", "Production Order Completed", "production"),
    ("quality.inspection_failed", "Quality Inspection Failed", "quality"),
    ("two_fa.failed", "2FA Failed", "security"),
]


async def seed_event_definitions(db: AsyncSession) -> None:
    created: List[EventDefinition] = []
    for code, name, module in STANDARD_EVENTS:
        existing = await db.execute(
            select(EventDefinition).where(EventDefinition.event_code == code)
        )
        if existing.scalar_one_or_none():
            continue
        definition = EventDefinition(event_code=code, event_name=name, module=module)
        db.add(definition)
        created.append(definition)
    await db.flush()
    for definition in created:
        db.add(EventDefinitionVersion(
            event_def_id=definition.id,
            schema_version=definition.schema_version,
            payload_schema=definition.payload_schema,
            change_summary="Initial seeded event definition; payload schema not declared",
        ))
    await db.commit()


# ── Event Definitions CRUD ────────────────────────────────────────────────────

async def list_event_definitions(
    db: AsyncSession,
    module: Optional[str] = None,
    active_only: bool = True,
    skip: int = 0,
    limit: int = 100,
) -> List[EventDefinition]:
    q = select(EventDefinition).order_by(EventDefinition.module, EventDefinition.event_code)
    if active_only:
        q = q.where(EventDefinition.active_flag == True)  # noqa: E712
    if module:
        q = q.where(EventDefinition.module == module)
    result = await db.execute(q.offset(skip).limit(limit))
    return list(result.scalars().all())


async def create_event_definition(
    db: AsyncSession,
    data: EventDefinitionCreate,
    *,
    actor_id: Optional[str] = None,
) -> EventDefinition:
    values = data.model_dump()
    values["payload_schema"] = _normalize_event_schema(values.get("payload_schema"))
    obj = EventDefinition(**values, schema_version=1)
    db.add(obj)
    await db.flush()
    db.add(EventDefinitionVersion(
        event_def_id=obj.id,
        schema_version=obj.schema_version,
        payload_schema=obj.payload_schema,
        change_summary="Initial event definition and schema snapshot",
        created_by=actor_id,
    ))
    await db.commit()
    await db.refresh(obj)
    return obj


async def update_event_definition(
    db: AsyncSession,
    definition_id: UUID,
    data: EventDefinitionUpdate,
    *,
    actor_id: Optional[str] = None,
) -> Optional[EventDefinition]:
    result = await db.execute(
        select(EventDefinition)
        .where(EventDefinition.id == definition_id)
        .with_for_update()
    )
    definition = result.scalar_one_or_none()
    if definition is None:
        return None

    changes = data.model_dump(exclude_unset=True)
    change_summary = changes.pop("schema_change_summary", None)
    schema_was_supplied = "payload_schema" in changes
    if schema_was_supplied:
        normalized_schema = _normalize_event_schema(changes["payload_schema"])
        if normalized_schema != definition.payload_schema:
            if not change_summary or not change_summary.strip():
                raise EventSchemaGovernanceError(
                    "A non-empty schema_change_summary is required when changing an event schema."
                )
            definition.schema_version += 1
            definition.payload_schema = normalized_schema
            db.add(EventDefinitionVersion(
                event_def_id=definition.id,
                schema_version=definition.schema_version,
                payload_schema=normalized_schema,
                change_summary=change_summary.strip(),
                created_by=actor_id,
            ))
        changes.pop("payload_schema")

    for field in ("event_name", "module", "description", "active_flag"):
        if field in changes and changes[field] is not None:
            setattr(definition, field, changes[field])
    await db.commit()
    await db.refresh(definition)
    return definition


async def list_event_definition_versions(
    db: AsyncSession,
    definition_id: UUID,
) -> Optional[List[EventDefinitionVersion]]:
    definition = await db.get(EventDefinition, definition_id)
    if definition is None:
        return None
    result = await db.execute(
        select(EventDefinitionVersion)
        .where(EventDefinitionVersion.event_def_id == definition_id)
        .order_by(EventDefinitionVersion.schema_version)
    )
    return list(result.scalars().all())


# ── Event publishing ──────────────────────────────────────────────────────────

async def stage_event(
    db: AsyncSession,
    event_code: str,
    payload: Dict[str, Any],
    *,
    reference_type: Optional[str] = None,
    reference_id: Optional[str] = None,
    actor_id: Optional[str] = None,
    partition_key: Optional[str] = None,
    module: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    correlation_id: Optional[str] = None,
    causation_id: Optional[str] = None,
) -> EventLog:
    """Stage event and pending deliveries in the caller's transaction without committing."""
    idempotency_key = _normalize_event_identifier(idempotency_key, name="idempotency_key", max_length=255)
    correlation_id = _normalize_event_identifier(correlation_id, name="correlation_id", max_length=200)
    causation_id = _normalize_event_identifier(causation_id, name="causation_id", max_length=200)
    fingerprint = None
    if idempotency_key is not None:
        fingerprint = _event_idempotency_fingerprint(
            event_code=event_code,
            payload=payload,
            reference_type=reference_type,
            reference_id=reference_id,
            actor_id=actor_id,
            partition_key=partition_key,
            correlation_id=correlation_id,
            causation_id=causation_id,
            module=module,
        )
        existing_result = await db.execute(
            select(EventLog).where(
                EventLog.event_code == event_code,
                EventLog.idempotency_key == idempotency_key,
            )
        )
        existing = existing_result.scalar_one_or_none()
        if existing is not None:
            if not _same_idempotent_request(existing, fingerprint):
                raise EventIdempotencyConflictError(
                    "This idempotency key was already used for a different event request."
                )
            existing._idempotency_replayed = True
            return existing

    # Resolve event def
    def_result = await db.execute(
        select(EventDefinition).where(EventDefinition.event_code == event_code)
    )
    event_def = def_result.scalar_one_or_none()
    resolved_module = module or (event_def.module if event_def else "unknown")
    if event_def:
        _validate_event_data(event_def.payload_schema, payload)
    resolved_schema_version = event_def.schema_version if event_def else 1

    event_id = uuid4()
    occurred_at = datetime.now(timezone.utc)
    envelope = _build_event_envelope(
        event_id=event_id,
        event_code=event_code,
        module=resolved_module,
        occurred_at=occurred_at,
        payload=payload,
        schema_version=resolved_schema_version,
        reference_type=reference_type,
        reference_id=reference_id,
        actor_id=actor_id,
        correlation_id=correlation_id,
        causation_id=causation_id,
    )

    event_log = EventLog(
        id=event_id,
        event_def_id=event_def.id if event_def else None,
        event_code=event_code,
        module=resolved_module,
        reference_type=reference_type,
        reference_id=reference_id,
        payload=envelope,
        actor_id=actor_id,
        partition_key=partition_key or reference_id,
        created_at=occurred_at,
        idempotency_key=idempotency_key,
        idempotency_fingerprint=fingerprint,
    )
    if idempotency_key is not None:
        insert_result = await db.execute(
            postgresql_insert(EventLog)
            .values(
                id=event_log.id,
                event_def_id=event_log.event_def_id,
                event_code=event_log.event_code,
                module=event_log.module,
                reference_type=event_log.reference_type,
                reference_id=event_log.reference_id,
                payload=event_log.payload,
                actor_id=event_log.actor_id,
                partition_key=event_log.partition_key,
                created_at=event_log.created_at,
                idempotency_key=event_log.idempotency_key,
                idempotency_fingerprint=event_log.idempotency_fingerprint,
            )
            .on_conflict_do_nothing(index_elements=[EventLog.event_code, EventLog.idempotency_key])
            .returning(EventLog)
        )
        inserted_event = insert_result.scalar_one_or_none()
        if inserted_event is None:
            duplicate_result = await db.execute(
                select(EventLog).where(
                    EventLog.event_code == event_code,
                    EventLog.idempotency_key == idempotency_key,
                )
            )
            duplicate = duplicate_result.scalar_one_or_none()
            if duplicate is None:
                raise RuntimeError("The idempotency conflict row was not visible after insert arbitration.")
            if not _same_idempotent_request(duplicate, fingerprint):
                raise EventIdempotencyConflictError(
                    "This idempotency key was already used for a different event request."
                )
            duplicate._idempotency_replayed = True
            return duplicate
        event_log = inserted_event
    else:
        db.add(event_log)
        await db.flush()

    # Queue delivery attempts for matching active subscriptions
    subs_result = await db.execute(
        select(Subscription).where(Subscription.active_flag == True)  # noqa: E712
    )
    subscriptions = list(subs_result.scalars().all())

    for sub in subscriptions:
        # Filter by event_codes if subscription specifies them
        if sub.event_codes and event_code not in sub.event_codes:
            continue
        # Evaluate filter_expression
        if not _evaluate_filter(sub.filter_expression, envelope):
            continue
        attempt = DeliveryAttempt(
            event_log_id=event_log.id,
            subscription_id=sub.id,
            attempt_no=1,
            status=DeliveryStatus.PENDING,
        )
        db.add(attempt)

    await db.flush()
    return event_log


async def publish_event(
    db: AsyncSession,
    event_code: str,
    payload: Dict[str, Any],
    *,
    reference_type: Optional[str] = None,
    reference_id: Optional[str] = None,
    actor_id: Optional[str] = None,
    partition_key: Optional[str] = None,
    module: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    correlation_id: Optional[str] = None,
    causation_id: Optional[str] = None,
) -> EventLog:
    """Publish a standalone event, committing its event and outbox rows together."""
    event_log = await stage_event(
        db,
        event_code,
        payload,
        reference_type=reference_type,
        reference_id=reference_id,
        actor_id=actor_id,
        partition_key=partition_key,
        module=module,
        idempotency_key=idempotency_key,
        correlation_id=correlation_id,
        causation_id=causation_id,
    )
    if getattr(event_log, "_idempotency_replayed", False):
        return event_log
    await db.commit()
    await db.refresh(event_log)
    return event_log


# ── Filter evaluation ─────────────────────────────────────────────────────────

def _get_nested(data: Dict, path: str) -> Any:
    """Resolve dot-notation path in dict. payload.status → data['payload']['status']"""
    parts = path.split(".")
    cur = data
    for p in parts:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


def _event_data_path(payload: Dict[str, Any], path: str) -> str:
    """Keep legacy payload.* filters/templates working against envelope.data."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return path
    if path.startswith("payload."):
        return "data." + path[len("payload."):]
    if path and path.split(".", 1)[0] not in payload:
        return "data." + path
    return path


def _evaluate_filter(filter_expr: Optional[List], payload: Dict) -> bool:
    """All rules must pass (AND logic). No rules = pass."""
    if not filter_expr:
        return True
    for rule in filter_expr:
        field = rule.get("field", "")
        op = rule.get("op", "eq")
        expected = rule.get("value")
        actual = _get_nested(payload, _event_data_path(payload, field))
        try:
            if op == "eq" and actual != expected:
                return False
            elif op == "ne" and actual == expected:
                return False
            elif op == "gt" and not (actual is not None and actual > expected):
                return False
            elif op == "lt" and not (actual is not None and actual < expected):
                return False
            elif op == "contains" and (actual is None or str(expected) not in str(actual)):
                return False
            elif op == "in" and actual not in (expected if isinstance(expected, list) else [expected]):
                return False
        except Exception:
            return False
    return True


# ── Payload transformation ────────────────────────────────────────────────────

def _transform_payload(payload: Dict, template: Optional[Dict]) -> Dict:
    """Remap fields. template = {output_field: input_path}"""
    if not template:
        return payload
    result = {}
    for out_key, in_path in template.items():
        result[out_key] = _get_nested(payload, _event_data_path(payload, in_path))
    return result


# ── HMAC signing ──────────────────────────────────────────────────────────────

def _sign_payload(secret: str, body: bytes, timestamp: str) -> str:
    message = f"{timestamp}.".encode() + body
    sig = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return f"sha256={sig}"


def _active_previous_secret(target: Any, now: Optional[datetime] = None) -> Optional[str]:
    previous = getattr(target, "previous_secret_key", None)
    expires_at = getattr(target, "previous_secret_expires_at", None)
    if not previous or not expires_at:
        return None
    current_time = now or datetime.now(timezone.utc)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return _read_webhook_secret(previous) if expires_at > current_time else None


# ── HTTP delivery ─────────────────────────────────────────────────────────────

async def _deliver_attempt(
    db: AsyncSession, attempt: DeliveryAttempt, event_log: EventLog, sub: Subscription
) -> None:
    """Execute one HTTP delivery attempt and record result."""
    start = time.monotonic()
    attempt.attempted_at = datetime.now(timezone.utc)
    event_envelope: Dict[str, Any] = {}
    error_type: Optional[str] = None

    try:
        event_envelope = _canonical_event_payload(event_log)
        payload = _transform_payload(event_envelope, sub.transform_template)
        body_bytes = json.dumps(payload).encode()

        if len(body_bytes) > MAX_PAYLOAD_BYTES:
            attempt.status = DeliveryStatus.FAILED
            attempt.error_message = "Payload exceeds 1MB limit"
            attempt.duration_ms = int((time.monotonic() - start) * 1000)
        else:
            timestamp = str(int(time.time()))
            headers: Dict[str, str] = {
                "Content-Type": "application/json",
                "X-Webhook-Event": event_log.event_code,
                "X-Webhook-Event-Id": str(event_log.id),
                "X-Webhook-Delivery-Id": str(attempt.id),
                "X-Webhook-Timestamp": timestamp,
            }
            if event_envelope.get("correlation_id"):
                headers["X-Correlation-ID"] = str(event_envelope["correlation_id"])
            if event_envelope.get("causation_id"):
                headers["X-Causation-ID"] = str(event_envelope["causation_id"])

            # Custom settings cannot override delivery identity or authentication headers.
            _apply_custom_headers(headers, sub.headers)

            if sub.auth_type == AuthType.BEARER and sub.secret_key:
                headers["Authorization"] = f"Bearer {_read_webhook_secret(sub.secret_key)}"
            elif sub.auth_type == AuthType.BASIC and sub.auth_user and sub.secret_key:
                creds = b64encode(f"{sub.auth_user}:{_read_webhook_secret(sub.secret_key)}".encode()).decode()
                headers["Authorization"] = f"Basic {creds}"
            elif sub.auth_type == AuthType.HMAC and sub.secret_key:
                current_secret = _read_webhook_secret(sub.secret_key)
                headers["X-Webhook-Signature"] = _sign_payload(current_secret, body_bytes, timestamp)
                headers["X-Webhook-Key-Version"] = str(max(1, sub.secret_version or 1))
                previous_secret = _active_previous_secret(sub)
                if previous_secret:
                    headers["X-Webhook-Signature-Previous"] = _sign_payload(
                        previous_secret, body_bytes, timestamp
                    )
                    headers["X-Webhook-Previous-Key-Version"] = str(max(1, sub.secret_version or 1) - 1)

            attempt.request_payload = payload
            async with provider_client(timeout=sub.timeout_seconds) as client:
                method = sub.http_method.value
                resp = await client.request(method, sub.endpoint_url, content=body_bytes, headers=headers)
            attempt.response_status = resp.status_code
            attempt.response_body = _redact_auth_values(resp.text, headers, sub.headers)[:MAX_RESPONSE_BODY].replace("\x00", "")   # NUL would make the flush fail (M52.S01.T003)
            attempt.duration_ms = int((time.monotonic() - start) * 1000)

            if 200 <= resp.status_code < 300:
                attempt.status = DeliveryStatus.SENT
            else:
                _schedule_retry(attempt, sub)
    except Exception as exc:
        attempt.duration_ms = int((time.monotonic() - start) * 1000)
        error_type = type(exc).__name__
        # Error messages may contain an endpoint URL or peer-provided values; keep
        # diagnostics safe and put only the exception class in logs and persistence.
        attempt.error_message = f"Delivery preparation/request failed ({error_type})"
        _schedule_retry(attempt, sub)

    _record_delivery_observability(
        attempt,
        event_log,
        sub,
        event_envelope,
        duration_ms=attempt.duration_ms,
        error_type=error_type,
    )
    await db.flush()


def _record_delivery_observability(
    attempt: DeliveryAttempt,
    event_log: EventLog,
    sub: Subscription,
    event_envelope: Dict[str, Any],
    *,
    duration_ms: Optional[int],
    error_type: Optional[str] = None,
) -> None:
    outcome = attempt.status.value
    record_webhook_delivery(outcome, duration_ms)
    log = logger.info if outcome == DeliveryStatus.SENT.value else logger.warning
    log(
        "Webhook delivery attempt completed",
        extra={
            "event_id": str(event_log.id),
            "delivery_id": str(attempt.id),
            "subscription_id": str(sub.id),
            "attempt_no": attempt.attempt_no,
            "correlation_id": event_envelope.get("correlation_id"),
            "causation_id": event_envelope.get("causation_id"),
            "outcome": outcome,
            "response_status": attempt.response_status,
            "duration_ms": duration_ms,
            "error_type": error_type,
        },
    )


def _schedule_retry(attempt: DeliveryAttempt, sub: Subscription) -> None:
    """Schedule bounded equal-jitter backoff after a failed delivery attempt.

    ``max_retries`` counts additional attempts after the initial delivery.
    Thus a value of five permits the initial request plus five retries.
    """
    retries_used = max(0, attempt.attempt_no - 1)
    max_retries = max(0, sub.max_retries)
    if retries_used >= max_retries:
        attempt.status = DeliveryStatus.DEAD_LETTER
        attempt.next_retry_at = None
    else:
        attempt.status = DeliveryStatus.RETRYING
        retry_number = retries_used + 1
        delay_ceiling = BACKOFF_BASE_SECONDS
        for _ in range(retry_number - 1):
            delay_ceiling = min(delay_ceiling * 2, BACKOFF_MAX_SECONDS)
            if delay_ceiling == BACKOFF_MAX_SECONDS:
                break
        delay = random.uniform(
            delay_ceiling * BACKOFF_JITTER_FLOOR,
            delay_ceiling,
        )
        attempt.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)


# ── Deliver pending events ────────────────────────────────────────────────────

async def _note_dead_letter(db: AsyncSession, attempt: DeliveryAttempt) -> None:
    """M52.S01.T004: an exhausted delivery lands in the central dead-letter store (idempotent per attempt), where staff can
    inspect it, replay it safely or discard it. Never lets diagnostics break delivery."""
    if attempt.status != DeliveryStatus.DEAD_LETTER:
        return
    try:
        from app.services import reliability_service as rel
        await rel.record(db, "webhook_delivery", f"webhook:{attempt.id}", provider="webhook-subscriber", reference_type="delivery_attempt",
                         reference_id=str(attempt.id), error=attempt.error_message or f"HTTP {attempt.response_status}",
                         error_code=str(attempt.response_status) if attempt.response_status else "delivery_failed",
                         payload={"event_log_id": str(attempt.event_log_id), "subscription_id": str(attempt.subscription_id),
                                  "attempt_no": attempt.attempt_no})
        await db.commit()
    except Exception:
        await db.rollback()
        logger.warning("could not record the webhook dead letter", exc_info=True)


async def process_pending_deliveries(db: AsyncSession, limit: int = 50) -> int:
    """Process PENDING delivery attempts. M52.S01.T003: one attempt per transaction (claim with SKIP LOCKED, deliver,
    commit), so locks are short, a crash re-sends at most the attempt in flight and a bad row cannot roll back the rest."""
    done = 0
    per_sub: dict = {}
    cap = max(1, int(getattr(settings, "WEBHOOK_PER_SUBSCRIBER_TICK_CAP", 10)))
    for _ in range(limit):
        capped = [s for s, n in per_sub.items() if n >= cap]      # M52.S01.T003 fairness: one slow subscriber cannot eat the tick
        attempt = (await db.execute(
            select(DeliveryAttempt).where(DeliveryAttempt.status == DeliveryStatus.PENDING, DeliveryAttempt.subscription_id.notin_(capped))
            .order_by(DeliveryAttempt.created_at).limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
        if attempt is None:
            break
        per_sub[attempt.subscription_id] = per_sub.get(attempt.subscription_id, 0) + 1
        attempt_id = attempt.id
        try:
            event_log = (await db.execute(select(EventLog).where(EventLog.id == attempt.event_log_id))).scalar_one_or_none()
            sub = (await db.execute(select(Subscription).where(Subscription.id == attempt.subscription_id))).scalar_one_or_none()
            if not event_log or not sub:
                attempt.status = DeliveryStatus.FAILED
                attempt.error_message = "Event log or subscription not found"
            else:
                await _deliver_attempt(db, attempt, event_log, sub)
            await db.commit()
            await _note_dead_letter(db, attempt)
        except Exception:
            await db.rollback()
            logger.exception("webhook delivery %s could not be recorded", attempt_id)
            break
        done += 1
    return done


async def process_retry_deliveries(db: AsyncSession, limit: int = 50) -> int:
    """Process RETRYING deliveries whose next_retry_at has passed (one attempt per transaction, see above)."""
    done = 0
    per_sub: dict = {}
    cap = max(1, int(getattr(settings, "WEBHOOK_PER_SUBSCRIBER_TICK_CAP", 10)))
    for _ in range(limit):
        now = datetime.now(timezone.utc)
        capped = [s for s, n in per_sub.items() if n >= cap]
        attempt = (await db.execute(
            select(DeliveryAttempt).where(and_(DeliveryAttempt.status == DeliveryStatus.RETRYING, DeliveryAttempt.next_retry_at <= now,
                                               DeliveryAttempt.subscription_id.notin_(capped)))
            .order_by(DeliveryAttempt.next_retry_at).limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
        if attempt is None:
            break
        per_sub[attempt.subscription_id] = per_sub.get(attempt.subscription_id, 0) + 1
        attempt_id = attempt.id
        try:
            event_log = (await db.execute(select(EventLog).where(EventLog.id == attempt.event_log_id))).scalar_one_or_none()
            sub = (await db.execute(select(Subscription).where(Subscription.id == attempt.subscription_id))).scalar_one_or_none()
            if not event_log or not sub:
                attempt.status = DeliveryStatus.FAILED
            else:
                new_attempt = DeliveryAttempt(
                    event_log_id=attempt.event_log_id, subscription_id=attempt.subscription_id,
                    attempt_no=attempt.attempt_no + 1, replay_of_id=attempt.id, status=DeliveryStatus.PENDING)
                db.add(new_attempt)
                attempt.status = DeliveryStatus.FAILED       # superseded by the new attempt
                attempt.error_message = (attempt.error_message or "") + " [retry spawned]"
                await db.flush()
                await _deliver_attempt(db, new_attempt, event_log, sub)
            await db.commit()
            await _note_dead_letter(db, new_attempt if event_log and sub else attempt)
        except Exception:
            await db.rollback()
            logger.exception("webhook retry %s could not be recorded", attempt_id)
            break
        done += 1
    return done


# ── Replay ────────────────────────────────────────────────────────────────────

async def replay_events(db: AsyncSession, data: ReplayRequest) -> int:
    """Re-queue delivery attempts for events matching criteria."""
    q = select(EventLog).order_by(EventLog.created_at, EventLog.id)

    if data.event_ids:
        q = q.where(EventLog.id.in_(data.event_ids))
    if data.event_code:
        q = q.where(EventLog.event_code == data.event_code)
    if data.from_dt:
        q = q.where(EventLog.created_at >= data.from_dt)
    if data.to_dt:
        q = q.where(EventLog.created_at <= data.to_dt)

    result = await db.execute(
        q.limit(MAX_REPLAY_EVENTS + 1).with_for_update(of=EventLog)
    )
    events = list(result.scalars().all())
    if len(events) > MAX_REPLAY_EVENTS:
        raise EventReplayLimitError(
            f"Replay matches more than {MAX_REPLAY_EVENTS} events; narrow the event selector."
        )

    # Subscriptions to replay to
    if data.subscription_ids:
        subs_r = await db.execute(
            select(Subscription).where(
                and_(Subscription.id.in_(data.subscription_ids), Subscription.active_flag == True)  # noqa: E712
            )
            .order_by(Subscription.id)
            .limit(MAX_REPLAY_SUBSCRIPTIONS + 1)
        )
    else:
        subs_r = await db.execute(
            select(Subscription).where(Subscription.active_flag == True)  # noqa: E712
            .order_by(Subscription.id)
            .limit(MAX_REPLAY_SUBSCRIPTIONS + 1)
        )
    subs = list(subs_r.scalars().all())
    if len(subs) > MAX_REPLAY_SUBSCRIPTIONS:
        raise EventReplayLimitError(
            f"Replay matches more than {MAX_REPLAY_SUBSCRIPTIONS} active subscriptions; select a smaller subscription set."
        )

    replay_child = aliased(DeliveryAttempt)
    latest_leaf = (
        select(
            DeliveryAttempt.id.label("attempt_id"),
            func.row_number()
            .over(
                partition_by=(DeliveryAttempt.event_log_id, DeliveryAttempt.subscription_id),
                order_by=(
                    DeliveryAttempt.attempt_no.desc(),
                    DeliveryAttempt.created_at.desc(),
                    DeliveryAttempt.id.desc(),
                ),
            )
            .label("row_number"),
        )
        .where(
            DeliveryAttempt.event_log_id.in_([event.id for event in events]),
            DeliveryAttempt.subscription_id.in_([sub.id for sub in subs]),
            ~select(replay_child.id)
            .where(replay_child.replay_of_id == DeliveryAttempt.id)
            .exists(),
        )
        .subquery()
    )
    latest_r = await db.execute(
        select(DeliveryAttempt)
        .join(latest_leaf, latest_leaf.c.attempt_id == DeliveryAttempt.id)
        .where(latest_leaf.c.row_number == 1)
        .with_for_update(of=DeliveryAttempt)
    )
    latest_by_pair = {
        (attempt.event_log_id, attempt.subscription_id): attempt
        for attempt in latest_r.scalars().all()
    }

    attempts: List[DeliveryAttempt] = []
    for event in events:
        for sub in subs:
            if sub.event_codes and event.event_code not in sub.event_codes:
                continue
            previous = latest_by_pair.get((event.id, sub.id))
            if previous and previous.status in {DeliveryStatus.PENDING, DeliveryStatus.RETRYING}:
                continue
            if len(attempts) == MAX_REPLAY_DELIVERIES:
                raise EventReplayLimitError(
                    f"Replay would create more than {MAX_REPLAY_DELIVERIES} delivery attempts; narrow the event or subscription selector."
                )
            attempts.append(
                DeliveryAttempt(
                    event_log_id=event.id,
                    subscription_id=sub.id,
                    attempt_no=previous.attempt_no + 1 if previous else 1,
                    replay_of_id=previous.id if previous else None,
                    status=DeliveryStatus.PENDING,
                    error_message="[replayed]",
                )
            )

    for attempt in attempts:
        db.add(attempt)
    await db.commit()
    return len(attempts)


# ── Subscription CRUD ─────────────────────────────────────────────────────────

async def _rotate_hmac_secret(
    db: AsyncSession,
    model: Any,
    target_id: UUID,
    target_type: str,
    actor: Any,
) -> Optional[Dict[str, Any]]:
    result = await db.execute(select(model).where(model.id == target_id).with_for_update())
    target = result.scalar_one_or_none()
    if not target:
        return None
    if target.auth_type != AuthType.HMAC or not target.secret_key:
        raise WebhookSecretRotationError("Secret rotation is available only for configured HMAC webhooks.")

    now = datetime.now(timezone.utc)
    if _active_previous_secret(target, now):
        raise WebhookSecretRotationError(
            "A prior HMAC key is still within its 24-hour grace period; wait for it to expire before rotating again."
        )
    next_version = max(1, target.secret_version or 1) + 1
    replacement = secrets.token_urlsafe(32)
    expires_at = now + WEBHOOK_SECRET_GRACE_PERIOD
    target.previous_secret_key = _store_webhook_secret(_read_webhook_secret(target.secret_key))
    target.previous_secret_expires_at = expires_at
    target.secret_key = _store_webhook_secret(replacement)
    target.secret_version = next_version
    db.add(
        AuditLog(
            actor_id=getattr(actor, "id", None),
            actor_email=getattr(actor, "email", None),
            actor_name=getattr(actor, "full_name", None) or getattr(actor, "name", None),
            event_type="WEBHOOK_SECRET_ROTATED",
            module="webhooks",
            target_type=target_type,
            target_id=str(target.id),
            target_name=getattr(target, "name", None),
            before_value={"secret_version": next_version - 1},
            after_value={"secret_version": next_version},
            details={"previous_secret_expires_at": expires_at.isoformat()},
        )
    )
    await db.commit()
    await db.refresh(target)
    return {
        "secret_key": replacement,
        "secret_version": next_version,
        "previous_secret_expires_at": expires_at,
    }


async def rotate_subscription_secret(
    db: AsyncSession, subscription_id: UUID, actor: Any
) -> Optional[Dict[str, Any]]:
    return await _rotate_hmac_secret(db, Subscription, subscription_id, "webhook_subscription", actor)


async def rotate_inbound_endpoint_secret(
    db: AsyncSession, endpoint_id: UUID, actor: Any
) -> Optional[Dict[str, Any]]:
    return await _rotate_hmac_secret(db, InboundEndpoint, endpoint_id, "webhook_inbound_endpoint", actor)

async def list_subscriptions(
    db: AsyncSession,
    active_only: bool = False,
    skip: int = 0,
    limit: int = 100,
) -> List[Subscription]:
    q = select(Subscription).order_by(desc(Subscription.created_at))
    if active_only:
        q = q.where(Subscription.active_flag == True)  # noqa: E712
    result = await db.execute(q.offset(skip).limit(limit))
    return list(result.scalars().all())


async def get_subscription(db: AsyncSession, sub_id: UUID) -> Optional[Subscription]:
    result = await db.execute(select(Subscription).where(Subscription.id == sub_id))
    return result.scalar_one_or_none()


async def create_subscription(db: AsyncSession, data: SubscriptionCreate, actor: Any) -> Subscription:
    values = data.model_dump()
    values["secret_key"] = _store_webhook_secret(values.get("secret_key"))
    sub = Subscription(**values)
    db.add(sub)
    await db.flush()
    db.add(
        AuditLog(
            actor_id=getattr(actor, "id", None),
            actor_email=getattr(actor, "email", None),
            actor_name=getattr(actor, "full_name", None) or getattr(actor, "name", None),
            event_type="WEBHOOK_SUBSCRIPTION_CREATED",
            module="webhooks",
            target_type="webhook_subscription",
            target_id=str(sub.id),
            target_name=sub.name,
            after_value={"auth_type": sub.auth_type.value, "secret_configured": bool(sub.secret_key)},
        )
    )
    await db.commit()
    await db.refresh(sub)
    return sub


async def update_subscription(
    db: AsyncSession, sub_id: UUID, data: SubscriptionUpdate, actor: Any
) -> Optional[Subscription]:
    result = await db.execute(select(Subscription).where(Subscription.id == sub_id).with_for_update())
    sub = result.scalar_one_or_none()
    if not sub:
        return None

    updates = data.model_dump(exclude_unset=True)
    secret_was_provided = "secret_key" in updates
    replacement_secret = updates.pop("secret_key", None)
    next_auth_type = updates.get("auth_type", sub.auth_type)
    old_version = max(1, sub.secret_version or 1)
    changed_fields = list(updates)
    next_auth_user = updates.get("auth_user", sub.auth_user)
    if next_auth_type != AuthType.NONE and next_auth_type != sub.auth_type and not replacement_secret:
        if not _read_webhook_secret(sub.secret_key):
            raise WebhookSecretRotationError("The selected authentication type requires a configured secret.")
    if next_auth_type == AuthType.BASIC and not next_auth_user:
        raise WebhookSecretRotationError("Basic authentication requires a username.")
    if next_auth_type == AuthType.HMAC:
        effective_secret = replacement_secret if secret_was_provided else _read_webhook_secret(sub.secret_key)
        if not effective_secret or len(effective_secret) < 32:
            raise WebhookSecretRotationError("HMAC webhook secrets must contain at least 32 characters.")
    if secret_was_provided and next_auth_type == AuthType.HMAC:
        if not replacement_secret:
            raise WebhookSecretRotationError("HMAC authentication requires a non-empty secret.")
        if len(replacement_secret) < 32:
            raise WebhookSecretRotationError("HMAC webhook secrets must contain at least 32 characters.")
        current_secret = _read_webhook_secret(sub.secret_key)
        if sub.auth_type == AuthType.HMAC and current_secret and replacement_secret != current_secret:
            if _active_previous_secret(sub):
                raise WebhookSecretRotationError(
                    "A prior HMAC key is still within its 24-hour grace period; use the dedicated rotation schedule."
                )
            sub.previous_secret_key = _store_webhook_secret(current_secret)
            sub.previous_secret_expires_at = datetime.now(timezone.utc) + WEBHOOK_SECRET_GRACE_PERIOD
            sub.secret_version = old_version + 1
        sub.secret_key = _store_webhook_secret(replacement_secret)
    elif secret_was_provided:
        sub.secret_key = _store_webhook_secret(replacement_secret)
    elif next_auth_type == AuthType.HMAC and (sub.auth_type != AuthType.HMAC or not sub.secret_key):
        raise WebhookSecretRotationError("HMAC authentication requires a configured secret.")

    if secret_was_provided:
        changed_fields.append("secret_key")
    if not changed_fields:
        return sub

    if "auth_type" in updates and updates["auth_type"] != sub.auth_type:
        sub.previous_secret_key = None
        sub.previous_secret_expires_at = None

    for field, val in updates.items():
        setattr(sub, field, val)
    db.add(
        AuditLog(
            actor_id=getattr(actor, "id", None),
            actor_email=getattr(actor, "email", None),
            actor_name=getattr(actor, "full_name", None) or getattr(actor, "name", None),
            event_type="WEBHOOK_SUBSCRIPTION_UPDATED",
            module="webhooks",
            target_type="webhook_subscription",
            target_id=str(sub.id),
            target_name=sub.name,
            before_value={"changed_fields": changed_fields, "secret_version": old_version},
            after_value={"changed_fields": changed_fields, "secret_version": sub.secret_version or 1},
        )
    )
    await db.commit()
    await db.refresh(sub)
    return sub


async def delete_subscription(db: AsyncSession, sub_id: UUID, actor: Any) -> bool:
    sub = await get_subscription(db, sub_id)
    if not sub:
        return False
    db.add(
        AuditLog(
            actor_id=getattr(actor, "id", None),
            actor_email=getattr(actor, "email", None),
            actor_name=getattr(actor, "full_name", None) or getattr(actor, "name", None),
            event_type="WEBHOOK_SUBSCRIPTION_DELETED",
            module="webhooks",
            target_type="webhook_subscription",
            target_id=str(sub.id),
            target_name=sub.name,
            before_value={"auth_type": sub.auth_type.value, "secret_configured": bool(sub.secret_key)},
        )
    )
    await db.delete(sub)
    await db.commit()
    return True


async def test_subscription(db: AsyncSession, sub_id: UUID) -> Dict[str, Any]:
    """Send a test ping to subscription endpoint."""
    sub = await get_subscription(db, sub_id)
    if not sub:
        return {"success": False, "error": "Subscription not found"}

    test_event_id = uuid4()
    test_delivery_id = uuid4()
    test_payload = _build_event_envelope(
        event_id=test_event_id,
        event_code="test.ping",
        module="system",
        occurred_at=datetime.now(timezone.utc),
        payload={"message": "Webhook test from FMCG ERP"},
    )
    body_bytes = json.dumps(test_payload).encode()
    timestamp = str(int(time.time()))
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "X-Webhook-Event": "test.ping",
        "X-Webhook-Event-Id": str(test_event_id),
        "X-Webhook-Delivery-Id": str(test_delivery_id),
        "X-Webhook-Test": "true",
        "X-Webhook-Timestamp": timestamp,
    }
    _apply_custom_headers(headers, sub.headers)
    if sub.auth_type == AuthType.BEARER and sub.secret_key:
        headers["Authorization"] = f"Bearer {_read_webhook_secret(sub.secret_key)}"
    elif sub.auth_type == AuthType.HMAC and sub.secret_key:
        current_secret = _read_webhook_secret(sub.secret_key)
        headers["X-Webhook-Signature"] = _sign_payload(current_secret, body_bytes, timestamp)
        headers["X-Webhook-Key-Version"] = str(max(1, sub.secret_version or 1))
        previous_secret = _active_previous_secret(sub)
        if previous_secret:
            headers["X-Webhook-Signature-Previous"] = _sign_payload(
                previous_secret, body_bytes, timestamp
            )
            headers["X-Webhook-Previous-Key-Version"] = str(max(1, sub.secret_version or 1) - 1)

    try:
        async with provider_client(timeout=10) as client:
            resp = await client.post(sub.endpoint_url, content=body_bytes, headers=headers)
        return {
            "success": 200 <= resp.status_code < 300,
            "status_code": resp.status_code,
            "response": _redact_auth_values(resp.text, headers, sub.headers)[:500],
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


# ── Delivery queries ──────────────────────────────────────────────────────────

async def list_deliveries(
    db: AsyncSession,
    subscription_id: Optional[UUID] = None,
    event_log_id: Optional[UUID] = None,
    status: Optional[DeliveryStatus] = None,
    skip: int = 0,
    limit: int = 100,
) -> List[DeliveryAttempt]:
    q = select(DeliveryAttempt).order_by(desc(DeliveryAttempt.created_at))
    if subscription_id:
        q = q.where(DeliveryAttempt.subscription_id == subscription_id)
    if event_log_id:
        q = q.where(DeliveryAttempt.event_log_id == event_log_id)
    if status:
        q = q.where(DeliveryAttempt.status == status)
    result = await db.execute(q.offset(skip).limit(limit))
    return list(result.scalars().all())


async def list_dead_letter_deliveries(
    db: AsyncSession, skip: int = 0, limit: int = 100
) -> List[DeliveryAttempt]:
    """List actionable dead letters, excluding attempts with a replay child."""
    replayed_ids = select(DeliveryAttempt.replay_of_id).where(
        DeliveryAttempt.replay_of_id.is_not(None)
    )
    result = await db.execute(
        select(DeliveryAttempt)
        .where(
            DeliveryAttempt.status == DeliveryStatus.DEAD_LETTER,
            DeliveryAttempt.id.not_in(replayed_ids),
        )
        .order_by(desc(DeliveryAttempt.created_at), desc(DeliveryAttempt.id))
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def manual_retry_delivery(db: AsyncSession, delivery_id: UUID) -> Optional[DeliveryAttempt]:
    result = await db.execute(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.id == delivery_id)
        .with_for_update()
    )
    old = result.scalar_one_or_none()
    if not old or old.status not in {DeliveryStatus.FAILED, DeliveryStatus.DEAD_LETTER}:
        return None
    child_r = await db.execute(
        select(DeliveryAttempt.id)
        .where(DeliveryAttempt.replay_of_id == old.id)
        .limit(1)
    )
    if child_r.scalar_one_or_none() is not None:
        return None
    event_log_r = await db.execute(select(EventLog).where(EventLog.id == old.event_log_id))
    event_log = event_log_r.scalar_one_or_none()
    sub_r = await db.execute(select(Subscription).where(Subscription.id == old.subscription_id))
    sub = sub_r.scalar_one_or_none()
    if not event_log or not sub or not sub.active_flag:
        return None
    new_attempt = DeliveryAttempt(
        event_log_id=old.event_log_id,
        subscription_id=old.subscription_id,
        attempt_no=old.attempt_no + 1,
        replay_of_id=old.id,
        status=DeliveryStatus.PENDING,
        error_message="[manual retry]",
    )
    db.add(new_attempt)
    await db.flush()
    await _deliver_attempt(db, new_attempt, event_log, sub)
    await db.commit()
    return new_attempt


# ── Inbound Endpoints ─────────────────────────────────────────────────────────

async def list_inbound_endpoints(db: AsyncSession) -> List[InboundEndpoint]:
    result = await db.execute(select(InboundEndpoint).order_by(InboundEndpoint.endpoint_path))
    return list(result.scalars().all())


async def create_inbound_endpoint(
    db: AsyncSession, data: InboundEndpointCreate, actor: Any
) -> InboundEndpoint:
    if settings.ENVIRONMENT.lower() == "production" and data.auth_type == AuthType.NONE:
        raise ValueError("Inbound webhook endpoints require authentication in production")
    values = data.model_dump()
    values["secret_key"] = _store_webhook_secret(values.get("secret_key"))
    obj = InboundEndpoint(**values)
    db.add(obj)
    await db.flush()
    db.add(
        AuditLog(
            actor_id=getattr(actor, "id", None),
            actor_email=getattr(actor, "email", None),
            actor_name=getattr(actor, "full_name", None) or getattr(actor, "name", None),
            event_type="WEBHOOK_INBOUND_ENDPOINT_CREATED",
            module="webhooks",
            target_type="webhook_inbound_endpoint",
            target_id=str(obj.id),
            target_name=obj.name,
            after_value={"auth_type": obj.auth_type.value, "secret_configured": bool(obj.secret_key)},
        )
    )
    await db.commit()
    await db.refresh(obj)
    return obj


async def get_inbound_endpoint_by_path(db: AsyncSession, path: str) -> Optional[InboundEndpoint]:
    result = await db.execute(
        select(InboundEndpoint).where(
            and_(InboundEndpoint.endpoint_path == path, InboundEndpoint.active_flag == True)  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


def verify_inbound_signature(
    endpoint: InboundEndpoint,
    body: bytes,
    sig_header: Optional[str],
    timestamp_header: Optional[str] = None,
    now: Optional[datetime] = None,
) -> bool:
    current_time = now or datetime.now(timezone.utc)
    current_secret = _read_webhook_secret(endpoint.secret_key)
    secrets_to_check = [current_secret] if current_secret else []
    previous_secret = _active_previous_secret(endpoint, current_time)
    if previous_secret:
        secrets_to_check.append(previous_secret)

    if endpoint.auth_type == AuthType.NONE:
        return settings.ENVIRONMENT.lower() != "production"
    if endpoint.auth_type == AuthType.HMAC:
        if not secrets_to_check or not sig_header:
            return False
        received = sig_header.strip()
        if timestamp_header is not None:
            if (
                not timestamp_header.isascii()
                or not timestamp_header.isdigit()
                or not 1 <= len(timestamp_header) <= 12
            ):
                return False
            try:
                signed_at = int(timestamp_header)
            except ValueError:
                return False
            if abs(int(current_time.timestamp()) - signed_at) > WEBHOOK_SIGNATURE_TOLERANCE_SECONDS:
                return False
            return any(
                hmac.compare_digest(_sign_payload(secret, body, timestamp_header), received)
                for secret in secrets_to_check
            )

        # Compatibility for senders that predate timestamp-prefixed signatures.
        received_hex = received.removeprefix("sha256=")
        return any(
            hmac.compare_digest(
                hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), received_hex
            )
            for secret in secrets_to_check
        )
    if endpoint.auth_type == AuthType.BEARER:
        if not sig_header:
            return False
        received = sig_header.removeprefix("Bearer ").strip()
        return any(hmac.compare_digest(secret, received) for secret in secrets_to_check)
    return False


# ── Dashboard ─────────────────────────────────────────────────────────────────

async def get_dashboard(db: AsyncSession) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    t24h = now - timedelta(hours=24)
    t7d = now - timedelta(days=7)

    events_24h_r = await db.execute(select(func.count()).where(EventLog.created_at >= t24h))
    events_24h = events_24h_r.scalar_one()

    events_7d_r = await db.execute(select(func.count()).where(EventLog.created_at >= t7d))
    events_7d = events_7d_r.scalar_one()

    deliveries_24h_r = await db.execute(
        select(func.count()).where(DeliveryAttempt.created_at >= t24h)
    )
    deliveries_24h = deliveries_24h_r.scalar_one()

    sent_24h_r = await db.execute(
        select(func.count()).where(
            and_(DeliveryAttempt.status == DeliveryStatus.SENT, DeliveryAttempt.created_at >= t24h)
        )
    )
    sent_24h = sent_24h_r.scalar_one()
    success_rate = (sent_24h / deliveries_24h * 100) if deliveries_24h > 0 else 100.0

    pending_r = await db.execute(
        select(func.count()).where(DeliveryAttempt.status.in_([DeliveryStatus.PENDING, DeliveryStatus.RETRYING]))
    )
    pending = pending_r.scalar_one()

    replayed_ids = select(DeliveryAttempt.replay_of_id).where(
        DeliveryAttempt.replay_of_id.is_not(None)
    )
    dead_r = await db.execute(
        select(func.count()).where(
            DeliveryAttempt.status == DeliveryStatus.DEAD_LETTER,
            DeliveryAttempt.id.not_in(replayed_ids),
        )
    )
    dead = dead_r.scalar_one()

    active_subs_r = await db.execute(
        select(func.count()).where(Subscription.active_flag == True)  # noqa: E712
    )
    active_subs = active_subs_r.scalar_one()

    top_events_r = await db.execute(
        select(EventLog.event_code, func.count().label("cnt"))
        .where(EventLog.created_at >= t24h)
        .group_by(EventLog.event_code)
        .order_by(desc("cnt"))
        .limit(10)
    )
    top_events = [{"event_code": r[0], "count": r[1]} for r in top_events_r.all()]

    recent_failures_r = await db.execute(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.status.in_([DeliveryStatus.FAILED, DeliveryStatus.DEAD_LETTER]))
        .order_by(desc(DeliveryAttempt.created_at))
        .limit(5)
    )
    recent_failures = [
        {"id": str(r.id), "subscription_id": str(r.subscription_id),
         "status": r.status.value, "error": r.error_message}
        for r in recent_failures_r.scalars().all()
    ]

    return {
        "total_events_24h": events_24h,
        "total_events_7d": events_7d,
        "total_deliveries_24h": deliveries_24h,
        "delivery_success_rate_24h": round(success_rate, 2),
        "pending_deliveries": pending,
        "dead_letter_count": dead,
        "active_subscriptions": active_subs,
        "top_events": top_events,
        "recent_failures": recent_failures,
    }


# ── Reports ───────────────────────────────────────────────────────────────────

async def get_report(db: AsyncSession, days: int = 7) -> Dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=days)

    total_r = await db.execute(
        select(func.count()).where(DeliveryAttempt.created_at >= since)
    )
    total = total_r.scalar_one()

    sent_r = await db.execute(
        select(func.count()).where(
            and_(DeliveryAttempt.status == DeliveryStatus.SENT, DeliveryAttempt.created_at >= since)
        )
    )
    sent = sent_r.scalar_one()

    failed_r = await db.execute(
        select(func.count()).where(
            and_(DeliveryAttempt.status == DeliveryStatus.FAILED, DeliveryAttempt.created_at >= since)
        )
    )
    failed = failed_r.scalar_one()

    dead_r = await db.execute(
        select(func.count()).where(
            and_(DeliveryAttempt.status == DeliveryStatus.DEAD_LETTER, DeliveryAttempt.created_at >= since)
        )
    )
    dead = dead_r.scalar_one()

    avg_retry_r = await db.execute(
        select(func.avg(DeliveryAttempt.attempt_no)).where(DeliveryAttempt.created_at >= since)
    )
    avg_retry = float(avg_retry_r.scalar_one() or 1.0)

    top_producers_r = await db.execute(
        select(EventLog.module, func.count().label("cnt"))
        .where(EventLog.created_at >= since)
        .group_by(EventLog.module)
        .order_by(desc("cnt"))
        .limit(10)
    )
    top_producers = [{"module": r[0], "count": r[1]} for r in top_producers_r.all()]

    # Latency per subscription
    latency_r = await db.execute(
        select(DeliveryAttempt.subscription_id, func.avg(DeliveryAttempt.duration_ms).label("avg_ms"))
        .where(
            and_(
                DeliveryAttempt.created_at >= since,
                DeliveryAttempt.duration_ms.isnot(None),
            )
        )
        .group_by(DeliveryAttempt.subscription_id)
        .limit(20)
    )
    latency = [{"subscription_id": str(r[0]), "avg_latency_ms": round(float(r[1] or 0), 1)} for r in latency_r.all()]

    # Failure reasons
    errors_r = await db.execute(
        select(DeliveryAttempt.response_status, func.count().label("cnt"))
        .where(
            and_(
                DeliveryAttempt.created_at >= since,
                DeliveryAttempt.response_status.isnot(None),
                DeliveryAttempt.status.in_([DeliveryStatus.FAILED, DeliveryStatus.DEAD_LETTER]),
            )
        )
        .group_by(DeliveryAttempt.response_status)
        .order_by(desc("cnt"))
        .limit(10)
    )
    failure_reasons = [{"http_status": r[0], "count": r[1]} for r in errors_r.all()]

    return {
        "delivery_success_rate": round((sent / total * 100) if total > 0 else 100.0, 2),
        "total_delivered": sent,
        "total_failed": failed,
        "total_dead_letter": dead,
        "avg_retry_count": round(avg_retry, 2),
        "top_event_producers": top_producers,
        "failure_reasons": failure_reasons,
        "subscription_latency": latency,
    }


# ── AI Agents ─────────────────────────────────────────────────────────────────

async def ai_health_monitor(db: AsyncSession) -> Dict[str, Any]:
    """AI Agent 1: Detect failing endpoints, latency spikes, high retry patterns."""
    since = datetime.now(timezone.utc) - timedelta(hours=24)

    # Subscriptions with high failure rate
    subs_r = await db.execute(
        select(Subscription).where(Subscription.active_flag == True)  # noqa: E712
    )
    subs = list(subs_r.scalars().all())

    failing = []
    for sub in subs:
        total_r = await db.execute(
            select(func.count()).where(
                and_(DeliveryAttempt.subscription_id == sub.id, DeliveryAttempt.created_at >= since)
            )
        )
        total = total_r.scalar_one()
        if total == 0:
            continue
        failed_r = await db.execute(
            select(func.count()).where(
                and_(
                    DeliveryAttempt.subscription_id == sub.id,
                    DeliveryAttempt.status.in_([DeliveryStatus.FAILED, DeliveryStatus.DEAD_LETTER]),
                    DeliveryAttempt.created_at >= since,
                )
            )
        )
        failed = failed_r.scalar_one()
        failure_rate = failed / total * 100 if total > 0 else 0

        avg_lat_r = await db.execute(
            select(func.avg(DeliveryAttempt.duration_ms)).where(
                and_(
                    DeliveryAttempt.subscription_id == sub.id,
                    DeliveryAttempt.status == DeliveryStatus.SENT,
                    DeliveryAttempt.created_at >= since,
                )
            )
        )
        avg_lat = float(avg_lat_r.scalar_one() or 0)

        if failure_rate > 30 or avg_lat > 5000:
            failing.append({
                "subscription_id": str(sub.id),
                "name": sub.name,
                "endpoint_url": sub.endpoint_url,
                "failure_rate_pct": round(failure_rate, 1),
                "avg_latency_ms": round(avg_lat, 0),
                "recommendation": (
                    "Endpoint consistently failing — verify URL, auth, and server health."
                    if failure_rate > 30 else "High latency detected — consider increasing timeout."
                ),
            })

    dead_total_r = await db.execute(
        select(func.count()).where(
            and_(DeliveryAttempt.status == DeliveryStatus.DEAD_LETTER, DeliveryAttempt.created_at >= since)
        )
    )
    dead_total = dead_total_r.scalar_one()

    return {
        "agent": "Integration Health Monitor",
        "window_hours": 24,
        "failing_subscriptions": failing,
        "dead_letter_count_24h": dead_total,
        "summary": f"{len(failing)} subscription(s) need attention. {dead_total} events in dead-letter queue.",
    }


async def ai_payload_advisor(db: AsyncSession) -> Dict[str, Any]:
    """AI Agent 2: Suggest payload field improvements per event type."""
    # Find most published event codes
    result = await db.execute(
        select(EventLog.event_code, func.count().label("cnt"))
        .group_by(EventLog.event_code)
        .order_by(desc("cnt"))
        .limit(5)
    )
    top_events = result.all()

    recommendations = []
    for event_code, cnt in top_events:
        # Sample 1 event payload
        sample_r = await db.execute(
            select(EventLog).where(EventLog.event_code == event_code).limit(1)
        )
        sample = sample_r.scalar_one_or_none()
        if not sample:
            continue
        envelope = _canonical_event_payload(sample)
        data = envelope.get("data", {})
        keys = list(data.keys()) if isinstance(data, dict) else []
        missing = []
        if not envelope.get("reference", {}).get("id"):
            missing.append("reference.id in event envelope")
        if len(keys) < 3:
            missing.append("more context fields (timestamps, changed_fields)")
        recommendations.append({
            "event_code": event_code,
            "publish_count": cnt,
            "current_fields": [k for k in keys if not k.startswith("_")],
            "suggestions": missing or ["Payload looks complete"],
        })

    return {
        "agent": "Payload Advisor",
        "recommendations": recommendations,
        "tip": "Include actor_id, changed_fields, and before/after values in update events for better consumer experience.",
    }


async def ai_anomaly_detector(db: AsyncSession) -> Dict[str, Any]:
    """AI Agent 3: Detect unusual event volumes and error bursts."""
    now = datetime.now(timezone.utc)
    t1h = now - timedelta(hours=1)
    t24h = now - timedelta(hours=24)

    # Compare last hour vs 24h average
    last_hour_r = await db.execute(select(func.count()).where(EventLog.created_at >= t1h))
    last_hour = last_hour_r.scalar_one()

    total_24h_r = await db.execute(select(func.count()).where(EventLog.created_at >= t24h))
    total_24h = total_24h_r.scalar_one()
    hourly_avg = total_24h / 24 if total_24h else 0

    volume_anomaly = last_hour > hourly_avg * 3 if hourly_avg > 0 else False

    # Error burst: failures in last 1h
    errors_1h_r = await db.execute(
        select(func.count()).where(
            and_(
                DeliveryAttempt.status.in_([DeliveryStatus.FAILED, DeliveryStatus.DEAD_LETTER]),
                DeliveryAttempt.created_at >= t1h,
            )
        )
    )
    errors_1h = errors_1h_r.scalar_one()

    errors_24h_r = await db.execute(
        select(func.count()).where(
            and_(
                DeliveryAttempt.status.in_([DeliveryStatus.FAILED, DeliveryStatus.DEAD_LETTER]),
                DeliveryAttempt.created_at >= t24h,
            )
        )
    )
    errors_24h = errors_24h_r.scalar_one()
    error_avg = errors_24h / 24 if errors_24h else 0
    error_burst = errors_1h > error_avg * 3 if error_avg > 0 else (errors_1h > 20)

    anomalies = []
    if volume_anomaly:
        anomalies.append({
            "type": "HIGH_EVENT_VOLUME",
            "message": f"Last hour had {last_hour} events vs hourly avg of {hourly_avg:.1f}",
            "severity": "WARNING",
        })
    if error_burst:
        anomalies.append({
            "type": "ERROR_BURST",
            "message": f"Last hour had {errors_1h} delivery errors vs hourly avg of {error_avg:.1f}",
            "severity": "HIGH",
        })

    return {
        "agent": "Anomaly Detector",
        "anomalies_detected": len(anomalies),
        "anomalies": anomalies,
        "last_hour_events": last_hour,
        "hourly_avg_events": round(hourly_avg, 1),
        "last_hour_errors": errors_1h,
        "note": "Anomalies are reported only — no automatic action taken.",
    }
