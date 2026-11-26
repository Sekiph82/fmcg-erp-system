# Connectors: contract index, activation runbooks, troubleshooting

Status: current as of 2026-11-27 (M52.S01.T011). Companion to [ARCHITECTURE.md](ARCHITECTURE.md).

**Software readiness is not activation.** Every row below is tested against a local simulator or a documented public contract. No real account, key, domain or tenant exists yet (owner directive 2026-11-25, accountless pre-factory development), so every connector reads `NOT_CONNECTED` / `NOT_CONFIGURED` (or `SIMULATED` against a simulator) in a real environment and is `HEALTHY` only after a recorded successful run (`integration_console_service.py`). A simulated success is never shown as `LIVE_CONNECTED`, `LIVE_SENT`, `LIVE_PAID` or `LIVE_PUBLISHED`.

## Contract and runbook index

| Connector | Code | Simulator (`backend/tests/provider_sim/`) | Contract / runbook |
|---|---|---|---|
| Google / Microsoft OAuth, Gmail, Graph mail, calendars | `oauth_service.py`, `email_mailbox_service.py`, `calendar_sync_service.py` | `app.py`, `calmail_app.py` | [INTEGRATION_HARNESS.md](INTEGRATION_HARNESS.md) (scopes, what needs real accounts) |
| M-Pesa Daraja, SMS, WhatsApp, SMTP, Shopify, AI keys | `mpesa` endpoints, `whatsapp.py`, `ai_provider.py` | `app.py` (Daraja contract tests), WhatsApp via signed-webhook helper `signing.py` | [CANLI_ANAHTARLAR_REHBERI.md](CANLI_ANAHTARLAR_REHBERI.md) (Turkish, step-by-step live key entry and checklist) |
| SAML SSO, Parquet export, business-card OCR | `m50_data_sso`, `card_ocr_service.py` | `saml_idp_m50_app.py`, `oidc_app.py` | [INSTALL_M50_LIBRARIES.md](INSTALL_M50_LIBRARIES.md) |
| Prospecting, enrichment, intent | `m50_prospecting_service.py`, `m50_enrichment_service.py` | `prospecting_m50_app.py` | `docs/user-manual` (CRM prospecting) |
| Social, ads, audiences | `ads_adapters.py`, `audience_sync_adapters.py` | `social_app.py`, `social_m49_app.py`, `ads_app.py`, `ads_lists_app.py`, `audience_sync_app.py` | in-app Integrations -> Console |
| E-signature | `esign_provider_service.py` | `esign_app.py` | in-app Integrations -> Provider keys |
| Voice / contact centre | `contact_center_service.py` | `voice2_app.py` | in-app Integrations -> Console |
| Storage (S3-compatible) | `m51_s3.py`, `m51_storage.py` | `s3_app.py` | `M51_STORAGE_*` in `backend/app/core/config.py` |
| SEO / Search Console | `m51_seo_crawler.py`, `m51_gsc_service.py` | `seo_m51_app.py` | in-app SEO |
| Image generation | `m51_image_gen.py` | `image_m51_app.py` | in-app Media studio |
| Warehouse export, card payments | `warehouse_exports.py`, `card_payment_service.py` | `warehouse_app.py`, `card_app.py` | in-app Integrations |
| Slack approvals | `approval_inbox_service.py` | `slack_app.py` | in-app Integrations |
| KRA eTIMS, bank APIs, IoT/MQTT, label printers | `etims_connector.py`, `bank_api_service.py`, `iot_service.py`, `label_printer_service.py` | sandbox modes in each service | [DEPLOYMENT.md](DEPLOYMENT.md), capability table in ARCHITECTURE.md |

Per-connector status and the env vars each live mode needs: `GET /api/v1/integrations/...` (Integrations -> Console) or `backend/app/core/integration_capabilities.py`.

## Activation runbook (when the owner has real accounts)

Not done and not claimed. Order of work, each step recorded as its own activation task:

1. Public HTTPS domain, `.env.production` from `.env.production.example`, `ENVIRONMENT=production`, distinct `SECRET_KEY` and `WEBHOOK_SECRET_ENCRYPTION_KEY` (rotating `SECRET_KEY` makes stored provider keys undecryptable; re-enter them), `OTP_DEV_DELIVERY_MODE=false`, `FORWARDED_ALLOW_IPS` set to the proxy.
2. `PROVIDER_EGRESS=live` (production default). Outside production the default is `local`, which only allows loopback, `*.localhost` and `*.test` hosts.
3. Enter credentials in Integrations -> Provider keys (encrypted, shown only as set/unset) or the per-connector screen.
4. Register callback/redirect URLs at the provider (OAuth redirect, M-Pesa callback, WhatsApp webhook verify token, signed webhooks); the ERP verifies signatures on every inbound callback.
5. Run one real, low-value operation per connector; the connector turns `HEALTHY` only after it succeeds. Provider-side approvals (Google restricted scopes, Microsoft publisher verification, Safaricom Go Live, KRA eTIMS onboarding) are outside the software.
6. Keep `SEED_DEMO_DATA=false` and never load `demo-data/` into a production database.

## Troubleshooting

| Symptom | Likely cause and check |
|---|---|
| Connector shows `NOT_CONNECTED` / `NOT_CONFIGURED` | No credentials stored. Integrations -> Provider keys; for env-driven connectors see `live_env_vars` in the capability registry. |
| Provider call refused with an egress error | `PROVIDER_EGRESS` is `local` or `off`, or the URL is not https in `live`. Check the setting and the target host. |
| Connector stays `NO_DATA`, `SIMULATED` or never `HEALTHY` | Health needs a recorded successful run; trigger one test action and read Integrations -> Console error text (secrets are redacted). |
| Stored provider keys stopped working after a deploy | `SECRET_KEY` or `WEBHOOK_SECRET_ENCRYPTION_KEY` changed; restore the old value or re-enter the keys. |
| 429 from a provider | Back-off is automatic; check the retry-after in the connector error and reduce sync frequency. |
| API answers 503 on critical endpoints | Redis is down and `RATE_LIMIT_FAIL_CLOSED` is on (default in production). Restore Redis. |
| Login fails after pulling a new database | The admin password in `.env` is only applied at creation; use `backend/scripts/reset_dev_admin_password.py` (development) or `SYNC_INITIAL_ADMIN_PASSWORD=true` (development only). |
| `alembic` reports a missing revision or empty tables | Run `alembic upgrade head` before starting the backend ([DEPLOYMENT.md](DEPLOYMENT.md)). |
| Media upload or transcode fails | `ffmpeg` missing (not installed in the backend image today; set `M51_FFMPEG_PATH` or add it to the image), upload quota (`M51_STORAGE_QUOTA_BYTES`) or ClamAV unreachable while `M51_REQUIRE_SCAN` is on (fails closed). |
| Liveness / readiness | `GET /live` (process), `GET /health` (dependencies). |

Further operations notes: [DEPLOYMENT.md](DEPLOYMENT.md), [PRIVACY_RETENTION.md](PRIVACY_RETENTION.md), [SECURITY_REVIEW.md](SECURITY_REVIEW.md), [PERFORMANCE_BUDGETS.md](PERFORMANCE_BUDGETS.md).
