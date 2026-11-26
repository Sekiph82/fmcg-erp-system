# Errors, correlation, retry and dead letters (M52.S01.T004)

## Error envelope
Every error body is `{"error", "code", "detail", "path", "correlation_id"}` (validation errors add `fields`). The id comes from the
caller's `X-Request-ID` when it is an 8-64 character token (`[A-Za-z0-9._:-]`), otherwise a new UUID; it is also returned in the
`X-Request-ID` response header, added to every log record (`correlation_id`), stored on dead letters and sent to providers as
`X-Request-ID` by `provider_client()`.

## Redacted logging
`app.core.safe_log.redact / redact_text / safe_exc` mask secrets by key name (password, token, api key, authorization, cookie ...)
and by shape (bearer tokens, JWTs, URL credentials and `?token=`, long hex, card-like numbers, e-mail local parts, phone numbers).
The JSON log formatter runs every message and traceback through it; dead-letter payloads and messages are stored already redacted.

## Retry
`app.core.retry.retry_async` is the one retry helper: exponential backoff with full jitter, cap, `Retry-After` honoured, 4xx never
retried. A non-idempotent write must pass `retry_if` that only accepts "nothing was sent" failures; an ambiguous timeout after such a
write is an **unknown outcome**, not a retry.

## Dead letters
Table `m52_dead_letters` (+ trail `m52_dead_letter_events`). One row per failing unit of work (idempotency key); `mode` is
`LOCAL_SIMULATED` (egress local), `REAL` (live) or `OFF`, shown in the console so simulator failures are never mistaken for real ones.

| State | Meaning | Allowed next |
|---|---|---|
| OPEN | retries exhausted | replay, discard |
| REPLAYING | replay claim committed (a crash leaves this; after 15 min it becomes NEEDS_RECONCILIATION) | - |
| REPLAYED | replay succeeded | - |
| NEEDS_RECONCILIATION | the answer never arrived: it may have gone out | reconcile (delivered / not delivered), discard. **Never replayed automatically.** |
| RECONCILED_DELIVERED | a person confirmed delivery; nothing is sent | - |
| DISCARDED | closed with a reason | - |

Replay is claimed under a row lock and committed before the replayer runs, so a second click, a second worker or a crash cannot send
twice. A source without a registered replayer (`reliability_service.register_replayer`) can only be reconciled or discarded.
Built in: `webhook_delivery` (exhausted outbound webhook deliveries, replayed through the existing lineage-guarded retry) and
`social_post` unknown outcomes (reconcile only).

API (`/api/v1/reliability`): `GET /summary`, `GET /dead-letters`, `GET /dead-letters/{id}`, `POST .../replay`, `.../reconcile`,
`.../discard`. Reading needs `audit.view`; replay/reconcile/discard need `integrations.edit`; every decision is in the audit log.
UI: Security -> Reliability console (`/dashboard/security/reliability`).

## Rate limiting (T002) in one paragraph
`app.core.rate_limit`: Redis Lua sliding window (atomic, Redis TIME), keys HMAC-hashed, scopes = whatever the caller passes (client
address, user, tenant, token). `TRUSTED_PROXIES` (CIDR list) makes `X-Forwarded-For` count, walked from the right. Critical limiters
(login, OTP, payment callbacks, visitor verification) answer 503 + `Retry-After` when Redis is down and
`RATE_LIMIT_FAIL_CLOSED` is on (default: production); every other limiter degrades to a per-process window.
