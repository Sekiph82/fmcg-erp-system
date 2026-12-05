# M55.S02.T001 final regression of POVU CONNECT (2026-12-05)

Every CONNECT end-to-end suite rerun on the local synthetic stack (synthetic POVU users only, temporary ERP on a disposable
PostgreSQL clone of `m54_tmpl`, never the dev DB/Redis). Logs and screenshots in this folder (`<suite>.log`, `<suite>__*.png`).

| Suite | Variant | pass/total | Result | Log |
|---|---|---|---|---|
| gate | desktop 1280x800 + phone 375x812 | 14/14 | PASS | gate.log |
| roles | partner + staff | 4/4 | PASS (test updated: partner Orders is in-app ordering since M54.S01.T002) | roles.log |
| sso | staff Keycloak sign-in | 7/7 | PASS | sso.log |
| phone | partner phone code sign-in | 7/7 | PASS | phone.log |
| backup | key backup, wrong/right recovery key | 9/9 | PASS | backup.log |
| assistant | SW partner | 6/6 | PASS | assistant.log |
| orders | in-app ordering | 13/13 | PASS | orders.log |
| draft | | 5/5 | PASS | draft.log |
| cancel | | 4/4 | PASS | cancel.log |
| tracking | | 4/4 | PASS | tracking.log |
| chain | CUSTOMER | 45/45 | PASS | chain_CUSTOMER.log |
| chain | DISTRIBUTOR | 45/45 | PASS | chain_DISTRIBUTOR.log |
| chain | RETAILER | 45/45 | PASS | chain_RETAILER.log |
| chain | CHAIN_FROM_CHAT=1 | 47/47 | PASS | chain_CHAT.log |
| push | message + call notice | 14/14 | PASS | push.log |
| calls_element | Element Call in Element Web | 6/6 | PASS | calls_element.log |
| calls_app | room call | 11/11 | PASS | calls_app_default.log |
| calls_app | CALLS_DM=1 | 12/12 | PASS | calls_app_dm.log |
| calls_app | CALLS_DESKTOP=1 | 11/11 | PASS | calls_app_desktop.log |
| media_pwa | voice note, encrypted file, PWA install | 10/10 | PASS | media_pwa.log |
| lang_sweep | staff/partner/supplier x EN/SW/TR x phone/desktop | 18/18 | PASS | lang_sweep.log |
| erp_live_check.py | | 9/9 | PASS | py_erp_live_check.log |
| erp_notice_live_check.py | | 4/4 | PASS | py_erp_notice_live_check.log |
| offers_live_check.py | | 7/7 | PASS | py_offers_live_check.log |
| supplier_live_check.py | | 9/9 | PASS | py_supplier_live_check.log |
| trip_live_check.py | | 8/8 | PASS | py_trip_live_check.log |

`*_run1*.log` / `*_run2.log` are earlier failing runs kept as evidence; each failure was a test-harness or stale-test issue, not a
product fault:
- roles: the test still looked for the portal "Open" link on the partner Orders tab, replaced by in-app ordering in M54.S01.T002.
- phone: stale button label ("Customer, distributor or supplier?" since M54.S02.T001), and the temporary ERP was started without
  the CONNECT origin in `BACKEND_CORS_ORIGINS`, so the CSRF origin check answered 403 (README already lists this setting).
- backup: the harness gave the fresh account an unnamed, unencrypted 2-person room with Juma (to find Juma in people search);
  the app correctly reuses an existing 1:1 room as the direct chat, so the message was not encrypted. The harness room is now named.
- assistant needs the fixture account language `sw`; orders needs `ERP_DIRECT=http://127.0.0.1:18054`.

## Environment

- Windows 11 (10.0.26300); Chromium 147.0.7727.15 via Playwright 1.59.1, headless, fake camera/microphone for calls and media.
- Viewports: 375x812 (gate phone, roles, phone, backup, sso, push), 390x844 (orders, assistant, draft, cancel, tracking, chain,
  calls_app, media_pwa, lang_sweep phone), 1280x800 (gate desktop), 1366x900 (desktop variants, lang_sweep desktop),
  1440x900 (chain staff screens), 1280x860 (calls_element).
- Upstream: Synapse v1.166.0, Element Web v1.12.36 (Element Call v0.29.0 inside), LiveKit v1.13.11, lk-jwt-service 0.10.0,
  Sygnal v0.17.0 (reference only). Push uses a local push-service fixture, not a real browser vendor push (see COMMISSIONING C4).
- Backend: temporary uvicorn on 18054 behind the CONNECT proxy; PostgreSQL clones of `m54_tmpl`; Redis db 7/8 on the gate Redis.

Not covered here (owner/commissioning, see `../../COMMISSIONING.md`): real phones, real push vendors, production domain/TLS,
calls at scale, native clients.
