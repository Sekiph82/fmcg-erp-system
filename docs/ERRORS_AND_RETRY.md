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

## Review fixes (M52.S01.T016) - runbook notes

**Egress guard and outbound webhooks.** Outbound webhook deliveries (and every other legacy client: M-Pesa, e-TIMS, SMS, CBK rates,
Shopify, web push, the AI internal call, WhatsApp) now go through `provider_client()`. In `PROVIDER_EGRESS=local` a subscriber URL that is
not loopback/`*.test` is refused (the attempt fails and retries); in `live` the host must be public https and the connection is DNS-pinned;
`off` sends nothing. A `transport=` argument no longer skips the guard in production code: only the test suite switch
(`provider_http.allow_custom_transport`, set by `tests/conftest.py`) or `set_test_transport()` does.

**Login limiter and Redis.** `check_login_allowed` answers **503 + Retry-After 5** when Redis is unreachable and `RATE_LIMIT_FAIL_CLOSED`
is on (default in production): nobody can sign in without the shared lockout state. Set it to `false` only knowingly. Other limiters degrade
to a per-process window. Provider callbacks (M-Pesa, card IPN, e-sign: signature or token verified downstream) are never fail-closed and use a
3000/min per-address cap.

**One-time lockout key rename.** Redis keys changed from `ll:fail:<identifier>` / `ll:lock:<identifier>` / `ai:rl:<user>:<endpoint>` to
HMAC-hashed names (`ll:fail:<hash>`, `ll:lock:<hash>`, `ai:rl:<hash>:<endpoint>`). At the first deploy of M52 active lockouts and rate-limit
windows under the old names are simply ignored (they lapse); old keys expire by their own TTL. No migration is needed. Rotating `SECRET_KEY`
re-keys them the same way.

**M-Pesa reconcile coverage.** `m52_reconcile.mpesa_pending_tick` (hub tick) queries Daraja with the official STK Push Query
(`POST /mpesa/stkpushquery/v1/query`: BusinessShortCode, Password = base64(shortcode + passkey + timestamp), Timestamp, CheckoutRequestID,
through `provider_client`) for every push still PENDING after 2 minutes:
- the integrations ledger (`IntegrationMpesaTransaction`, any `related_entity_type`): payment-link attempts are settled through the callback
  path, other types get their status resolved;
- the sales-order pushes (`mpesa_service` / table `mpesa_transactions`: field app, customer portal, `/sales/orders/{id}/mpesa`) via
  `mpesa_service.query_status`: ResultCode 0 completes the transaction and re-evaluates the order's PAID/PARTIALLY_PAID status; 1032/1037/17
  cancel it; Daraja's "500.001.1001 being processed" leaves it PENDING. These are queried only when Daraja credentials are configured
  (an unconfigured push is an offline simulation, nothing to ask).
If Daraja credentials exist but the OAuth token call fails (a transient outage), the query answers "token unavailable" and the push stays
PENDING for the next tick; the simulated "cancelled" answer exists only for the unconfigured offline case. Settlement is idempotent with the callback: a COMPLETED sales transaction never changes again (a replayed or late failing callback is ignored; a
replayed success may only add the receipt number), and a late success after a cancel/failure is still honoured. `MPESA_BASE_URL_OVERRIDE`
points the adapter at the local Daraja simulator (`backend/tests/provider_sim/daraja_app.py`, still subject to `PROVIDER_EGRESS`).
Failures land in the dead letters as `mpesa_status_query` / `mpesa_so_status_query` (replayable: both are reads).

**Payments.** Only an explicit `Idempotency-Key` header dedupes a customer or purchase payment (stored in `idempotency_key`; the key is scoped
**per user and per invoice**: the same key sent by another user, or on another invoice, is a different request). A free-text `reference` never does. Repeated shipment invoicing is deduped on the shipment itself.

**Dead-letter authorization.** Replay / reconcile / discard are per source: `webhook_delivery` is superuser-only; `social_post`
needs `marketing.edit`, M-Pesa sources `finance.create`, `esign_reconcile` `sales.edit`, `agent_job` `ai.edit`, anything else
`integrations.edit`. `GET /reliability/summary` only reads; stuck REPLAYING items are moved to NEEDS_RECONCILIATION by the hub tick.
