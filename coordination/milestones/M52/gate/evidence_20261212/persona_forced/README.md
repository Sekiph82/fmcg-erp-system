# R23-18 forced persona run (2026-12-12/13)

Code SHA: `b87180e5` (first line of `forced_run_b87180e5.log`).
Command: `node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --workers 4 --force --merge-matrix --no-shots`
Stack: backend :8262 (m52_walk DB on m49-gate-pg:25432, disposable), Next :3252 (`.next-m52walk11` built at b87180e5), pdf-render :3270, SAML IdP sim :9440, e-sign sim :9450. Synthetic POVU data only.

## Forced run result

`TOTAL {"PASS":70490,"BLOCKED":3,"FAIL":1}` (558 persona/locale/viewport jobs, 93 personas).

Non-PASS cells:

| Cell | Status | Cause |
|---|---|---|
| `S.owner\|nav:marketing#studio::campaigns.approve\|desktop.en` | BLOCKED | studio campaign select still had no options when the generic reveal picked from it (list loads late under 4 workers); the approve button only renders after a campaign is picked |
| `S.cmo\|...campaigns.approve\|desktop.sw` | BLOCKED | same |
| `S.cmo\|...campaigns.approve\|desktop.tr` | BLOCKED | same |
| `S.maintenance_technician\|nav:inventory#shelf-life\|mobile.tr` | FAIL | `net::ERR_NETWORK_CHANGED` on `GET /api/v1/shelf-life/dashboard` — host network change, not app code |

DB check at triage time: the newest studio campaign (list is newest first) was `PENDING`, so no approval race.

## Fix (test harness only, `frontend/e2e/persona-matrix.mjs`)

- `ROW_OPEN["nav:marketing#studio::campaigns.approve"] = { pickFirst: "main header select" }`.
- `pickFirst` now polls up to 15 s for a real option before selecting.

No application code changed after `b87180e5`.

## Retry

`--retry` for S.owner, S.cmo, S.maintenance_technician (all locales/viewports): `TOTAL {"PASS":4}` (`retry_4_cells.log`).

## Final matrix

All persona result files: **70,494 cells PASS, 0 FAIL / BLOCKED / SKIP**.
