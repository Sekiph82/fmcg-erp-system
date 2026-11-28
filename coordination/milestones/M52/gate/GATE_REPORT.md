# M52 gate: Enterprise engineering, multi-company tenancy, all-persona acceptance (2026-11-28)

## Candidate
- **Backend gate.** Candidate `013f9d7`, after the R1–R9 remediation batch, plus test-only fixes `ee056e2` (tenancy test fixtures, SQL allow-list). The first run was on `23f8c00`; its evidence is kept as `run1_*`.
- **Persona gate.** Run on the code after `0acefc4`: the persona remediation batch, the TOTP-hardening fix `67c8831`, and the driver fixes `955918b`.
- **Environment.**
  - Disposable `postgres:16-alpine` (`m49-gate-pg`) with template `m52_tmpl` (empty → head 20261202_0091 plus synthetic POVU seed).
  - A clean Python venv built from `backend/requirements.txt` (fastapi 0.165, cryptography 50, multipart 0.0.34).
  - Local Mailpit, Mosquitto, ClamAV and Redis.
  - Providers: simulators only.
  - The app ran as the non-superuser role `erp_app`, so RLS was enforced.
  - The owner's dev DB was never used.

## 1. Migrations (`01_migrations.txt`)
- Empty → 0091 creates 975 FORCE-RLS tables.
- Seeded 0081 → head → 0087 → head, twice: customer, product and user counts stay the same.
- No `company_id` is left NULL.

## 2. Backend
- **No-DB suite** (`02_backend_suite_nodb.txt`): 2130 passed and 1 failed in run 2. The failure was the SQL guard flagging the reviewed revoke helper; it was allow-listed and the file rerun passes. Combined: **0 failed**.
- **Full DB-gated suite** (`02_db_tests_full.txt`, `02_db_tests_full_report.md`): **278/279** in run 2. The one failing file, `test_m52_s01_t017_tenancy_db`, had two fixture bugs: the superuser lacked a privileged-2FA row, and the grant count was wrong. It was fixed and rerun: **1/1 PASS** (`02_db_tests_rerun_t018_fixes.md`). Combined: **279/279**.
- Run 1 on `23f8c00` (`run1_*`): 278/279. The failure was a marketing-studio fixture problem, fixed in R9.

## 3. Frontend (`03_frontend.txt`)
- tsc exit 0.
- eslint: 0 errors.
- i18n: missing 0.
- Option scanner: `[]`.
- test:i18n: 5/5.
- next build: exit 0.

## 4. Production image (`05_docker_image.txt`)
- `Dockerfile.prod` builds.
- ffmpeg 7.1 and espeak-ng 1.52 are present; this corrects an earlier claim in M51.
- The prod compose file is valid; it requires `APP_DB_PASSWORD`, a fail-fast secret.
- The image was removed after the check.

## 5. Independent review (Opus)
- **Partial reviews:** 3e456a1, d35cea4, a72aa07 and b67522e. Every finding was fixed, including two tenancy REJECT rounds.
- **Final whole-milestone review** (`04_final_review.md`, range e4c2097..23f8c00): **ACCEPT_WITH_FIXES**, with no High findings.
- **Remediation T018:** M1–M3 and L1–L4 were fixed in `013f9d7`, together with the weak tests.

## 6. Persona and matrix acceptance
- **Inventory and matrix:** 91 personas (42 staff and 49 external/field/public), each a separate synthetic login. The matrix covers desktop and mobile in EN/SW/TR.
- **Real Chromium driver:** real login with 2FA. ALLOW rows open the screen and run a safe button sweep in EN; DENY rows are checked by direct URL. Public token flows, SAML and impersonation are also covered.
- **Final totals** (`10_persona_summary.json`, `results/`; screenshots are not in git):

  | Status | Cells | Share |
  |---|---|---|
  | PASS | 55,275 | 89.4% |
  | FAIL | 69 | 0.11% |
  | BLOCKED | 6,049 | 9.8% |
  | ACTION_VISIBLE_ONLY | 449 | |
  | **Total** | **61,842** | |

- **Public flows:** 60/60 PASS. These are CMS, lead form, booking, survey, chat, signed media, visitor e-mail verification and SAML, in 3 locales on desktop and mobile.
- **Personas:** 70 of 91 have zero FAIL.
- **Social, ads and audience matrix** (T046): 1868/1872 PASS, 4 BLOCKED by design.
- **App defects the persona runs found and fixed:**
  - concurrent login deadlock;
  - empty workspaces;
  - tabs shown while their content was refused;
  - 328 unguarded sub-pages;
  - VIEWER company-role writes;
  - CRM workspace hiding the marketing calendar;
  - repeated conflict warnings;
  - nested page guards on 12 marketing pages;
  - 403s on screens a role was allowed to open;
  - exact report guards;
  - a 2FA 500 on short secrets;
  - untranslated 2FA screens.
- **Remaining 69 FAIL cells, classified:**
  - **32 "Futa" visible without the right (Swahili only).** The same rows PASS in EN and TR. "Futa" is the Swahili text of several labels (Delete/Clear), so the driver matched the wrong control. These cells come from personas not rerun after the driver fix. **Not an app defect.**
  - **18 "BOM not found" on `/bom/[id]`.** The seeded BOM sits in the platform company and is hidden by RLS from personas in POVU-KE. This is a **seed placement** issue, and the app's isolation is correct. Same class as the field/portal seed fix.
  - **About 14 "route rendered for a DENY row" / "empty main region"** (P16, P17, hr_manager, logistics_officer, quality_officer, ecommerce_manager, sales_order_desk, warehouse_picker). These are stale results from the first full run, not rerun after the driver fixes for late guard resolution and locale-aware denial.
  - **3 CRM campaigns 403** (digital_marketing_manager). Stale: the tab is now hidden for marketing-only roles.
  - **2 `trade-spend/%5Bid%5D` network errors** (owner, the visits detail page). The frontend called a URL containing the literal `[id]`. This is a **real minor frontend defect, open.**
- **BLOCKED cells** (6,049) are listed by reason in `07_persona_remediation.md`:
  - about 2,200: no label or data-testid next to the guard;
  - about 2,100: DENY action rows with no ALLOW sighting;
  - 114: need seeded stop/trip data and a manual submit;
  - the rest: labels not found on screen.

  These are coverage limits of the automated driver, not failures.

## 7. Process notes (honest)
- About 7 hours were lost on two persona runs that were invalid:
  - The test seed put roles in the wrong company, and the test TOTP secret was too short for the new pyotp.
  - A TOTP queue in the driver, added without testing, expired the pending 2FA sessions.
- Both were found late because the runs were not checked part-way. Rule adopted: health-check each group early, and abort when it is broken.

## 8. Quality scoring (T014): NOT COMPLETE
T014 (independent final HubSpot comparison and category scoring per `M48/QUALITY_RUBRIC.md`) has not been run, so no scores are claimed. Known inputs that will hold scores down:
- **Category 20 (security / reliability / performance):** p95 latency budgets are **not met** under load on this shared 16-thread host (M52.S01.T001 RESULTS.md). 2 and 4 workers plateau at 22–23 req/s.
- **Residual persona cells** (above) and BLOCKED driver coverage.

## Result
- **Backend, migration, frontend, image and independent-review gates: PASS** after remediation.
- **Persona gate:** 89.4% PASS. 69 FAIL remain: 1 real minor defect, the rest seed or stale-driver classes.
- **M52 is NOT marked DONE.** T014 quality scoring, the remaining persona cells and the BOM seed placement stay open (see TASKS.md).
