# M53.S02.T001 consolidated gate: POVU CONNECT (2026-12-04)

Candidate: main at the commit that adds this report (code under test unchanged since `76bb2c27`; this commit adds only the gate script, a test-isolation fix and evidence).
Stack (local, synthetic POVU identities only, PROVIDER_EGRESS=local): Synapse v1.166.0, Element Web v1.12.36 (at `/element/`), Postgres 16, Caddy 2.8 proxy on
`localhost:8448`, Keycloak 26.8.2 realm `povu` on `localhost:8180`; our app `connect/app` (matrix-js-sdk 45.2.0, built with `npm run build` from this commit).
ERP for phone sign-in: a temporary uvicorn on a disposable PostgreSQL copied from `m52_tmpl` (dropped afterwards). Synapse admin API reached only on 127.0.0.1:8449.

## Browser runs (Chromium, real app at http://localhost:8448/), log `e2e_76bb2c27.log`

| Script | What it clicks | Result |
|---|---|---|
| `connect/app/e2e/gate.mjs` | Two people on two browsers (desktop 1280 and phone 375): invitation accept, message, read receipt, thread reply, photo, unread badge, second device of the same person, offline banner and message written offline delivered after reconnect; negative access for a phone-signed-in partner (join / read a staff room, find staff in people search, admin API), non-admin staff on the admin API, admin API through the public proxy | 14/14 PASS |
| `connect/app/e2e/roles.mjs` | Partner vs staff tabs (Orders -> partner portal / ERP sales orders, Alerts only for staff) | 4/4 PASS |
| `connect/app/e2e/sso.mjs` | Staff sign-in through the POVU identity provider with password + TOTP, name from the IdP, sign-out, forged login token refused | 7/7 PASS |
| `connect/app/e2e/backup.mjs` | Password sign-in, private (end-to-end encrypted) message, key backup on, recovery key shown once, second device cannot read until the key is entered, wrong key refused, right key restores and the old message is readable | 9/9 PASS (fresh synthetic account `trial-gate-…`, deactivated afterwards) |
| `connect/app/e2e/phone.mjs` | Customer/distributor phone sign-in: unknown number same answer and no SMS, code to the number on record (local SMS sink), wrong code refused, signed in, account named from the ERP record, code not replayable, forged JWT refused | 7/7 PASS |

The first backup attempts in the log failed because the script was stale (the sign-in screen now has three "Sign in" buttons; selector made exact) and the old trial
account already had backup on (the script now takes a fresh account via `BACKUP_USER`); both are test fixes, not product defects.

Screenshots: `coordination/milestones/M53/evidence/S02_gate_phone_chat.png`, `S02_gate_phone_offline.png`, `S02_gate_second_device.png`, `T002_tabs_{partner,staff}.png`,
`T002_app_backup_{locked,restored}.png`, `T003_phone_*.png`, `T003_connect_sso_signed_in.png`. Live ERP -> CONNECT reconcilers: `T003_erp_live.txt` (9/9).

## Backend

- DB-gated on a disposable PG (m52_tmpl + alembic head 20261230_0121): `test_m53_*.py` + `test_m57_identity_bearer.py` 16 passed, 1 skipped (`test_m53_sso_stepup.py` needs its own flag).
  Defect found and fixed (test isolation, not product): `test_m57_identity_bearer.py` assumed a single-company database; after other tests created companies its users
  had no company access (403 `no_company_access`). The test now grants its users explicit access to the oldest company.
- No-DB suite: 2422 passed (after the last backend change, 13601ae9).

## Licence / SBOM

`npm sbom` of `connect/app` today: 74 components, identical name/version set to `connect/sbom/app.cdx.json`. Licences: MIT 64, Apache-2.0 5, OFL-1.1 2 (fonts), 0BSD 1;
`@vector-im/compound-web` and `compound-design-tokens` declare "SEE LICENSE IN README" = AGPL-3.0 (or Element commercial), compatible with our AGPL-3.0-or-later app.
Upstream images pinned by digest in `connect/UPSTREAM.lock.json` (T001).

## Not covered / open (honest)

- Device verification between two devices by emoji/QR (cross-signing) is not in our app; it is done in Element at `/element/` and was not re-clicked in this gate.
  Recovery (key backup) is covered above.
- "Notification" here is the in-app unread count; push notifications to a closed app are M54.S01.T001.
- Calls: M55. QR scan with a real phone camera and native Swahili review: owner-dependent (BLOCKED).
- M53.S01.T003 still has the AI/support contact on first login open (needs the M54.S01.T003 bot); M53.S01.T002 is [P] for the items above.
- Sessions in `gate.mjs` are made with the Synapse admin login (the interactive sign-ins are proven by sso/backup/phone).

Independent review: see `REVIEW.md` in this folder.

## Review fixes (after REVIEW.md, same day)

- [major 1] Phone sign-in start no longer reveals registration through timing or errors: the SMS is sent after the response (FastAPI background task),
  a provider failure is only logged; the answer is the same 202 for known and unknown numbers.
- [major 2] `login_guard` (shared by portal, supplier and CONNECT sign-ins) now uses the proxy-aware `rate_limit.client_ip` (X-Forwarded-For only from
  TRUSTED_PROXIES), so partners behind the CONNECT proxy no longer share one lockout; plus a per-number cap on codes from any address
  (`connect-otp-number:<e164>`, the login limiter's 5 per 10 minutes then 30 minutes), counted for unknown numbers too so a 429 says nothing either.
  At most 5 codes x 5 tries per number per window.
- Tests: `test_m53_connect_phone_otp.py::test_sms_failure_and_code_caps_reveal_nothing` (SMS down -> identical 202; rotating addresses -> 429 per number,
  known and unknown alike); M53 + identity DB tests 17 passed, distributor and supplier portal DB tests 6 + 1 passed, no-DB suite 2422 passed.
- Minor items from the review stay listed there (unread-badge and directory checks without positive controls, 1x1 test photo, password login still
  enabled in Synapse, phone change audited as a portal activity only); they do not change the verdict.

Verdict after fixes: PASS-WITH-OPEN-ITEMS (REVIEW.md). M53.S02.T001 stays open until the open requirements above are met.
