# M58 gate — attendance via existing M42 card QR + fresh GPS (GitHub issue #3)

Date: 2026-12-05. Scope: commit 4b1d050b (M58.S01.T001) plus the single remediation batch below.

## Independent review
Verdict: PASS WITH FIXES. Items and outcome:

| # | Finding | Outcome |
|---|---------|---------|
| 1 | Voiding the only punch left the day PRESENT in HR/ESS | Fixed: a day with no punch left deletes only gate-written rows (notes `gate:`) |
| 2 | Gate overwrote HR rows written by hand (leave, half day, notes) | Fixed: only new or gate-written rows are updated |
| 3 | Timesheet fill could double hand-entered days; no daily cap | Fixed: days with non-gate lines skipped; worked minutes capped at MAX_DAILY_HOURS |
| 4 | Reader needed a broad HR role | Fixed: seeded `gate_reader` role with only `hr.attendance_scan` |
| 5 | Terminal not bound to a device/user | Limit (documented): any `hr.attendance_scan` user may pick any active reader of the company; migration 0140 is pushed and unchanged |
| 6 | One GPS fix could mint several checks | Fixed: a fix not later than the employee's last fix is refused |
| 7 | Browser could return a cached fix up to 60 s old | Fixed: attendance asks for `maximumAge: 0` |
| 8 | Reader made a new request id on every retry | Fixed: same id per scanned code until the server answers |
| 9 | Report marked today/former staff ABSENT | Fixed: ABSENT only after shift end and only for ACTIVE/ON_LEAVE employees. Weekends without a shift exception stay a limit |
| 10 | Requester's colleague could approve own exception as the employee; ADD for leavers | Fixed: approver linked to the employee refused (403); ADD for terminated/archived refused (409) |
| 11 | No UI to void a punch | Fixed: punch list with "Void punch" in Exceptions (sends a VOID exception for second-person approval) |
| 12 | Day summary used the first site's zone | Fixed: summary uses the zone of the site where the day was punched |
| 13 | Concurrent same request id could race | Fixed: transaction advisory lock per (reader, request id) |
| 14 | Overnight tail edge (punch inside 6 h tail with no shift) | Limit (documented) |
| 15 | Evidence expiry used app clock | Fixed: `expires_at` set from DB `now()` |
| 16 | Report default dates in UTC | Fixed: local dates; manual-punch `datetime-local` is the browser's zone (documented) |

## Retest (after the batch)
- DB (disposable DB from m58_tmpl, ECO_DB=1, non-superuser RLS role): 5/5 files PASS — m58 attendance gate (5 tests incl. new review-fix test), m52 authz, m52 tenancy (45), m42 business cards, m38 ESS self. See `db_results_20261205_163802.md`.
- No-DB suite: 2469 passed, 1090 skipped.
- Frontend: tsc clean; eslint 0 errors (1 pre-existing `<img>` warning); `test:i18n` 5/5; `next build` compiled.

## Owner decisions 2026-12-21 and browser re-run

- GPS-less ESS self clock-in closed (410 with the way to the gate); server-side fake-GPS signs (impossible travel, repeated
  position, exact site centre, too-good accuracy, optional site network); each reader bound to one paired device
  (`docs/ATTENDANCE_READER_IT_GUIDE.md` lists what IT needs to pair a real reader). See TASKS.md M58.S01.T002 (1/3..3/3).
- Browser re-run (persona walk, fresh DB, en/sw/tr x desktop/mobile, `coordination/milestones/M52/gate/rescore27_fix_4b139d19/`):
  flow M58-GATE 6/6 PASS: HR makes a pairing code, the reader page pairs the device, the employee sends a fresh fix, the first scan
  answer is dropped on purpose and the retry returns the same punch id, HR asks for a void and it waits for approval. a11y of the
  reader pairing form and LM-3 (paired reader, barcode input): 6/6 cells each, axe 0, contrast 0.

## Honest limits
- No physical reader, real site, or factory validation: owner/IT item when a site exists (pairing steps in the IT guide).
- GPS is supporting evidence; a web page cannot read a phone's mock-location setting, so only the server-side signs above are checked.
- GitHub issue #3 closed 2026-12-21 after the browser re-run (owner instruction "sonra issue 3 kapat. tarayici testinden sonra").
