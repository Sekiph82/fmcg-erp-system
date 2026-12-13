# M52 walk — parallel-cell (concurrency) fixes, 2026-12-14

Full persona walk (actions + a11y, all personas x desktop/mobile x en/sw/tr) run with
parallel workers. Failures that came from cells sharing state were traced to their
root cause and fixed in the harness or the provider simulators. No product code changed.
Home paths in the logs are replaced with `<home>`.

## Runs

| Log | Scope | Result |
|---|---|---|
| full4_actions.log / full4_a11y.log | full walk, before the fixes | 1236 PASS / 6 FAIL; 1276 PASS / 2 FAIL |
| tri13_actions.log / tri13_a11y.log | failed flows + neighbours, 3 workers | 342 PASS / 1 FAIL (FI-2b 409); 198 PASS |
| tri14_actions.log | FI-2a/b/c, CRM-5t, MK-2, AI-3 | 343 PASS / 0 FAIL |
| full5_actions.log / full5_a11y.log | full walk with the fixes | 1240 PASS / 2 FAIL; 1277 PASS / 1 FAIL |
| tri15_actions.log / tri15_a11y.log | CRM-5t, CRM-5, VO-DT; a11y SV-3, CRM-5t, VO-DT | 353 PASS / 2 FAIL (CRM-5 overwrite); 216 PASS |
| tri16_actions.log | CRM-5t, CRM-5, VO-DT after the crm-bulk lock | 355 PASS / 0 FAIL |
| gate17_actions.log / gate17_a11y.log | same flows re-run into the gate dir (merge) | gate after merge: actions 1242 PASS, a11y 1278 PASS, 0 FAIL (10 DELEGATED each, unchanged) |
| simtests_db.log | DB tests for the touched simulators (disposable DBs) | 7 files PASS |
| llm_sim_nodb.txt | no-DB LLM simulator tests | 33 passed |

## Root causes and fixes

| Cell | Cause | Fix |
|---|---|---|
| DI-4 / DI-5 / WA-1 | one global `gsc_bulk_rows` knob on the SEO simulator, reset by a parallel cell | simulator keys bulk rows by start date (`gsc_bulk_by_start`); each flow uses its own date |
| VO-EC | VO-ER force-ticked every envelope on the e-sign simulator, so another cell's envelope was already completed | tick takes `only=<quote number>`; VO-ER ticks only its own envelope |
| AI-1p / AI-4b / CMS-2 | one sticky LLM simulator reply, overwritten by a parallel cell | keyed replies: the simulator answers with the newest reply whose marker (`M52 {u}`) is in the request |
| FI-2a/b/c | shared seeded invoice; Flutterwave webhook answered 409 inside the 5 s re-query gap (by design) | cross-worker lock `fi2-invoice`; harness retries a 409 webhook for 20 s like the real provider |
| CRM-5t | the bulk-edit Territory select is drawn only after its list loads; until then the harness matched the row checkbox "Select M52 … Territory Duka" | the `select` step waits for a real `<select>` element |
| CRM-5 / CRM-5t | both edit every listed lead; a parallel cell overwrote the value before readback | cross-worker lock `crm-bulk` |
| VO-DT | approving a SALES_INVOICE/en template retires the one approved before it (by design) | cross-worker lock `dt-approve` |
| AI-3, MK-2, SV-3 (a11y) | chat reply timeout under full parallel load | passed on rerun (tri13/tri14/tri15) |
