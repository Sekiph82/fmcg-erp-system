# POVU integration contract v1 (ERP lead)

Status: **released 1.2.1, 2026-12-01**, `content_sha256` `f43902fe5a61a8e2d93251eacbaf2ef2b3fe155091614d4261d1dbab406bc3bc` (earlier pins kept in `RELEASE.json previous`: 1.0.0 `9ad4385e...`, 1.1.0 `ad60eaa5...`, 1.2.0 `e031a588...`).

Consumers pin `version` and `content_sha256` from `RELEASE.json` at an exact ERP commit and report conflicts in their own repository handoff file; ERP records their pins and review results in root `TASKS.md` (M57.S02.T002). Contract mocks used before the ERP endpoints exist must be labelled as mocks.

## 1. Architecture

- **One hub.** The ERP (FastAPI + PostgreSQL + Redis + Next.js) is the system of record for identities and codes of products/SKUs, materials, packaging items, suppliers, warehouses; prices (effective-dated, with unit, currency, MOQ), FX, stock ledger and balances, BOMs, recipes, production, costing, GS1, quality release and print release.
- **Two specialist services**, each with its own central server and database (not a desktop acting as server): FormuLab (formula content, versions, lab/stability/regulatory evidence, claims) and PackLab (packaging geometry, dimensions, tolerances, revisions, measurement evidence, artifacts). Brand Vault owns brand masters (consumed by SHA-256).
- **Exchange.** Clients write through ERP *commands* (HTTPS, idempotent, `expected_version`); ERP commits the change and its outbox event in one transaction; every client reads a commit-ordered per-company *change feed* with cursor, snapshot and tombstones. No cross-database writes, no mandatory file hand-offs, no name matching.
- **Releases.** Approved formula versions and released packaging specifications travel as signed-off *release packages* (`formula_release`, `packaging_spec_release`) bound to a content digest and a named human approval. ERP imports them as **DRAFT** and requires its own independent approval; nothing is auto-released.
- **Worker.** ERP background loops and the outbox relay run in the separate worker service (`python -m app.worker`, M57.S01.T013); web workers only serve requests.

## 2. Wire conventions

| Topic | Rule | Specialist mapping notes (from their HEADs FormuLab d2ace5a, PackLab f1abf66) |
|---|---|---|
| Keys | snake_case | FormuLab is camelCase internally: map at its adapter |
| ERP ids | UUID string + current code (`erp_ref`) | PackLab ids must start with a letter, so ERP UUIDs live in crosswalks/`erp_ref`, not in PackLab `asset_id` |
| Foreign ids | `external_id`, verbatim (e.g. `packaging-asset:<sha256>`) | kept as the owner writes them |
| Quantities | decimal string + unit from the shared vocabulary (`g kg t mg mL L m3 mm cm m m2 pcs %`) | PackLab floats are serialised as decimal strings; FormuLab `ml`/`l`/`piece` become `mL`/`L`/`pcs` at the adapter (aliases are refused on the wire) |
| Money | decimal string + ISO-4217 | fits both |
| Time | ISO-8601 UTC with `Z` | FormuLab timestamps are unchecked strings: normalise |
| Digests | lowercase SHA-256 hex, field `content_sha256`, canonical JSON = sorted keys, no whitespace, UTF-8 | FormuLab `sha256:` prefixes are stripped |
| Errors | `error` envelope: `code`, `detail`, `retryable`, `correlation_id`, `current_version` on conflicts | — |

## 3. Field ownership (single writer per field)

The entity-level decisions are in `docs/audits/POVU_DATA_OWNERSHIP_MATRIX.csv`. Binding rules for v1:

- Product, material, packaging item, supplier identity/codes, price, MOQ, FX, stock, BOM quantities, recipe, cost: **ERP writes**. FormuLab and PackLab propose through commands (`supplier_price.propose`, `bom.propose_draft`); ERP applies when policy permits or queues an approval and publishes the result.
- Formula composition, version, chemical properties, claims, regulatory label text, shelf life evidence: **FormuLab writes**; ERP stores the released copy as a restricted (field-level secret) DRAFT recipe.
- Packaging geometry, dimensions, tolerances, compatibility, dieline geometry, 3D/drawing artifacts: **PackLab writes**; ERP stores the released spec as DRAFT with measurement evidence.
- Stock: only `stock.movement`, `stock.count`, `stock.correction` commands. There is no absolute-balance write. Balances are a projection: `physical`, `reserved`, `quarantine`, `available = physical - reserved - quarantine`.
- Historical prices, cost snapshots, formula versions, released BOMs and released specs are immutable; a change is a new revision. Research what-if inputs stay inside FormuLab.

## 4. Department access matrix (least privilege)

| Department / persona | ERP (web/PWA) | FormuLab desktop | PackLab desktop | Published specialist data inside ERP |
|---|---|---|---|---|
| Management, finance, sales, HR, field | own modules | — | — | read summaries their role allows |
| R&D / laboratory | NPD, materials (read), BOM drafts | full (author, lab, stability) | read | formula releases (own company) |
| Regulatory / QA | quality, release, print approval | review/approve | read specs | full release packages |
| Production / planning | production, MRP, recipes (no composition unless granted) | read released | read released | recipe metadata; composition only with the secrecy grant |
| Packaging design / engineering | BOM drafts, documents | read | full (design, measure, release) | packaging spec releases, artifacts |
| Procurement | suppliers, prices, POs | read prices/suppliers | read | — |
| **Warehouse** | inventory, locations, movements, picking, dispatch (the WMS stays in ERP) | — | **packaging specs, carton/pallet/stacking, load planning views** (no stock writes in PackLab) | pallet/carton specs, load plans |
| ERP-only users | all of the above that their role permits | — | — | read published data without any desktop running |

Server-side RBAC and company isolation apply to every endpoint; desktop apps hold short-lived tokens only.

## 5. Sync semantics

1. Commands carry `idempotency_key`; ERP stores the first result per key and company. Same key + different payload = `idempotency_conflict`.
2. A command that targets an existing record must carry `expected_version`; a stale one gets `version_conflict` with `current_version`.
3. ERP re-authorizes every command on receipt, including commands queued while offline. An approval decision is never accepted from cached offline credentials.
4. Every committed change produces exactly one `change_event` in the same transaction (outbox). `sequence` is commit-ordered and gap-free per company once committed.
5. Clients poll `GET /api/v1/sync/feed?cursor=` (`change_feed_page`); duplicates are ignored by `event_id`, out-of-order delivery cannot happen within one page, and a gap means "re-read from the last applied sequence". An expired cursor answers `cursor_expired`: load a `snapshot_manifest` and resume from its `resume_cursor`.
6. Deactivation and deletion are `tombstone` events. Nothing is hard-deleted from a client without one.
7. A disconnected client keeps its local queue and cache (bounded, protected) and cannot change ERP data until it reconnects.

**ERP implementation (M57.S03.T001).** Service account with scope `feed.read`, own company only:
- Sync health (M57.S03.T009, HTTP header only, no schema change): servers and desktops SHOULD send `X-Client-Version: <app>/<version>` (e.g. `packlab-server/0.5.8`) on every call; ERP staff see per service account the last call, client version, last read feed sequence and lag, desktop versions, dead letters and pending proposals at `/dashboard/security/ecosystem-sync` (`GET /api/v1/identity/sync-health`, users.view).
- Load planning (M57.S03.T008, HTTP API outside the versioned contract schema): `POST /api/v1/sync/load-plans/solve` (service scope `load_plan.solve`; staff: `POST /api/v1/logistics/load-plans/solve`, logistics.view) with `{"objective": "bin_packing"|"knapsack", "time_limit_s": 1..60, "bins": [{id, length_mm, width_mm, height_mm, max_weight_kg, copies}], "items": [{id, length_mm, width_mm, height_mm, weight_kg, copies, rotate: none|upright|any, max_weight_above_kg?}]}` -> `{solver, feasible, optimal, bins_used, unplaced, bins: [{bin_id, copies, weight_kg, items: [{item_id, x_mm, y_mm, z_mm, rotation}]}]}` from the shared optimizer (PackingSolver, MIT). A proposal only: the ERP keeps WMS, picking, dispatch and the load decision; 503 `load_optimizer_not_configured` when not deployed, 422 `invalid_load_request`.
- `GET /api/v1/sync/feed?cursor=<opaque>&limit=<1..1000, default 500>` -> `change_feed_page`. No cursor = from the beginning (only valid while nothing has been pruned; first load should use a snapshot). Apply events in `sequence` order, store `next_cursor` after applying; `has_more` = read again.
- Event `data` (v1, clarified 2026-12-03 after a FormuLab question): the published ERP columns of the source row, exactly the field list per entity in migration `20261215_0106_m57_change_feed` (`SOURCES`) and `20261218_0109_m57_crosswalks`; e.g. `supplier_price` = id, supplier_id, material_id, unit_price, currency, uom, moq, pack_size, lead_time_days, priority, valid_from, valid_to, is_active. `data` is not shaped as `$defs/supplier_price`; the `supplier_price` event in fixture `valid/change_feed_page.json` is illustrative only and will be replaced with the column shape in the next contract release. A `material` row with material_type PACKAGING is emitted as `packaging_item`. `stock_balance`, `bom`, `packaging_spec_release` are not in the v1 feed.
- `POST /api/v1/sync/snapshots` -> `snapshot_manifest` (201): consistent as of `as_of_sequence`, open for 60 minutes (`expires_at`).
- `GET /api/v1/sync/snapshots/{snapshot_id}/{entity}?page=1..pages` -> `{snapshot_id, as_of_sequence, entity, page, events: [change_event upserts]}`, 500 records per page, ordered by record id. After the last page follow the feed from `resume_cursor`.
- Errors use the `error` envelope: `cursor_expired` (410: cursor before pruned history, cursor past the end e.g. after a restore, or snapshot expired -> take a snapshot), `validation_failed` (422: malformed cursor, another company's cursor, unknown entity), 401/403 for token or scope.
- Crosswalks (M57.S03.T004): a `crosswalk.link` command whose payload is a contract `crosswalk` waits as `pending_approval`; ERP staff decide it at `/api/v1/ecosystem-proposals/{command_id}/decide` (a different person than the proposer, with the type's right). The ERP record must exist with exactly the sent id and code; one active link per (system, entity, external_id). Approved links are published in the feed and snapshots as entity `crosswalk` (data: id, entity, erp_id, erp_code, system, external_id, status, linked_at). An approved `supplier_price.propose` changes the price (history kept) and appears as a new `supplier_price` version.
- Entities published: `crosswalk`, `product`, `material`, `packaging_item` (a material of type PACKAGING; a type change tombstones the old entity), `supplier`, `supplier_price`, `warehouse`, `fx_rate`. `data` is a published projection (no bank, M-Pesa, tax or contact data, no costs or selling prices); `record_id` is the ERP UUID, `data.code`/`data.sku` the ERP code. `version` counts the record's published changes (1, 2, ...). `stock_balance`, `bom`, `recipe` are not in the feed yet.
- Commands (M57.S03.T002), scope `commands.write`: `POST /api/v1/sync/commands` with a contract `command` -> `command_result` (HTTP 200 for every stored outcome: `applied`, `pending_approval`, `rejected` with `error`); the same `idempotency_key` with the same command (ignoring `issued_at`) returns the stored result again (`Idempotent-Replay: true`), with a different command 409 `idempotency_conflict`. Refused before acceptance (nothing stored): 422 `validation_failed`, 403 `forbidden` (another company), 409 `version_conflict` with `current_version` (the record's feed `version`; required with `target.id`). Re-authorization on receipt: `issued_by.user_id` must be an IdP subject linked to an active ERP user holding the type's right now (stock.movement inventory.create; stock.count/correction inventory.edit; recipe.import_formula_release recipe.create; packaging_spec.import_release quality.create; supplier_price.propose procurement.create; bom.propose_draft bom.create; crosswalk.link products.edit), else `rejected`/`forbidden`. Stock: products only (ERP id + SKU, warehouse id + code), `direction` in/out, `stock.count` books the difference to the counted quantity, `stock.correction` reverses `reverses_movement_id`; ERP ledger rules apply (no negative stock, reversal rules). Material stock moves through ERP goods receipt and production (rejected with that text). `supplier_price.propose`, `bom.propose_draft`, `crosswalk.link` are queued `pending_approval` for ERP staff (a command never changes master data itself). An unexpected failure is stored `rejected` `internal_error` (`retryable: true`) and appears in the ERP reliability console.
- Capture is a database trigger in the writer's transaction (every writer); numbering happens when the feed is read, in commit-visibility order, gap-free per company. Superseded events older than 30 days are pruned; the latest event of every record (also tombstones) is kept.

## 6. Integration milestone entry criteria

| Gate | Entry criterion | State 2026-11-30 |
|---|---|---|
| E0 Stabilization | M57.S01 confirmed defects closed (BOM governance, artwork RBAC, M-Pesa, allocation journal, payroll D1/D3, audit seal, references, worker split; stock reversal after G30) | in progress: see TASKS.md M57.S01 |
| E1 Contract | v1 released with hash, self-test green | **met** (this release) |
| E2 Specialist pins | FormuLab ECO-03.001 and PackLab PL-0507 record the pinned version/hash and their conflict review | waiting on specialists |
| E3 Identity | standards-based IdP, PKCE desktop flow, service accounts (M57.S03.T003) | done with a mock IdP (S03.T003); real company IdP acceptance open |
| E4 Feed + commands live | M57.S03.T001/T002 with DB tests (replay, gaps, expiry, idempotency, version conflict, company isolation) | feed + snapshots done (S03.T001, mock clients); commands S03.T002 open |
| E5 Release imports | M57.S03.T005/T006 against real specialist servers (not mocks) | blocked by E2 and the specialist servers (FormuLab ECO-02, PackLab PL-0502..0506) |
| E6 Three-app acceptance | M57.S04.T001 | blocked by E5 |

## 7. Readiness matrix (contract v1 against the specialists' current models)

| Message | FormuLab today | PackLab today | Gap owner |
|---|---|---|---|
| `erp_ref` / `crosswalk` | crosswalk schema exists (`connector.ts externalIdCrosswalkSchema`); materials have code only | supplier id/name only | each specialist stores ERP UUIDs via crosswalk |
| `supplier_price` | append-only price with `priceUnit` (default kg) and currency; cost snapshots reference exact price/FX record codes (ECO-01.008), so ERP price/FX rows must be new effective-dated records, never rewritten (ERP S01.T014/T015) | none | commercial copies frozen pending ERP sync since FormuLab 3e0c85c (ECO-01.009); a conflicting local edit surfaces as `CANONICAL_LOCAL_CONFLICT` |
| `stock_balance` | `inventoryRecord` frozen as a provisional local copy (ECO-01.009), to become a read-only projection | none | ERP S03.T001 feed |
| `formula_release` | per-version SHA-256 content hash (ECO-01.005) with approvals bound to it (ECO-01.006) and re-authentication on approval (ECO-01.007, internal evidence digest, not a legal e-signature) since FormuLab 3e0c85c; their `sha256:` prefix is stripped at the adapter | — | ERP S03.T005 import (FormuLab ECO-02 client still planned) |
| `packaging_spec_release` | — | no APPROVED/RELEASED asset state; measurements are floats without tolerance; uncertainty lives in a separate report | PackLab (release state, tolerance mapping) |
| `artifact` | lab PDFs | SVG/PNG labels, 3D models with sha256 | ERP S03.T007 storage validation |
| `change_feed_page`, `command`, `error` | client mode planned (ECO-02/03) | server planned (PL-0502..0506) | ERP S03.T001/T002 first |

Doc revision 2026-11-30b (no schema change, `content_sha256` unchanged `9ad4385e...`): FormuLab rows updated from its HEAD 3e0c85c (`docs/ecosystem/FORMULAB_HANDOFF_STATUS.md`, read-only check). FormuLab's open ask (IdP, PKCE, service accounts) is ERP M57.S03.T003.

Doc revision 2026-11-30c, contract **1.1.0** (additive): `formula_release.source.version_content_sha256` (optional, lowercase SHA-256) carries FormuLab's own digest of the approved version (ECO-01.005), requested by FormuLab at a7831ec. ERP-lead rules agreed with FormuLab (FormuLab 78cfa58/a7831ec, discrepancies 1-2): (a) `approval.approver.user_id` must be an IdP subject UUID; local FormuLab ids are refused, so a conformant export waits on E3 = M57.S03.T003; (b) `formula_release.content_sha256` = `approval.content_sha256` = SHA-256 of canonical `{product, source, basis, lines}` exactly as sent (after crosswalk, unit and decimal mapping; with 1.1.0 `source` includes `version_content_sha256` when sent); the ERP import (M57.S03.T005) recomputes it and refuses a mismatch. New golden fixture `formula_release__with_version_digest.json`; every 1.0.0 payload stays valid. `RELEASE.json` keeps the 1.0.0 pin under `previous`.

Doc revision 2026-11-30d, contract **1.2.0** (PackLab PL-0507 decisions, PackLab pinned 1.0.0 at PR #78 / fbb95058):
1. `packaging_spec_release.content_sha256` (and the approval digest) now covers every spec-defining field: the canonical JSON of the release without `release_id`, `released_at`, `approval` and `content_sha256`, with `artifacts` replaced by the sorted list of their `content_sha256`. This changes the meaning of an existing field: a 1.0/1.1 packaging digest must be recomputed (no PackLab release was issued under 1.0/1.1). ERP recomputes on import and refuses a mismatch (S03.T006).
2. Command payload `$defs`: `bom_propose_draft_payload` (product or packaging BOM, lines `item_kind` material/packaging_item; always a DRAFT in ERP) and `packaging_spec_import_release_payload`.
3. Provenance `designed` (CAD/dieline nominal): a release may carry it only with `tolerance_minus`/`tolerance_plus` on that dimension and a `dieline` or `drawing` artifact. ERP task: the production gate on a designed spec needs first-article `metric_verified` evidence (S03.T006).
4. Family `jerrycan`. 5. Units `g/m2`, `kN/m`, `N`. 6. Optional `materials` (material + mass), `product_contact`, `sustainability` (recycled content %, recyclability class, mass per pack).
7. `actor.user_id` is the IdP subject UUID (E3 = S03.T003). 8. Artifact upload: `artifact_upload_request` (digest, size, media type, file name) -> `artifact_upload_grant` (artifact_id, short-lived signed https URL or `already_stored`); ERP storage allowlist incl. STEP/STL/GLB/SVG/DXF is S03.T007/S01.T017. 9. Load planning: no message in 1.2.0 (S03.T008).

Doc revision 2026-12-01, contract **1.2.1** (clarification; PackLab re-pinned 1.2.0 at PR #81 / merge ba95074d and reproduces the three packaging golden digests; FormuLab pinned 1.2.0 at 5df7037): a `packaging_spec_release` without artifacts is digested with `"artifacts": []` present in the canonical JSON. An omitted `artifacts` key is canonicalised to the empty list; a digest computed without the key is not equivalent and ERP refuses it on import (S03.T006). New golden fixture `packaging_spec_release__no_artifacts.json` (digest `d2821e54...`). No field, enum or requirement changed: every 1.2.0 payload and digest stays valid; `RELEASE.json` keeps 1.2.0 under `previous`.

Doc revision 2026-12-09, contract **1.6.0** (additive, PackLab PL-0508; FormuLab and PackLab both re-pin once at 1.6.0): new feed and snapshot entities, published ERP projections without costs or notes, same capture and sequencing as every feed entity (migration `20270101_0144`). `bom` = BOM header (bom_code, bom_name, bom_type FORMULA|PACKAGING|..., product_id, base_qty, base_uom, expected_process_yield_pct, version_no, revision_no, is_default, lifecycle, effective_from/to). `bom_line` = one record per line, joined to its BOM by `data.bom_id` (line_no, component_type, item_type, item_id, item_code, child_bom_id, required_qty, required_uom, basis_type, wastage_pct, process_loss_pct, is_optional, critical_component); a deleted line is a tombstone. `lot` = lot_number, batch_number, manufacture_date, expiry_date, is_quarantine, product_id/material_id, supplier_id. `stock_balance` = on hand per warehouse_id, location_id and lot_id of a product or material (stock_type, quantity_on_hand/reserved/available in the item's ERP uom, is_blocked); read-only, every change goes through the stock.* commands. Access = the service account's `feed.read`, granted per company by an ERP administrator. `filling_target` = ERP fill profile (profile_code, version_no, effective_from/to, source_product_id = bulk, target_product_id = finished SKU, standard_fill_volume + fill_volume_uom, fill_tolerance_pct symmetric, density_g_per_ml, linked_packaging_bom_id, is_active). Not in 1.6.0: filler/line constraints (container size range, neck finish, rated speed): the ERP has no source for them yet; container role per line is `component_type` + the PackLab crosswalk of the item. Legal declared quantity and headspace are not ERP fields.

## 7a. Identity and Bearer access (ERP M57.S03.T003, 2026-12-01)

The ERP stays an OIDC **client** of the company IdP (the issuer of the active SSO configuration); it never issues desktop tokens.
- **Desktop (FormuLab/PackLab)**: authorization code + PKCE (S256) at the IdP, system browser + loopback redirect; access token audience `povu-erp-api` (`IDP_API_AUDIENCE`), RS256/ES256, short-lived; refresh at the IdP. Every ERP call sends `Authorization: Bearer <access token>` and `X-Device-Id: <uuid>`. The ERP checks signature (IdP JWKS), `iss`, `aud`, `exp`/`iat`, then the (`iss`,`sub`) link to an active ERP user and an active device registered by that user (`POST /api/v1/identity/devices`, revoke `POST /api/v1/identity/devices/{id}/revoke`; a revoked device is refused on the next call). First device: right after sign-in the desktop calls `POST /api/v1/identity/devices` (`{app, name}`) without `X-Device-Id`; the ERP admits a person token without a device on that route only, and only with a fresh second factor (`acr`/`amr` MFA and `auth_time` within `STEP_UP_MAX_AGE_SECONDS`, else 401 `step_up_required`). A person may also register the device in the ERP web UI and enter its id in the desktop. ERP roles and company scope decide what the person may do, exactly as in the web UI.
- **Service accounts** (the FormuLab/PackLab servers): IdP client-credentials token whose `azp`/`client_id` is a registered service account (`/api/v1/identity/service-accounts`, users.edit). Scopes: `feed.read`, `commands.write`, `formula_release.import`, `packaging_release.import`, `artifacts.write`; one company each. A service account never passes where a person is required (403).
- **Approvals**: `approval.approver.user_id` is the IdP subject linked to an ERP user (`/api/v1/identity/links`). Approval endpoints require step-up: an IdP token with `acr` in `IDP_MFA_ACR` or an `amr` second factor and `auth_time` within 300 s, otherwise `401 WWW-Authenticate: Bearer error="insufficient_user_authentication"` (RFC 9470). Cookie sessions use the ERP TOTP step-up token (`X-Step-Up-Token`).
- **API-portal keys** (`erp_...`) are now validated on the same Bearer path (active, unexpired, per-key rate limit, usage log, read-only unless `write`; `admin` is never honoured over Bearer). PATs keep their own add-in/MCP routes.
- Real-IdP acceptance (factory Keycloak/Entra/etc.) is open: ERP tests use a local mock IdP (generated RSA key + JWKS).

## 8. Compatibility policy

1.x may add optional fields and new `$defs`. Removing or renaming a field, adding a required field or narrowing an enum is 2.0.0 and ships alongside 1.x until both specialists have moved. Every change re-runs `python contracts/release.py --write` and the self-test, and is recorded in TASKS.md with the new hash.
