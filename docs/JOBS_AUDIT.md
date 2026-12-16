# Background jobs audit (M52.S01.T003)

Scope: every loop started in `backend/app/main.py` (lifespan task names in code font), everything chained from
`crm-automation` and `hub_tick.py`, and the durable-state handlers that can be hit twice (retry, double click, two workers).
All workers run all loops (there is no leader), so each job must be safe when N copies tick at the same moment and must
survive a crash/restart at any point.

M57.S01.T013: the loops below are listed in `backend/app/worker.py`. Production runs them in the separate `worker` service
(`python -m app.worker`) and sets `RUN_BACKGROUND_JOBS_IN_WEB=false` on the web service; development keeps them in the web process.
The N-copies safety below still holds, so several worker replicas are allowed. `provider-credentials` runs in every process. Verdicts are after the fixes made in this task; "Fixed" lists what changed.

Legend. Claim: how one unit of work is owned. Idempotency: what stops a second side effect. Recovery: what happens to a unit
left half-done by a crash.

## Lifespan loops

| Loop (task name) | Claim | Idempotency key | Recovery | Batch / fairness | Verdict |
|---|---|---|---|---|---|
| `webhook-dispatcher` (`webhook_service.process_pending/retry_deliveries`) | `FOR UPDATE SKIP LOCKED limit 1` per attempt, **one attempt per transaction** | `X-Webhook-Event-Id`; retry lineage `uq_webhook_delivery_attempts_replay_of` | Row stays PENDING/RETRYING, re-sent at least once; exhausted -> DEAD_LETTER -> central dead letter | 50 per tick, oldest first | **Fixed**: was one transaction around N HTTP calls (a NUL in a subscriber response rolled back and re-sent the whole batch). Now commit per attempt, NUL stripped, dead letters recorded. SAFE |
| `crm-automation` (chain, see below) | each stage isolated | per stage | per stage | per stage | **Fixed**: one failing stage used to starve every stage after it (slack, hub). Stages now run in isolation. SAFE |
| `mqtt-bridge` | MQTT shared subscription `$share/fmcg-erp` + unique partial index on accepted messages | device+topic+message id | QoS1 acked at buffer time (documented at-most-once) | 10k queue / 64 MiB | SAFE with the default shared group (an empty `MQTT_SHARED_GROUP` makes every worker store every message: do not do that) |
| `provider-credentials` | none needed (per-process read of DB into settings) | n/a | next 60 s tick | n/a | SAFE |
| `cbk-rates` | unique `(currency, rate_date)` + `ON CONFLICT DO NOTHING`, 20 % sanity guard | the unique row | rerun | n/a | SAFE (N workers fetch the same page: redundant only). Now goes through `provider_client` (egress guard) |
| `mailbox-sync` | `pg_advisory_xact_lock` per account / shared mailbox | RFC Message-ID checked inside the lock | cursor advances with the stored messages | all accounts / 5 min | SAFE |
| `calendar-sync` | **Fixed**: `pg_try_advisory_xact_lock('cal:'||connection)` per pass | Graph `transactionId`; Google has none | link row committed with the connection; failed push retried | all connections / 5 min | Was UNSAFE (no claim; two workers could create two Google events). Now one worker per connection. Residual: no unique constraint on the link tables (lock only) |
| `booking-reminders` | **Fixed**: atomic `UPDATE ... WHERE reminder_sent_at IS NULL RETURNING`, committed **before** the e-mail; failed send releases the claim | the flag | a crash between claim and send loses one reminder (never duplicates) | 100 per tick, by meeting time | Was UNSAFE (duplicate e-mails, whole batch repeated on any error) -> SAFE |
| `quota-snapshots` | **Fixed**: `pg_advisory_xact_lock('quota-snapshots')` | latest `taken_at` | rerun | all open quotas / 6 h | Was UNSAFE-minor (duplicate snapshot rows) -> SAFE |
| `call-transcription` | **Fixed**: `FOR UPDATE SKIP LOCKED limit 1` per row, committed per row; any exception counts an attempt (FAILED at 3) | status + attempts | stays PENDING | 5 per tick | Was UNSAFE (a commit released the locks of the other 4 rows so two workers paid for the same recordings; unexpected errors retried forever) -> SAFE. Residual: request-driven `transcripts.py` job that crashes after its PENDING commit needs a sweeper (open, see below) |
| `chat-purge` | none needed | idempotent deletes | rerun | daily | SAFE |
| `approval-notifier` | **Fixed**: `pg_advisory_xact_lock('approval:'||entry)` around check+insert | `reference_id = id@updated_at` | commit per entry | 200 rows / entry | Was UNSAFE-minor (duplicate bell items) -> SAFE |
| `sync-feed-maintainer` (`ecosystem_feed.run_feed_maintainer`, M60 INT-024) | per company (`each_company`); numbering takes `pg_advisory_xact_lock('sync_feed:'||company)`, retention is one idempotent DELETE | the sequence itself (a second copy finds nothing pending); an event pruned twice is gone once | the next 30 s tick; the feed read numbers pending events itself, so a stopped task never makes a read wrong | all pending events / company / tick | SAFE |
| `connect-deprovision` (`connect_directory.deprovision_pending`, M53.S01.T003) | `FOR UPDATE SKIP LOCKED` on the pending `identity_links` rows | `identity_links.connect_deprovisioned_at`; Synapse deactivation is idempotent | a failed Synapse call rolls the pass back, so the link stays pending and the next 60 s pass retries | all pending links / 60 s; idle until `CONNECT_ADMIN_URL`/`TOKEN` are set | SAFE |
| `connect-team-rooms` (`connect_directory.sync_team_rooms`, M53.S01.T003) | `pg_try_advisory_xact_lock(hashtext('connect-team-rooms'))` per pass; a second worker skips | `connect_rooms` unique (company, scope_type, scope_id) and unique room_id; invite/kick/power-level writes are set-to-desired | a failed room is logged and retried next pass; rooms created earlier in the pass are kept (no duplicate room) | all team scopes / 5 min; idle until `CONNECT_ADMIN_URL`/`TOKEN` are set | SAFE |
| `connect-team-rooms` customer part (`connect_directory.sync_customer_rooms`, M53.S01.T003) | per company (`for_each_company`), `pg_try_advisory_xact_lock(hashtext('connect-customer-rooms:' \|\| company))`; a second worker skips | same `connect_rooms` uniques (scope_type `portal_account`, scope_id = portal account id); invite/kick/power-level writes are set-to-desired | a failed room is logged and retried next pass; one company failing never stops the others | active portal accounts linked to a customer, per company / 5 min; idle until configured | SAFE |
| `connect-team-rooms` supplier part (`connect_directory.sync_supplier_rooms`, M54.S02.T001) | per company (`for_each_company`), `pg_try_advisory_xact_lock(hashtext('connect-supplier-rooms:' \|\| company))`; a second worker skips | same `connect_rooms` uniques (scope_type `supplier_account`, scope_id = supplier portal account id); invite/kick/power-level writes are set-to-desired | a failed room is logged and retried next pass; supplier contacts' CONNECT accounts close/reopen in the `connect-deprovision` partner pass |
| `connect-team-rooms` trip part (`connect_directory.sync_trip_rooms`, M54.S01.T004) | per company (`for_each_company`), `pg_try_advisory_xact_lock(hashtext('connect-trip-rooms:' \|\| company))`; a second worker skips | `connect_rooms` unique (company, `delivery_trip`, trip id); invites/kicks compare live membership, so a replayed pass changes nothing | one room failing is logged and retried next pass without rolling back rooms created earlier | open trips from yesterday on; a finished room is emptied once, then its row is deleted | SAFE |
| `web-push-retry` (`web_push_service.retry_pending`, M54.S01.T001) | `FOR UPDATE SKIP LOCKED` on the held/failed `web_push_deliveries` rows | `web_push_deliveries` unique (subscription, tag): a message is queued once per device; the row status moves only on the push service answer or the device receipt | a failed push stays `failed` and is retried next pass, at most 3 attempts within 24 h; held (quiet hours) rows are released when the window ends. Same loop, per company: failed `connect_notices` and `connect_partner_events` (SKIP LOCKED, keyed by notification id; the Matrix send uses that id as transaction id, so a retry never posts twice), 3 attempts within 24 h | at most 200 push rows + 100 notices per company / 60 s | SAFE |
| `connect-assistant` (`connect_assistant.sync_once`, M54.S01.T003) | `FOR UPDATE SKIP LOCKED` on the single `connect_sync_state` row for the whole pass (other workers wait) | Matrix /sync position saved after each pass; each answer is sent with the person's event id as Matrix transaction id, so a replayed pass never posts twice in the room | sync or database error: logged, 10 s back-off, resumes from the saved position (a crash between the CRM save and the position save can record that message twice in the CRM chat, never answer twice in the room) | one long-poll (30 s), up to 50 messages per room | SAFE |
| `field-daily-summary` (`field_daily_summary.send_daily`, M54.S01.T004) | transaction advisory lock per company (`field-daily:<company>`, try-lock: another worker skips) | once per company and day: skipped when notifications with reference_type `field_daily` and that date exist; rep notices and supervisor notices commit in one transaction | error: logged, next 15-minute tick retries (nothing was committed) | every 15 min after 18:00 Africa/Nairobi; one aggregate query set per company | SAFE |
| `brand-vault-sync` (`brand_vault_service.run_brand_vault_sync`, M60) | none needed: every step is idempotent (feed cursor + per-version last_event_seq, unique trigger keys, content-addressed blobs); a second worker repeats harmless reads | per company: SKU push is an upsert, feed events dedupe on the Vault version id, requests carry the ERP id as `erp_ref` so a retried push returns the same Vault request | error: step result is recorded in vault_sync_state.last_error, next 5-minute tick retries; Vault down = nothing lost (feed cursor only advances after an event is applied) | every 5 min per company when the Vault is set up; the signed webhook is the fast path | SAFE |
| `lot-retest-sweep` (`shelf_life_service.sweep_retest_due`, M60 INT-121) | row lock on each lot (`FOR UPDATE`) + an open retest request skips the lot, so two workers never open two QC tasks | per lot: quarantine + QC retest task + retest request commit together; a lot with an open request or a failed retest is skipped; warnings once per lot+date (notification marker) | error: logged, next tick retries that lot | hourly, per company; due lots only | SAFE |
| `formulab-reconciliation` (`formulab_reconciliation.run`, M60 INT-118) | one finding per condition (unique company + ref) so two workers never alarm twice; no business data is written | per company in one transaction: new findings + alarm once, cleared conditions marked cleared | error: logged, next tick retries | every 5 min per company; reads feed head, imports, pending proposals, crosswalks | SAFE |

## Chained from `crm-automation` (every 15 s, each stage now isolated)

| Job | Claim | Idempotency key | Recovery | Verdict |
|---|---|---|---|---|
| `crm_automation_service.enqueue` | `ON CONFLICT DO NOTHING` on `uq_crm_automation_rule_event` | `rule:event:history` | single txn | SAFE |
| `crm_automation_service.process` | `SKIP LOCKED limit 50`, action + DONE in one txn | same | atomic | SAFE (DB-only actions) |
| `crm_workflow_service.enqueue/process/advance` | `ON CONFLICT` on `uq_crm_workflow_run_event`; `SKIP LOCKED limit 50` | `event_key` | WAITING/RUNNING re-picked by `resume_at` | SAFE (a record over its hourly cap is dropped, not deferred: noted) |
| `audience_sync_service.drain_removals` | per-sync session advisory lock on a dedicated connection | provider add/remove is idempotent | member stays PENDING_REMOVE | SAFE. UNKNOWN syncs need a human (`reconcile`) |
| `crm_sequence_service.advance` | `SKIP LOCKED` `PER_TICK=100` | outbound dedupe key `seq:<enrolment>:<step>` | atomic | SAFE |
| `crm_campaign_service.expand_due` | `SKIP LOCKED limit 1` per campaign | `camp:<id>:<email>` | rollback keeps SCHEDULED | SAFE |
| `crm_outbound_service.deliver_due` | QUEUED->SENDING flip under `SKIP LOCKED`, committed before SMTP | queue dedupe key | SENDING > 15 min -> FAILED (never auto re-sent: SMTP has no key) | SAFE |
| `social_service.publish_due` loop 1 | `SKIP LOCKED limit 1` per post; SUBMITTING committed before the provider call | `idempotency_key` | stale SUBMITTING -> UNKNOWN (never resubmitted) | SAFE |
| `social_service.publish_due` loop 2 (native schedule / video) | **Fixed**: ids first, then one locked, re-checked row at a time | same | same | Was UNSAFE (publish() commits, releasing the locks of the rest of the batch: duplicate Facebook/YouTube post) -> SAFE |
| `social_service.reconcile_due` | `SKIP LOCKED limit 1` | provider ref | stale -> UNKNOWN, now also listed in the dead-letter console | SAFE |
| `social_listening.poll_due` | none (all workers poll) | `ON CONFLICT DO NOTHING` on network+external id | next tick | SAFE for data; wasteful (N polls) and no error backoff: noted |
| `messaging_service.slack_tick` | **Fixed**: `SKIP LOCKED limit 1` per delivery, commit per delivery, NUL stripped | `uq_crm_slack_delivery` | at-least-once | Was UNSAFE-lite (HTTP inside one txn; flush error re-sent the batch) -> SAFE. No per-row backoff (attempt cap 5) |
| `hub_tick._daily` steps | `pg_try_advisory_xact_lock('daily:<step>')` + per-day ledger | ledger + each step's own unique rows | rolled back, retried next tick | SAFE (steps must not commit internally; the stale-ledger note in the audit is harmless because every step is idempotent). `customer_intel.run_daily` only handles the first 2000 customers: fairness gap noted |
| `hub_tick._payment_attempts` -> `card_payment_service.poll_open` | row lock `FOR UPDATE` per payment; `settlement != NONE` is the claim | `client_ref = card:<tracking>` unique | re-queried next tick | SAFE (N workers re-query the provider: redundant) |
| `hub_tick._agents` -> `agent_service.tick` | `SKIP LOCKED` + schedule key `sched:{id}:{slot}`; QUEUED->RUNNING committed first; budget lease 900 s with heartbeat | `idempotency_key`, budget key `job:{id}:{attempt}` | `recover()` settles expired leases, requeues or DEAD | SAFE. Open edge: budget `reserve` returns ok=False with no reason on a settled key for the same attempt (job then runs unmetered and is rolled back); see Open items |
| `hub_tick._warehouse_exports` -> `warehouse_export_service.tick/run_job` | **Fixed**: session advisory lock on its **own** connection | upsert `ON CONFLICT (id)`, watermark per batch | crash drops the connection and so the lock | Was UNSAFE (lock/unlock through a session that commits and swaps pooled connections: lock leak, export stalled up to 30 min) -> SAFE |
| `hub_tick._sla` -> `service_desk_service.tick` | **Fixed**: `SKIP LOCKED` on the SLA rows, limit 500 | `breached_*` flags | idempotent flag flip | Was UNSAFE-minor (duplicate SLA notices) -> SAFE |
| `hub_tick._data_sync` -> `data_sync_service.tick` | **Fixed**: claim (`SKIP LOCKED`, `next_run_at` moved and committed) **before** the run | OUT: watermark; IN: `SyncState` hash | a crash skips that slot (at most once per interval) | Was UNSAFE (every worker ran every due sync: duplicate external POSTs, duplicate creates) -> SAFE |

## Durable handlers reachable twice (manual runs, retries, callbacks)

| Handler | Claim / key | Verdict |
|---|---|---|
| `inventory_service.stock_entry/issue/transfer/adjust` | advisory lock + `FOR UPDATE`; transfers carry a unique `idempotency_key`; adjust is absolute | SAFE (entry/issue have no client key: a client retry books twice, noted) |
| `procurement_service.post_grn` and valuation | row locks + GRN status guard + unique posting-event key | SAFE |
| `sales_service.dispatch_shipment`, finance posting backbone | row locks + unique posting-event / journal keys | SAFE |
| `material_flow_service` | advisory lock on a mandatory idempotency key + payload-mismatch 409 | SAFE |
| M-Pesa callback (`integrations.py` -> `mpesa_daraja_service` -> `payment_link_service`) | unique `checkout_request_id`; collection `client_ref` unique; status guard | SAFE for duplicates (recovery gap below) |
| Card IPN (`card_payment_service`) | row locks, `settlement` claim, status re-queried from provider | SAFE |
| e-Sign webhooks / send | envelope lock, unique event key, CLAIMED row before the call | SAFE |
| `wms_service.approve_count` | **Fixed**: count row locked and status re-read | Was UNSAFE (double click applied the variance twice) |
| `fixed_assets` depreciation post | **Fixed**: planned lines locked (`FOR UPDATE`, re-read) | Was UNSAFE (duplicate events, lost update on accumulated depreciation). Still creates no GL journal (open) |
| `commissions_service.approve_txn/reject_txn` | **Fixed**: only PENDING can be approved/rejected | Was UNSAFE (a PAID txn could be flipped back) |

## Follow-up fixes (second pass, migration `20261202_0086_m52_job_safety`)

| Item | Fix | Verdict now |
|---|---|---|
| Commission creation | partial unique index `uq_commission_txn_natural` (order, invoice, rep, distributor, reversal flag; legacy duplicates voided as `VOID_DUPLICATE`, kept as evidence) + `IntegrityError` -> "already calculated"; target actuals row-locked | SAFE |
| Procurement suggestion convert / execute | group and run rows locked (`FOR UPDATE`, `populate_existing`) and status re-checked | SAFE |
| Bulk stock import | (T016) key = hash of the RESOLVED row: product_id, warehouse_id, reference, lot number, quantity (the first version hashed the SKU/warehouse code that `resolve_relations` had already removed, so every row collided); stored in `StockMovement.idempotency_key`; a re-uploaded identical row is skipped, two different receipts are never merged | SAFE |
| Customer / purchase payments | (T016) ONLY an explicit `Idempotency-Key` dedupes: own column `idempotency_key`, unique per (invoice, user) (migration 0087); under the invoice row lock a replay returns the original (409 if the amount differs). A free-text reference ("cash", "Payment link ...", collection numbers) never dedupes | SAFE |
| `invoice_from_shipment` | shipment row lock; same invoice number returns the original invoice; unique index `uq_invoices_shipment` (created when no legacy duplicates exist) | SAFE |
| Bank reconciliation | `confirm_suggestion` locks match + line, is idempotent and never double counts an auto-applied match; `run_auto_match` serialised per statement | SAFE |
| Journal reversal | entry row locked and re-read: one reversal draft | SAFE |
| Payroll calculate vs approve | run row locked in both; a second approve gets a clean 422 | SAFE |
| Subscription generation | per-template lock; a FAILED day log is reused on retry (no more unique-violation loop); GENERATED day returns the original; one bad template no longer aborts the run | SAFE |
| M-Pesa pending pushes | hub tick `m52_reconcile.mpesa_pending_tick` runs the official STK Push Query (simulator in local mode) for the integrations ledger (any entity type, payment links settled through the callback path) AND the sales-order pushes (`mpesa_service.query_status`: field app, portal, `/sales/orders/{id}/mpesa`); settlement is idempotent with the callback (a COMPLETED tx never changes again; a late success after a cancel is honoured) | SAFE |
| e-Sign stuck envelopes | hub tick `esign_open_tick` reconciles OPEN envelopes older than 5 min | SAFE |
| Media jobs | `recover_stale` + `run_pending` scheduled from the hub tick | SAFE |
| Social listening | exponential error backoff per channel (cap 6 h) | SAFE for data; every worker still polls each channel (quota, not correctness) |
| Webhook fairness | `WEBHOOK_PER_SUBSCRIBER_TICK_CAP` (default 10) deliveries per subscriber per dispatcher tick | SAFE |
| Dead letters | M-Pesa status-query and e-sign reconcile failures are recorded with replayers (both are reads); an unknown M-Pesa callback and a failed STK push are recorded `UNKNOWN_OUTCOME` and are reconcile-only (replay could prompt/charge twice) | SAFE |
| Poster file on revoke | deleted in an `after_commit` hook, cancelled on rollback | SAFE |
| Agent budget settled key | refused with a reason (`settled`) and the job is requeued as the next attempt, never run unmetered | SAFE |

## Close-out fixes (third pass, same migration `20261202_0086`)

| Item | Fix | Verdict now |
|---|---|---|
| Request-driven transcript jobs stranded PENDING | `transcription_pipeline_service.sweep_stale` runs in the existing transcription tick: PENDING with no update for 15 min becomes FAILED/STALLED (retryable) under `SKIP LOCKED` | SAFE |
| Poison agent job | an exception escaping `execute_job` counts an attempt, backs off (60 s x n) and past `MAX_ATTEMPTS` fails the job and records it in the dead letters as UNKNOWN_OUTCOME (reconcile-only: the run may have partly happened) | SAFE |
| One RUNNING job per agent | partial unique index `uq_ai_agent_one_running`; the tick treats the `IntegrityError` as "another worker got it" (skipped with a notice if legacy data already violates it) | SAFE |
| `customer_intel.run_daily` | keyset batches (`id > last`, 500 per page, optional total `limit`), every active customer covered | SAFE |
| `poll_due` claims | per channel: row lock + re-check + `last_polled_at` stamped and committed before the provider call, so N workers poll each channel once per interval | SAFE |
| Fixed-asset depreciation | `fixed_assets/DEPRECIATION_POSTED` catalog rule (Dr 5620 depreciation expense, Cr 1590 accumulated depreciation; accounts added to the seed and created on first proposal); journal keyed on the schedule line id (once per line); no active rule = nothing booked (refused 422 once finance approved the rule set, logged before); ledger posts first in a savepoint so a refusal leaves the line PLANNED | SAFE |
| `stock_entry` / `stock_issue` | optional `idempotency_key` (body field or `Idempotency-Key` header) stored on `StockMovement.idempotency_key`; replay returns the original, a different movement under the same key is 409, a concurrent loser of the unique index answers with the winner | SAFE |
| Workflow hourly cap | a run over the cap is stored with `created_at = resume_at` = the first moment the rolling hour has room (cap-th latest run + 1 h), so deferred runs are spaced; beyond 24 h the event is dropped | SAFE |

## Per-company execution (M52.S01.T017)

Every loop above now runs once **per active company** with that company's context (`for_each_company` / `each_company` in
`app/core/tenant_context.py`; details and limits in `docs/MULTI_COMPANY.md`). Claims, idempotency keys and unique rows are per company
because the underlying tables are tenant tables. A tick that does not use the helper would only ever touch the default company.

| Loop | Per company |
|---|---|
| `webhook-dispatcher` | yes (`for_each_company(_process_cycle)`) |
| `crm-automation` chain (9 stages, incl. the hub tick and all hub jobs) | yes (each stage through `for_each_company`; a failing company never stops the others) |
| `cbk-rates`, `mailbox-sync`, `calendar-sync`, `booking-reminders`, `quota-snapshots`, `call-transcription`, `chat-purge`, `approval-notifier` | yes (`async for _ in each_company()`) |
| `mqtt-bridge` | company comes from the device row of each message (public scope, pinned by the first tenant row loaded) |
| `provider-credentials` | no: reads `system_configs`, a global table (provider keys are platform-wide) |

Tested in `backend/tests/test_m52_s01_t017_tenancy_db.py` (helper runs per company, one failure isolated, structural guard that every loop uses it).

## Open items

None confirmed. Design notes, not defects: bulk import is idempotent per row key (SKU, warehouse, reference), not per file checksum, so a
changed reference is a new receipt by design; transfers, receipts and issues accept an optional key but do not require one.

## How it is tested

`backend/tests/test_m52_s01_t003_job_claims.py`: two concurrent workers on the same DB deliver each webhook attempt exactly once; a
failing attempt does not roll back the ones already sent; two workers never run the same scheduled data sync; structural guards
(claim-one-row loops, isolated stages) and a guard that every lifespan task name appears in this document.
`backend/tests/test_m52_s01_t003_followups_db.py`: idempotent payment / shipment-invoice replays, stock-import row key, commission uniqueness under 3 concurrent calls, a worker process killed mid-claim (its lock lapses and the row is delivered exactly once), media-job heartbeat lease expiry, M-Pesa and e-sign reconcile ticks, poster deletion only after commit, `check_login_allowed` Retry-After, agent budget settled key.
`backend/tests/test_m52_s01_t003_closeout_db.py`: transcript sweeper, poison agent job + one-RUNNING index, keyset customer intel, three concurrent workers polling each channel once, depreciation through the rule (none without a rule, once per line, accounts 5620/1590), stock entry/issue replay, deferred workflow runs.
Rate limiting is covered in `test_m52_s01_t002_rate_limit.py` (shared quota across OS processes and a restart).
