# POVU CONNECT commissioning register (M55.S02.T001)

These steps need real accounts, domains, devices or business decisions. They cannot be done or proven on the local synthetic stack.
Everything that software can do locally is done and tested (see `evidence/final/SUMMARY.md`). Each row says what is ready and what
the owner must provide.

| # | Item | Ready here | Owner provides / does |
|---|---|---|---|
| C1 | Production domain and TLS | Proxy config, `public_baseurl`, Element `base_url`, OpenID route, `matrix_rtc.transports` and LiveKit URL are all config values (README "Production") | Choose the permanent Matrix `server_name` (cannot change later), DNS, certificates; set the values; keep `/_synapse/admin` internal |
| C2 | Production hosting | Compose file with pinned digests; backup/restore and update/rollback steps (README) | Server(s), sizing, monitoring, off-site backups; one restore drill on staging (OPS_REVIEW 1) |
| C3 | Calls at scale | LiveKit + TURN self-hosted, tested with 2 people locally (group, encrypted, desktop) | Public IP, UDP port range sized for the expected calls, TURN over TLS on 443; Synapse upgrade + lk-jwt as application service (room membership check) |
| C4 | Real browser push | Push gateway, VAPID keys, service worker, call push; proven with a local push-service fixture | HTTPS domain (C1); then a real phone test: Android Chrome and iPhone (Home Screen PWA, iOS 16.4+) receive message and call notices with the app closed |
| C5 | Real devices | PWA installs and runs at phone and desktop sizes in Chromium (Playwright, fake camera/mic) | Owner phone(s): install, sign in by phone code, chat, voice note, call, push, order; record device/OS/browser versions |
| C6 | Native clients (only if C4/C5 show the PWA call notice is not enough) | Path written (NATIVE_PATH.md): Element X Android/iOS, rebrand only | Approve; FCM project or UnifiedPush; Apple developer account + Mac with Xcode; store listings and signing keys |
| C7 | Identity provider | Keycloak realm locally (staff SSO), phone one-time code for partners | Company IdP (or production Keycloak) and SMS provider account for one-time codes |
| C8 | AI provider | Room AI summary/tasks run locally; translate only with a configured provider | Provider account/key if translation in rooms is wanted |
| C9 | Retention and privacy decisions | Settings exist in Synapse (`retention`), erase via admin API | Message/media retention period; data export/erasure procedure (OPS_REVIEW 3) |
| C10 | AGPL source offer | App is AGPL-3.0-or-later; upstream sources fetched and checked by `fetch_sources.sh` | Where the app source is offered (public mirror or download), then the Source link in Profile (OPS_REVIEW 4) |
| C11 | Dealer channel | Customer, distributor and retailer ordering tested end to end | Decide whether dealers are a separate channel with own terms (M54.S02.T001) |
| C12 | Swahili review | SW strings complete in the app and Element | Native-speaker review of SW texts |
| C13 | Business acceptance | Synthetic persona matrix and end-to-end runs | Real staff, customers and suppliers use it for an agreed pilot period and sign off |
