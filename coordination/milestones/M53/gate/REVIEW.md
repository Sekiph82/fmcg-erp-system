# M53.S02.T001 gate: independent review

Reviewer: independent Claude reviewer agent, Opus, 2026-12-04. I did not write any of the code, scripts or report I reviewed. This was a read-only review: I ran no browser scripts, services, containers or databases and opened no `connect/.local/**` file.

Candidate: `3e31e3c5` (adds gate.mjs, the backup.mjs selector fix, the test_m57 isolation fix, the report, the log and screenshots). I checked that `76bb2c27..3e31e3c5` changes only test, e2e and evidence files, so the app and backend code under test is the same as at `76bb2c27`. The working tree also has uncommitted changes that do not touch the code under test: a CRLF-only change to `connect/scripts/init.sh` and `.next-t003` entries in `frontend/tsconfig.json`.

## Scope read

- TASKS.md M53 rows: lines 4150-4172. That covers the T001, T002 and T003 task text, T002 steps 1-7, the T003 steps 6-15 and the M53.S02.T001 text.
- `GATE_REPORT.md` and `e2e_76bb2c27.log`.
- E2E scripts: `connect/app/e2e/gate.mjs`, `roles.mjs`, `sso.mjs`, `backup.mjs` and `phone.mjs`, read line by line against the app code.
- App: `connect/app/src/App.tsx`, `Login.tsx`, `matrix.ts`, `rooms.ts`, `Conversation.tsx` (status, bubble and media rendering) and `NewChat.tsx` (directory search).
- Backend:
  - `app/api/v1/endpoints/portal_self.py` (connect_otp_start and connect_otp_verify)
  - `portal.py` (change_phone)
  - `messaging.py` (_writable and status)
  - `app/services/connect_directory.py` (end_partner_sessions and _sync_room)
  - `app/core/external_auth.py` (login_guard)
  - `app/core/rate_limit.py` (client_ip)
  - `app/services/sms_sender.py`
- Tests: `backend/tests/test_m53_connect_phone_otp.py` (all 5 tests) and the list of tests in the other `test_m53_*.py` files and `test_m57_identity_bearer.py`. I also read the diff of the test_m57 fix, which is a legitimate isolation fix.
- Security posture:
  - `connect/synapse/homeserver.yaml`, `connect/proxy/Caddyfile` and `connect/docker-compose.connect.yml`
  - the jwt_config generation in `connect/scripts/init.sh`
  - the OIDC mapping in `connect/idp/connect_oidc.sh`
- SBOM: `connect/sbom/app.cdx.json`, with components and licences counted.
- Screenshots opened: `S02_gate_phone_chat.png`, `S02_gate_phone_offline.png`, `S02_gate_second_device.png`, `T002_tabs_partner.png` and `T003_phone_start.png`. I checked the git history of each cited screenshot and of `T003_erp_live.txt`.

## What checks out

- **gate.mjs, read receipt (l.63).** The check is real. `.msg.mine .msg-status` shows "Read" only when `room.hasUserReadEvent(other, eventId)` is true (Conversation.tsx:228-229). The receiver's app sends the receipt on open (Conversation.tsx:73). The room is new and the receiver posts nothing before the check, so no implicit receipt can make it pass. The screenshot shows "✓✓ Read".
- **gate.mjs, thread (l.71).** The check is real. "1 replies" is computed from `m.thread` relations on the other person's device.
- **gate.mjs, photo (l.77).** Partly real. `<img>` is rendered only after the authenticated media fetch succeeds (Conversation.tsx:31-37). It is not vacuous, but see the minor finding about the 1x1 image.
- **gate.mjs, second device (l.86) and offline banner (l.89).** Both are real. The banner appears on `SyncState.Error/Reconnecting` (App.tsx:41, 70).
- **gate.mjs, negative access (l.99, 100, 103, 104).** Status-exact checks (403) by a JWT-signed partner and a non-admin staff member. They are real, but they show generic Synapse behaviour on a room the test created, not on ERP-reconciled rooms. Isolation of ERP-reconciled rooms is covered by `test_m53_connect_deprovision.py` and `T003_erp_live.txt`, which is 9/9 with non-vacuous checks.
- **sso.mjs.** Real Keycloak password and TOTP (fresh window), the token is removed from the URL, and the display name comes from the IdP. "Forged login token" is real: `resume()` falls back to the login screen only when `m.login.token` fails (matrix.ts:206-216).
- **backup.mjs.** Real. The recovery key is created and checked, device 2 sees "cannot be read" (undecryptable) before restore, a wrong key is refused, the right key restores, and the old ciphertext then decrypts. This proves E2EE key backup and recovery in our app.
- **phone.mjs.**
  - The code is read from the dev SMS sink for the number on record only.
  - The wrong code is refused.
  - Replay of the used code returns 401, which is a real single-use proof because the correct code is replayed.
  - The ERP name is applied.
  - The backend test covers the stronger points: identical JSON for known and unknown numbers, expiry, 5-try exhaustion, the 429 lockout, shared, suspended and inactive numbers get nothing, and step-up / 409 clash / 502-no-change / session end on phone change.
- **roles.mjs.** Real for what it claims: link targets and the absence of the Alerts tab.
- **Security configuration.**
  - Synapse has no federation listener, registration is off, guest access is off, and `search_all_users: false`, so the user directory only shows people who share a room.
  - Profile requests require authentication and a shared room.
  - jwt_config uses HS256 with iss/aud pinned.
  - OIDC sets `allow_existing_users: False`.
  - The Caddy proxy returns 404 for `/_synapse/admin*`, and only the two OTP routes are proxied to the ERP.
  - The admin port is published on 127.0.0.1 only.
  - The business rooms created by the reconciler are invite-only, history is shared with members, guests are forbidden, and state_default and kick are 100.
- **SBOM.** `app.cdx.json` has 74 components: MIT 64, Apache-2.0 5, OFL-1.1 2, 0BSD 1, and 2 compound packages with no SPDX id (AGPL by README), as the report says. qrcode-generator is included.
- **Backend test count.** "16 passed, 1 skipped" matches the 17 tests in `test_m53_*` plus `test_m57_identity_bearer`.

## Findings

### [major]

1. **Number enumeration through timing and error paths.** `backend/app/api/v1/endpoints/portal_self.py:247-253`
   - For a known number, `connect_otp_start` writes to the DB, commits and awaits `send_otp_sms` inline. That is a Twilio HTTP call of up to 10 s (`sms_sender.py:36`). For an unknown number it returns at once.
   - The response time is therefore a number-enumeration oracle in production.
   - If SMS is not configured, or Twilio rejects the request, a known number gives a 500 while an unknown number gives 202 (`sms_sender.py:16-19`). That is an explicit oracle.
   - The JSON-equality test only covers dev mode, so it cannot see either problem.
   - M53.S02.T001 explicitly requires "number-enumeration prevention".
   - Fix: send the SMS after the response (background task or queue), catch and log provider errors, and keep 202 either way.

2. **OTP rate limiting is per (number, client address) only.** `backend/app/core/external_auth.py:80-81`, used at `portal_self.py:244, 265`
   - The key uses `request.client.host` directly, not the trusted-proxy-aware `rate_limit.client_ip` (`rate_limit.py:158`). No number-wide cap exists.
   - Behind the CONNECT Caddy proxy without a trusted-proxy setting, every partner shares the proxy's address. One person can then lock any partner out of phone sign-in with 5 wrong tries. That is the remote lockout the `login_guard` docstring says it prevents.
   - With correct forwarding, or by calling the ERP directly, each new address gets about 4 guesses per fresh code, because `start` resets `connect_otp_attempts` to 0 (portal_self.py:249). It also gets 5 more SMS to the victim's number.
   - Rotating addresses therefore allows unbounded SMS pumping and a cumulative guess probability of about 4×N/10^6.
   - This is relevant to "blocked OTP" and "account takeover prevention".
   - Fix: add a number-wide window on start and verify, cap codes per number per hour, and use `client_ip()`.

3. **Gate requirements not proven** (the report admits some of these; others are not mentioned):
   - **E2EE device verification:** emoji/QR cross-signing between two devices was not exercised. The report says it was not re-clicked. Recovery is proven.
   - **Partner invitation/approval:** no gate evidence and not mentioned in the report. phone.mjs signs in an already-provisioned portal user. The invite, approval and signup-request flow was not exercised.
   - **Number change/recovery with "re-verification":** change_phone (portal.py:217-253) has staff step-up, the clash refusal, session revocation and the audit note, all proven by the DB test. But the new number is never verified by a code before it becomes the sign-in number. There is no partner-side recovery flow. The gate did not exercise it in the browser.
   - **First-login contacts:** the AI/support contact is open (M54 bot). The sales-team room appears on the next reconcile pass (up to 5 min), not at first login.
   - **Notification:** only the in-app unread count. Push is M54. The unread check is also weak (minor finding 1 below).
   - **QR contact privacy:** not in the gate run. Directory privacy is covered, weakly (minor finding 2).
   - **Manual desktop/mobile app logins:** every interactive login (sso, backup, phone) ran at 375x812. No desktop-size interactive sign-in was clicked, and gate.mjs injects admin-login sessions (disclosed). There is no standalone install or launch evidence (PWA install / desktop) for this gate.
   - **Frontend:** TASKS.md:4165 says the ERP Messages read-only archive notice "is type-checked, not yet clicked in a browser; M53.S02.T001 gate covers it". The gate report neither clicks it nor reports frontend tsc, eslint or build results.
   - **Upstream tests:** `connect/sdk-smoke/smoke.mjs` was not re-run at the candidate SHA. `test_m53_sso_stepup.py` was skipped in the gate DB run.

### [minor]

1. **Unread badge check can pass vacuously.** `connect/app/e2e/gate.mjs:82`
   - `nav .badge` sums unread counts across all joined rooms of staff A, a persistent account (App.tsx:44, 63). Any leftover unread room from an earlier trial passes the check without the new message.
   - No baseline (badge absent, or count +1) is asserted.

2. **Directory privacy check can pass vacuously.** `gate.mjs:101-102`
   - The status is not checked: an error response becomes `results ?? []` and passes.
   - There is no positive control, for example staff A finding B, to prove the search works.

3. **Offline check accepts two different outcomes.** `gate.mjs:95-96`
   - "Message written offline arrives after reconnect" also passes through the manual "Tap to retry" path, and the log does not say which path was taken.

4. **Photo evidence is invisible.** `gate.mjs:74`
   - The photo is a 1×1 PNG, so the screenshots show an empty bubble (`S02_gate_second_device.png`).
   - The test also uses an unencrypted room, so encrypted media is not re-exercised at the gate. It was shown in the T002 trial.

5. **Evidence provenance.**
   - `T002_tabs_*.png` (commit 4be1bf30), `T003_phone_*.png` (fa06fdc1), `T003_connect_sso_signed_in.png` (10fa0768) and `T003_erp_live.txt` (c8a7cc2b) predate `76bb2c27`. They were not produced by the gate run, but GATE_REPORT.md lists them as gate screenshots without saying so.
   - The only gate-run evidence for roles, sso and phone is the log, which is a hand-assembled text file with no timestamps or SHA per section.
   - sso.mjs and backup.mjs print no "ALL PASS", which is consistent with their code.

6. **Wrong file name.** `GATE_REPORT.md:30` cites `connect/sources.lock`, which does not exist. The lock file is `connect/UPSTREAM.lock.json`.

7. **Weak forged-JWT probe.** `phone.mjs:128-130`
   - The forged token has no iss, aud or exp and a garbage signature, so any check rejects it.
   - A token with correct claims signed with a wrong key would prove the signature check specifically.

8. **Unknown-number browser check is UI-only.** `phone.mjs:104-105`
   - The test reads the code-step text and immediately counts log lines. The real proof is the backend JSON-equality test.

9. **Partner identity namespace collision.**
   - Partner identity is the localpart `p-<32 hex>`, both in Synapse JWT login and in the client-side `isPartner` check (App.tsx:28).
   - A Keycloak username of that form would land in the partner namespace: OIDC localpart = `preferred_username` (`connect_oidc.sh:20`).
   - Low risk because Keycloak usernames are admin-controlled.
   - Suggested fix: reserve the `p-` prefix in the realm, or set `localpart_template` with a staff prefix.

10. **Password login remains enabled.**
    - Synapse password login is still on (no `password_config` set), and the app shows a username/password form to everyone (Login.tsx:149).
    - Current SSO staff accounts have no password, so this is not a bypass today. Production should restrict password login to break-glass/service accounts so that "never a weaker bypass of privileged login" holds by configuration.

11. **Phone change is audited only in portal activity.** portal.py:249
    - It logs a portal activity note (type OTHER), not an entry in the central audit log.

## Gate requirements: proven vs not proven

| Requirement (TASKS.md:4172) | Status |
|---|---|
| Locally built upstream server/SDK, synthetic identities | Proven (pinned Synapse/js-sdk, own app built; synthetic POVU users) |
| Separate staff/customer access, negative access checks | Proven at Synapse level and by reconciler tests/live check (see minor 2) |
| DM / group / thread / media / receipt | Proven (DM via backup.mjs, two-member named room, thread, plain media, receipt); 3+ member group not in gate run |
| Notification | Partly (in-app unread only, check weak); push open (M54) |
| Multi-device / reconnect | Proven (second device; offline banner + delivery, see minor 3) |
| E2EE recovery | Proven (backup.mjs) |
| E2EE device verification | **Not proven** |
| Manual desktop/mobile app logins; standalone launch independent of ERP | Partly (mobile-size interactive logins only; no desktop-size or install evidence) |
| Customer OTP signup/login via local SMS sink | Login proven; **signup / partner invitation/approval not proven** |
| Staff SSO/MFA | Proven (sso.mjs, real TOTP) |
| Number change/recovery | Partly (DB test: step-up, clash, revoke, audit); **no new-number re-verification, no recovery flow, not in browser** |
| Blocked/expired/replayed OTP | Proven by DB tests + browser replay; **rate-limit design weak (major 2)** |
| Account takeover / number-enumeration prevention | **Not sufficient (major 1, 2)** |
| QR/contact lookup privacy | Directory proven (weakly); QR not in gate |
| First-login contacts | **Not proven** (AI contact open; sales room on next pass) |
| Role-specific navigation | Proven (roles.mjs) |
| Licence/SBOM | Proven |
| Backend/DB tests | Proven (16 + 1 skipped; no-DB 2422) |
| Frontend tests / ERP Messages archive click | **Not proven** |
| Upstream tests (sdk-smoke) at candidate SHA | Not re-run |
| No fake implementation | No fakes found in the exercised paths; checks are real apart from the weak ones listed |

## Verdict

**PASS-WITH-OPEN-ITEMS.** M53.S02.T001 stays `[ ]`.

The browser evidence that exists is mostly sound. Receipt, thread, media fetch, second device, offline, SSO+TOTP, key-backup recovery, OTP single use, role tabs and Synapse-level negative access are real assertions, and the gate code is unchanged from `76bb2c27`. I found no fake implementation.

Several requirements written into the gate task are not proven:
- device verification
- partner invitation/approval
- number re-verification/recovery
- first-login contacts
- push notification
- desktop-size login and install evidence
- the ERP Messages archive click
- frontend checks

Two security defects in the OTP path (majors 1 and 2) should be fixed and re-tested before the gate can be marked `[x]`. The minor test weaknesses (unread baseline, directory status / positive control, evidence provenance, file name) should be tightened in the same rerun.
