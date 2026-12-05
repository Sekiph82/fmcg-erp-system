# M55 gate: POVU CONNECT final local acceptance (M55.S02.T001), 2026-12-05

Result: **local software acceptance PASS**; production and real-device acceptance remain owner commissioning (COMMISSIONING.md),
so M55 is not marked [x].

## Evidence (`evidence/final/`)

- `SUMMARY.md`: 26 end-to-end rows, all PASS, on the running stack (POVU CONNECT app, Synapse, Element Web/Call, LiveKit,
  temporary ERP). Covers standalone app + PWA install, staff SSO, partner/supplier phone code sign-in, role navigation, chat,
  voice notes, encrypted files, 1:1 and group voice/video with two clients (phone and desktop), network drop and blocked
  camera/microphone, push for messages and calls, POVU Assistant (SW), customer/distributor/retailer ordering through ERP approval,
  dispatch and tracking, order drafts/cancel, supplier, trip and offer flows, key backup and recovery, EN/SW/TR sweep.
- `restart_synapse.log`: Synapse restarted (back in ~4 s); push 14/14 and key backup 9/9 rerun afterwards, all PASS.
- `db_connect_tests.log`: all CONNECT DB tests (25) on a disposable DB: outbox idempotency (notice id = Matrix txn id, retry
  for 24 h), assistant worker replay answered once (position row `FOR UPDATE SKIP LOCKED`), offboarding, push gateway, approvals.
- `nodb_suite.log`: full backend no-DB regression 2427 passed, 1025 skipped.
- E2EE isolation: direct chats are created encrypted; a second device cannot read history before the recovery key (backup suite);
  push carries no message content (`include_content: false`, generic text from the gateway).
- Persona matrix (`PERSONA_MATRIX.md`): 42 staff roles + 49 external/field/public personas, each rule tied to its deciding code
  and test. The sweep and suites drive one representative per login class (staff, partner, supplier, field) in the real UI;
  per-role permission differences are proven by the ERP's own DB tests named in the matrix.

## Defects found and fixed in this gate

Test harness only (product unchanged): stale partner Orders check (roles.mjs), stale phone button label (phone.mjs, README),
CONNECT origin missing from the temporary ERP's CORS list, and an unnamed harness room that the app correctly took as the
existing direct chat (backup). See SUMMARY.md.

## Technology acceptance

- Client set: one branded PWA (`connect/app`) on matrix-js-sdk, with Element Call (inside the pinned Element Web image) for
  voice/video, plus Element Web itself for power users. Same ERP identity (`p-`/`s-` accounts and staff SSO), same Matrix rooms,
  same ERP order API and the same push gateway for every client.
- Why PWA: every required function (chat, E2EE, media, calls, push, ordering, tracking, EN/SW/TR, phone and desktop) works in the
  PWA on Chromium; one code base, no store signing or per-platform builds. Native Element X is kept as the fallback path
  (NATIVE_PATH.md) only if real-phone tests (COMMISSIONING C4/C5) show the PWA call notice is not enough with the app closed.
- Versions: Synapse v1.166.0, Element Web v1.12.36, Element Call v0.29.0, LiveKit v1.13.11, lk-jwt-service 0.10.0; Chromium
  147.0.7727.15 (Playwright 1.59.1) on Windows 11 10.0.26300; phone checks are viewports (375x812, 390x844), not physical phones;
  push uses a local push-service fixture, not a browser vendor.

## Not proven here (owner, BLOCKED)

Physical phones (Android/iOS) and real browser vendor push with the app closed; production domain/TLS/hosting and calls at
scale; native clients and store accounts; company IdP and SMS provider; retention period, AGPL source location, media quota,
staging restore drill; dealer channel decision; Swahili native review; real business pilot. All in COMMISSIONING.md C1–C13.
