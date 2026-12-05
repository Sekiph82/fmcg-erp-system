# M54 consolidated gate (M54.S02.T001) — report

Date: 2026-12-05. Code SHA under test: `de737128` (main). Verdict: **PARTIAL — not PASS.** The order chain, events, push, assistant worker and
review fixes pass with evidence; the gate's full scope (approver/discount approval, supplier and dealer accounts, chat → order draft, marketing
segmentation, quality/batch/maintenance flows) is not covered, so M54.S02.T001 stays open.

Everything ran locally: disposable PostgreSQL databases cloned from `m54_tmpl` on the gate server, a temporary ERP (with its workers) behind the
local CONNECT proxy, the local Synapse homeserver, `PROVIDER_EGRESS=local`, synthetic POVU accounts and data only. No dev database, no paid or
real-world provider call.

## 1. End-to-end order chain (real stack)

`connect/app/e2e/chain.mjs` + `chain_fixture.py`: partner order in the POVU CONNECT app (ERP server quote) → staff confirm / allocate / pick /
dispatch → delivery trip for a driver login → driver start, POD with signature + GPS → invoice on delivery → trip finish. At every step the
partner's order detail shows the stage and the ERP connector's notices arrive in the partner's business room with an `?order=<id>` link; another
shop's partner gets 404. After the run the fixture inspects the database (order, shipment, invoice, POD, stock issued, every outbox row sent,
partner and staff trail).

| Run | Size | Result | Evidence (`coordination/milestones/M54/evidence/`) |
|---|---|---|---|
| CUSTOMER | phone 390×844 | 45/45 PASS | `S02_gate_chain_e2e.log`, `S02_gate_chain_*.png` |
| DISTRIBUTOR (own price list 120 vs list 150) | phone | 45/45 PASS | `S02_gate_chain_distributor_*` |
| RETAILER (retail shop) | phone | 45/45 PASS | `S02_gate_chain_retailer_*` |
| CUSTOMER | desktop 1366×900 | 36/36 PASS (run before the DB checks were added) | `S02_gate_chain_desktop_*` |
| CUSTOMER, staff on the real ERP screens (login, Confirm, Allocate Stock, Create Shipment) | desktop ERP + phone CONNECT | 45/45 PASS | `S02_gate_chain_staff_ui_e2e.log`, `S02_gate_erp_staff_{confirmed,shipment}.png` |
| Partner cancel of an unconfirmed order | phone | 4/4 PASS (ERP answer stubbed) | `S02_connect_cancel_e2e.log`, `S02_connect_cancel.png` |

Earlier task evidence reused by the gate: `T001_*` (notices, phone push), `T002_*` (ordering, order detail), `T003_*` (assistant 6/6),
`T004_*` (trip rooms, delivery progress).

## 2. Automated tests

- ECO_DB set (36 files that the harness skips): 35 passed, 1 skipped (`test_m57_load_optimizer.py`, not M54).
- Full DB harness (`run_all_db_tests.py --template m54_tmpl`, one disposable DB per file): see section 6.
- No-DB suite: 2425 passed / 1018 skipped / 0 failed.
- M54 own DB tests: `test_m54_partner_events_db.py` (duplicate, missed → reconciler, two workers SKIP LOCKED, out-of-order, stuck queued row),
  `test_m54_connect_orders_db.py` (stale price, cancel denials/idempotence/409, activity log), `test_m54_connect_assistant_db.py` (replay,
  second worker, failing message skipped, handoff, staff reply), notices, push gateway; `tests/test_after_commit_savepoint.py` (no DB).
- Frontend `tsc`, CONNECT app build, Caddy config validation: green.

## 3. Defects found by the gate and fixed

| Defect | Fix | Commit |
|---|---|---|
| After-commit side effects fired on savepoint release: the invoice-issued notice was built before the invoice was committed | partner events, web push and poster cleanup wait for the real commit | `d2448493` |
| Partners could not withdraw an unconfirmed order | `POST /portal-self/orders/{id}/cancel` + app button (EN/SW/TR) | `b504f020` |
| Partner cancel not in the trail | written to the portal activity log | `3f7db47a` |

## 4. Independent review (commit `de737128`)

| Finding | Disposition |
|---|---|
| A message that fails inside the ERP stalled the assistant worker and repeated side effects | fixed: logged and skipped, position moves on (test) |
| Partner cancel raced with staff confirmation | fixed: order row locked `FOR UPDATE` and re-read before the status check |
| Outbox rows left `queued` by a worker that died mid-send were never retried | fixed: reconciler also takes queued rows older than 5 min (test) |
| Rolled-back savepoint dropped the outer transaction's pending events (review claimed phantom events; probe showed the opposite) | fixed: entries tagged with their transaction, only the rolled-back one's dropped (tests) |
| Event lost if the process dies between business commit and outbox insert | known limitation (after-commit hook, not a transactional outbox) |
| Room lookup `limit(1)` without `order_by`; `ensure_room` / `m.direct` concurrency may leave an orphan room | known limitation, low severity |
| Push `/register` overwrites on the same endpoint | accepted: the endpoint is a capability URL |

## 5. Not covered — why the gate is not PASS

- **DEALER account:** BLOCKED on the owner decision recorded under M54.S01.T002 (the ERP has no dealer account type).
- **Live driver map:** BLOCKED, owner decision (M54.S01.T004).
- **Supplier and approver accounts:** no supplier order flow in CONNECT; no discount/approval step was exercised in the chain.
- **Chat → order draft by the AI:** M54.S01.T003 open item (the chat "New order" action opens the ordering flow; no AI-prepared draft).
- **Marketing segmentation, consented promotions, quiet hours, opt-out:** M54.S01.T003 open items.
- **Quality / batch / maintenance / approval events in CONNECT:** reach people only through mirrored in-app notifications (M54.S01.T001 status).
- **Sales MOQ:** not applicable as built (products have no minimum order quantity). Stock and credit are checked at the staff steps, not at
  partner submit.
- **Picking, dispatch, trip and driver screens:** API-driven in this chain; clicked in the M52 persona flows.

## 6. Full DB regression

`run_all_db_tests.py --template m54_tmpl` (306 files, one disposable DB each), started on `d2448493`+ and finished 2026-12-05:
301 PASS, 4 SERVICE_REQUIRED (MQTT, SMTP ×2, ClamAV: no such local service on the gate server), 1 FAIL:
`test_m52_fk_indexes_after_tenancy.py` — `supplier_item_price_revisions.price_id` (M57.S01.T014 table) had no leading index after the
tenancy re-keying of `uq_sip_revision_no`. Fixed by migration `20261231_0127` (+ model `index=True`); the file passes on the updated
template. Files touched by the later review fixes (`test_m37_s03_t001_web_push_db.py`, `test_m39_invoicing_db.py`) and the CRM chat /
ticket files / tenancy files touched by the assistant work were rerun on the final code (see TASKS.md M54.S01.T003 step 3).

## 7. Follow-up 2026-12-05 — section 5 gaps closed (verdict: every feasible cell PASS; gate stays open only for owner-blocked cells)

| Gap (section 5) | Now | Evidence |
|---|---|---|
| Approver | M41 discount approval reaches the approver (not the rep) in CONNECT, rep cannot decide, approval notice back to the rep | `backend/tests/test_m54_connect_approver_db.py` (TASKS M54.S02.T001 step 9) |
| Supplier account | phone sign-in `@s-<id>`, supplier business room with procurement staff, PO notices, suspension offboarding; live 9/9 on the real Synapse | `S02_supplier_live.txt` (steps 10-12) |
| Quality / batch / maintenance | QC fail, lot hold/quarantine/reject, active recall -> quality approvers; new breakdown -> maintenance editors; bell + push + CONNECT | `backend/tests/test_m54_ops_alerts_db.py` (step 13) |
| Chat -> order draft by the AI | `CHAIN_FROM_CHAT=1`: the partner writes "Nataka oda: 12 x <SKU>" to the POVU Assistant (ERP worker), opens the draft link it answers with, places the order from that cart, then the whole chain (confirm ... invoice, DB checks) 47/47 PASS | `S02_gate_chain_chat_e2e.log`, `S02_gate_chain_chat_*.png` |
| Marketing segmentation / consent / opt-out | live on the real Synapse: opt-in in the assistant chat (worker answers), segment campaign expanded by the ERP posted to the shop's business room with the opt-out line, other segment nothing, opt-out -> next campaign `no_consent`; 7/7 PASS (quiet hours switched off for the live run, covered by `test_m54_connect_offers_db.py`) | `S02_offers_live.txt` |

Still BLOCKED on owner decisions: DEALER account type (M54.S01.T002) and a live driver map (M54.S01.T004). M54.S02.T001 is not marked [x].
