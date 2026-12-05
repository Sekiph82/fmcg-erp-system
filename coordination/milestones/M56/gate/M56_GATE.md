# M56 consolidated gate (M56.S07.T001), 2026-12-05

Candidate SHA (frozen for the full run): `8052994d` (M56.S06.T002). Remediation is the single batch committed with this record; the retest ran on that working tree.
All data synthetic POVU; all providers are simulators (PROVIDER_EGRESS=local, eTIMS simulation). Disposable PostgreSQL template `m56_tmpl` (m52_tmpl upgraded to head 20261231_0139) on the gate container m49-gate-pg; never the dev DB/Redis.

## 1. Full checks on the frozen SHA

| Check | Result | Evidence |
|---|---|---|
| Full DB run (every DB test file, one fresh DB each) | 357 files: PASS 355, FAIL 1, SKIP 1 | `db_results/db_results_20261205_143804.md` |
| - FAIL | `test_m52_s01_t017_tenancy_db.py::populated_0087`: real M56 defect. Migration 0134 (S03.T001 receipt OCR) added `ck_receipt_ocr_review_status` without `IF EXISTS` guard, so stamp-back + upgrade failed. Earlier S05/S06 evidence wrongly called this "pre-existing"; corrected in TASKS.md. | fixed in remediation |
| - SKIP | `test_m57_load_optimizer` needs `LOAD_OPTIMIZER_TEST_URL` and a running optimizer service (M57, not M56) | n/a |
| No-DB suite | 2469 passed, 1085 skipped, 0 failed | scratch run, numbers recorded here |
| Frontend tsc / eslint / build | rc 0 / 0 errors (70 pre-existing warnings) / rc 0 | |
| i18n catalogue check | 5/5 | |
| Migration round trip (0129 -> head -> stamp 0129 -> head) | all rc 0, ends at 20261231_0139 | |
| Uptime Kuma compose lint (`--profile monitoring config -q`, synthetic env) | rc 0, service `uptime-kuma` present; heartbeat endpoint covered by `test_m56_job_heartbeats_db` (PASS) | |
| voice-agent fake session (`voice-agent/tests`, text mode, fake ERP) | 5/5 | |

## 2. Playwright click-through (real login, temp ERP + next dev, simulators)

First pass 34/38 (`clicks/m56_clicks.log`, screenshots `clicks/m56_gate_*.png`). FAILs, all application defects:
1. Designer page errors: built-in table schemas had no `tableStyles` (pdfme `borderColor` TypeError); fonts passed as relative URL strings reached fontkit as text ("Unknown font format").
2. POS: after closing the register the Sessions tab still showed OPEN (close mutation invalidated only `pos-session`).
3. OCR review page `/dashboard/expenses/receipt-ocr` unreachable: middleware prefix-redirected it to HR > Expenses (also the "Scan Receipt" link). Backend OCR flow passed through the API (marked `[API]`, not UI evidence).

Simulator-only: comment-to-DM (Meta simulator, no webhook driven, empty log), text-back (no SMS sent), eTIMS QR (simulation URL), voice (no LiveKit server).

## 3. Licence / SBOM review

No AGPL/GPL or footer-clause code inside M56. Reused parts carry attribution: voice-agent `NOTICE` (LiveKit Agents, Apache-2.0), CampaignCue MIT text in the social automation docstring, ai-native-callcenter (Apache-2.0) attribution headers on ported designs (no code copied), pdfme (MIT) pinned. `docs/DEPENDENCIES_SBOM.md` corrected: `@pdfme/ui` 6.2.8 marked installed (frontend); PaddleOCR marked activation-only / not installed (default engine rapidocr + onnxruntime). FreeSWITCH `mod_audio_stream` not used (relicensed AGPL).

## 4. Independent review

Verdict: **PASS WITH FIXES**. Fixed in the remediation batch:
- POS server-side pricing and tax (client price/tax no longer trusted; below-list price becomes a discount under the override rule; unknown product 422).
- Single cash tender stores the amount handed (change no longer subtracted twice).
- M-Pesa tender must come from a POS-register payment.
- Return refuses duplicate line ids.
- Z report needs second-person approval when the cashier recorded own drops/payouts.
- eTIMS submit locks the sale row (no double submit).
- Voice campaigns: dial timeout ends the attempt (no blind redial), stuck DIALING/ANSWERED attempts swept after 10 min.
- Social automation: row lock on approve/edit, bad provider JSON handled, lead creation isolated in a savepoint and logged (`logger` defined, found by lint in this gate).
- SMS sender: read/write timeout is not retried (avoids duplicate texts).
- Migration 0134 re-runnable.

Not fixed (documented limits): receipt endpoints keep cashier access (adding `sales.view` would block cashiers); STOP keyword phone-format normalisation.

## 5. Remediation retest

- Affected DB files (m56_*, tenancy, m07 o2c, m39 screens, m49_*, m50_*): 40/40 PASS (`db_results/db_results_20261205_151630.md`); tenancy 45/45.
- After click-through fixes: document templates 6/6, POS completion 7/7, POS cash-up 5/5, social DM 7/7; frontend tsc rc 0, eslint 0 errors on touched files.
- No-DB 2469 passed; i18n 5/5; migration round trip rc 0.
- Click-through retest of the 4 FAIL checks: see section 6. Frontend build rc 0.

## 6. Click-through retest

All 4 FAIL checks re-run after the fixes: **11/11 PASS** (`clicks/m56_clicks.log`, section "RETEST after remediation 2026-12-05T12:32:09Z"; screenshots `clicks/m56_gate_retest_{templates,pos,ocr}.png`): sales_invoice and pos_receipt designers load with zero page errors and preview 200; Sessions tab shows CLOSED right after close without reload; `/dashboard/expenses/receipt-ocr` opens, UI upload -> draft (201), edit + save -> REVIEWED, HR > Expenses "Scan Receipt" link reaches it. Frontend build after the fixes rc 0.

Verdict: **M56 gate PASS** (software, simulators). Remaining limits: section 4 "not fixed" items and section 7 activation-only items.

## 7. Activation-only (commissioning register)

Owner/real-world activation, not provable here: LiveKit server + SIP trunk (M55.S01.T001) for voice agent and campaigns; Twilio / Africa's Talking SMS accounts; Meta Instagram app review + page tokens; KRA eTIMS live credentials; PaddleOCR engine (optional, heavier); Uptime Kuma deployment on the server (profile `monitoring`) and its notification channels.
