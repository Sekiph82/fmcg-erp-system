# POVU integration contract v1 (ERP lead)

Status: **released 1.1.0, 2026-11-30** (1.0.0 `9ad4385e...` from M57.S02.T001 stays valid; 1.1.0 `content_sha256` `ad60eaa560a46a402b4176dcfe2f3d5f2eec3b6e26ec1769c651a189b6ef863c` adds the optional `formula_release.source.version_content_sha256`). Machine contract: `contracts/v1/povu-contract.schema.json` (JSON Schema 2020-12, `$id urn:povu:contract:v1`), golden fixtures `contracts/v1/fixtures/{valid,invalid}/`, pin `contracts/RELEASE.json` (`version` + `content_sha256`, computed by `contracts/release.py`). Self-test: `backend/tests/test_m57_contract_v1.py`.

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

## 6. Integration milestone entry criteria

| Gate | Entry criterion | State 2026-11-30 |
|---|---|---|
| E0 Stabilization | M57.S01 confirmed defects closed (BOM governance, artwork RBAC, M-Pesa, allocation journal, payroll D1/D3, audit seal, references, worker split; stock reversal after G30) | in progress: see TASKS.md M57.S01 |
| E1 Contract | v1 released with hash, self-test green | **met** (this release) |
| E2 Specialist pins | FormuLab ECO-03.001 and PackLab PL-0507 record the pinned version/hash and their conflict review | waiting on specialists |
| E3 Identity | standards-based IdP, PKCE desktop flow, service accounts (M57.S03.T003) | not started |
| E4 Feed + commands live | M57.S03.T001/T002 with DB tests (replay, gaps, expiry, idempotency, version conflict, company isolation) | not started |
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

## 8. Compatibility policy

1.x may add optional fields and new `$defs`. Removing or renaming a field, adding a required field or narrowing an enum is 2.0.0 and ships alongside 1.x until both specialists have moved. Every change re-runs `python contracts/release.py --write` and the self-test, and is recorded in TASKS.md with the new hash.
