# POVU CONNECT operations, privacy and licence review (M55.S01.T002), 2026-12-05

Review of the running local stack and its code. "OK" = in place and covered; "GAP" = must be done before production (owner decision or
production setup); nothing here was changed in production.

## 1. Recovery

| Item | State | Where |
|---|---|---|
| Synapse database | OK: `connect/scripts/backup.sh` writes a `pg_dump -Fc`; restore with `pg_restore --clean` | README "Backup and restore" |
| Signing key, media store, Synapse secrets | OK: same script tars `.local/synapse` (key, media, config) | backup.sh |
| End-to-end keys of people | OK: in-app key backup with recovery key/passphrase (server holds only the encrypted backup, which the DB dump includes) | M53 `e2e/backup.mjs` |
| LiveKit / lk-jwt | OK: stateless; only `LIVEKIT_SECRET` in `.local/.env` (keep with the backup, it is a credential) | init_calls.sh |
| ERP mapping (identity links, rooms, outboxes) | OK: ERP tables (`identity_links`, `connect_rooms`, `connect_notices`, `connect_partner_events`, push subscriptions) are in the normal ERP backup; rooms are re-reconciled from the ERP, never the other way | connect_directory.py |
| Restore drill | GAP: a full restore of Synapse DB + media on a clean host has not been run; do it once on staging before go-live | — |

## 2. Backpressure, retries and quotas

- ERP -> CONNECT notices: outbox rows with the Matrix transaction id = notice id, so retries never post twice; failed notices retried
  for 24 h by the reconciler (`connect_notify.retry_pending`, SKIP LOCKED). Partner events and campaign posts use the same outbox
  (`connect_partner_events`, status `sent` / `no_consent`). OK.
- Synapse outage: reconcilers (team/customer/supplier/trip rooms, offboarding) run every pass until Synapse confirms; nothing is
  skipped, only delayed. OK.
- Assistant worker: one `/sync` reader, position row locked `FOR UPDATE SKIP LOCKED`; replayed events answered once. OK.
- Rate limits: Synapse `rc_login`, `rc_message`, `rc_delayed_event_mgmt`; ERP public push routes share the public rate limit. OK.
- Uploads: `max_upload_size: 50M`. GAP: no per-person media storage quota (Synapse has none built in); watch disk and decide a limit.
- Calls: SFU ports limited to 50100-50120 (about 10 people at once locally); production needs a sized port range and public IP.

## 3. Retention and privacy

- Push: Synapse sends no message content (`push.include_content: false`); the ERP gateway reads only room and event type and sends a
  generic text; nothing private reaches the browser vendor. OK.
- Business rooms (ERP-made, unencrypted) are readable by the company by design and say so in the room banner; private chats and
  DMs are end-to-end encrypted. OK.
- Offboarding keeps messages (`erase=false`) for business records; partner sessions end on deactivation. OK.
- Remote media is not used (no federation); `media_retention.remote_media_lifetime: 14d`. OK.
- GAP: no Synapse message retention policy (`retention:` not set), so messages and local media are kept forever. Owner decision:
  how long business chats are kept (legal/tax hold vs data minimisation, Kenya Data Protection Act), then set `retention` and a purge job.
- GAP: a person's data export/erasure request: Synapse admin API supports it (`/_synapse/admin/v1/deactivate` with erase,
  `/users/<id>/media`), but there is no ERP screen for it yet; handle by the admin runbook until then.

## 4. Licences and corresponding source

| Component | Licence | Use |
|---|---|---|
| Synapse, Element Web, Element Call (inside the Element Web image), banner module | AGPL-3.0 (Element multi-licence) | unmodified, pinned; source via `scripts/fetch_sources.sh` |
| lk-jwt-service | AGPL-3.0 or Element commercial (check LICENSE at the tag) | unmodified image, pinned digest |
| LiveKit server | Apache-2.0 | unmodified image, pinned digest |
| POVU CONNECT app (`connect/app`) | AGPL-3.0-or-later (our code) | built here |
| Compound web + design tokens (in the app) | AGPL-3.0 (Element multi-licence) | npm, pinned |
| matrix-js-sdk, matrix-widget-api | Apache-2.0 | npm, pinned |
| PostgreSQL, Caddy, React | PostgreSQL, Apache-2.0, MIT | unmodified |

- SBOM: `connect/sbom/app.cdx.json`, `images.cdx.json`, `sdk-smoke.cdx.json`.
- ERP stays a separate program that talks to Synapse over HTTP APIs; no ERP code is linked into AGPL components. OK.
- GAP: the app is AGPL and is used over the network, so its users must be offered its corresponding source (AGPL section 13). The
  app has no "Source code" link yet. Owner decision: where the app source is published (a public mirror of `connect/app` only, or a
  download on the CONNECT server); then add the link in Profile.
- README licence table updated with LiveKit, lk-jwt, Element Call, the app, Compound and matrix-widget-api. OK.

## 5. Upgrade and rollback

- Pins: `connect/UPSTREAM.lock.json` (versions + digests) and compose image digests; update steps and rollback (including database
  restore when Synapse migrated) in README "Update and rollback". OK.
- Calls stack: Element Call ships inside the Element Web image, so it moves with Element Web; lk-jwt standalone limitation (no room
  membership check) is closed by a Synapse upgrade + application-service mode (README "Calls"). GAP before production.

## 6. No hard-coded public endpoints

- App: the ERP origin (`VITE_ERP_URL`) and the push gateway (`VITE_PUSH_GATEWAY_URL`) come from the build environment; the fallbacks
  are local-only (`http://localhost:3000`, `http://host.docker.internal:8000`). GAP: a production build must set both (add a check
  in the production build script).
- Synapse `public_baseurl`, `matrix_rtc.transports`, Element `base_url`, LiveKit `LIVEKIT_URL` and the OpenID route are set in
  config for `connect.povu-demo.test` / `localhost:8448`; README "Production" lists each one to change. OK (config, not code).
- ERP: `CONNECT_ADMIN_URL`, `CONNECT_PUBLIC_URL` from settings. OK.

## Owner decisions collected here (BLOCKED)

1. Message/media retention period (section 3).
2. Where the app's AGPL source is offered (section 4).
3. Media quota per person (section 2).
4. Staging restore drill and production calls sizing (sections 1, 2).
