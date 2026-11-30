# POVU cross-repository integration audit (ERP, FormuLab, PackLab, Brand Vault)

Audit date 2026-11-30. Covers the owner prompt sections 3 (cross-repository), 4 (FormuLab integration), 5 (PackLab integration) and 6 (technical integration). Read-only inspection: no builds and no writes in FormuLab, PackLab or Brand Vault.

Companion files:
- `POVU_DATA_OWNERSHIP_MATRIX.csv`: 35 entities, with system of record, owner, sync direction and approval authority.
- `POVU_INTEGRATION_GAP_MATRIX.csv`: 34 gaps, each labelled DEFECT or IMPROVEMENT.
- `POVU_DUPLICATION_REPORT.md`
- `POVU_590_ERP_MATRIX.csv` (column `responsible_repo`).

| Repository | Audited SHA | Remote | Working tree |
|---|---|---|---|
| fmcg-erp-system | 9fd3abd6bfc641fe49742a9fba3b27a6dfb84e54 | = origin/main | another agent's uncommitted changes (not touched) |
| FormuLab | dbe64bbea26de8bcfd78d3e4a1256d417cdbd58d | = origin/main | 3 owner changes (formulas/index.json modified; project-control/codex/owner-answers.jsonl and reports/ untracked) |
| PackLab | f8cf9ae1edcbee9c5ec832b01f3b40d2e2f38aa6 | = origin/main | clean |
| POVU-Brand-Vault | 2e910f6ee5a39afef98b636a1fac806c4f6b5f81 | = origin/main | clean |

Line references are `path:line` inside the named repository.

## 1. Repository inventories

### FMCG ERP (central system)
- **Stack:** FastAPI + SQLAlchemy async + PostgreSQL with FORCE row-level security (multi-company), Alembic, Next.js frontend and PWA.
- **Size:** 3,969 live OpenAPI operations, 1,008 tables, 869 frontend pages.
- **Relevant to R&D and packaging:**
  - recipes (`backend/app/models/recipe.py:13-61`, DRAFT/APPROVED/OBSOLETE);
  - advanced BOMs (`backend/app/models/bom.py:32-47`: FORMULA/PACKAGING/... types; DRAFT→UNDER_REVIEW→APPROVED→RELEASED lifecycle);
  - NPD with stage gates and pilot batches (`backend/app/models/npd.py:28-110`);
  - QC specifications with approval and change requests (`backend/app/models/quality.py` around 1050-1100; `backend/app/api/v1/endpoints/quality_enterprise.py:233-253`);
  - CoA (`quality.py:884`);
  - regulatory certificates (`backend/app/models/regulatory_certs.py:48`);
  - GS1 GTIN/SSCC/labels (`backend/app/models/gs1.py:78-286`);
  - brand assets with approval stages (`backend/app/models/brand_assets.py`, `backend/app/api/v1/endpoints/brand_assets.py`);
  - an LLM "AI formulation" store (`backend/app/models/ai.py:101-123`, `backend/app/api/v1/endpoints/ai.py:336-410`).
- **Generic integration platform:**
  - developer apps with OAuth secrets and scoped API keys `read|write|admin` (`backend/app/api/v1/endpoints/api_portal.py:28-92`);
  - outbound webhooks with versioned event definitions, signed delivery, retry, dead letter and replay (`/api/v1/webhooks/*`; `backend/app/services/webhook_service.py`, `backend/app/services/reliability_service.py:209-219`);
  - inbound HMAC webhooks (`backend/app/api/v1/endpoints/webhooks.py:402-407`);
  - bulk import with templates and validation (`backend/app/api/v1/endpoints/bulk_import.py`: 40+ modules including products, materials, suppliers, recipes, recipe_items, recipe_steps, qc_parameters);
  - document store with SHA-256 and ClamAV scan (`backend/app/services/document_storage_service.py:21-30,112-139`).
- **Recorded tests:** M52 gate DB suite 279/279 at 013f9d7; no-DB suite; persona matrix. All local or simulated.

### FormuLab (R&D specialist application)
- **Stack:** Tauri desktop app (Rust `apps/desktop/src-tauri/src`, React UI), shared TypeScript domain package (`packages/shared`, Zod schemas) and Python runtime (`runtime/`, PuLP/CBC optimizer, literature pipeline).
- **Persistence:** local-first. Versioned JSON documents under the data root (`apps/desktop/src-tauri/src/data_root.rs`) plus a SQLite identity DB (`rusqlite`, `apps/desktop/src-tauri/Cargo.toml:32`).
- **Size:** 1,936 tracked files (715 apps, 418 packages, 474 docs).
- **Implements:**
  - formula builder with immutable versions;
  - status workflow concept→…→pilot_approved→production_approved, where approval is human-only (`packages/shared/src/schemas/formulation.ts:59-77`, `packages/shared/src/schemas/status.ts:120-140`);
  - raw-material master with INCI/CAS/EC (`packages/shared/src/schemas/materials.ts:74-132`);
  - suppliers (`materials.ts:134-173`), append-only prices (`:181`) and inventory (`:221`);
  - cost engine with currencies, FX, packaging components and BOMs, factory cost profiles, SKU cost and snapshots (`packages/shared/src/schemas/costing.ts:23-302`);
  - lab trials (`laboratory.ts`), stability studies (`stability.ts:29-327`), regulatory rules and reviews (`regulatory.ts`), dossiers (`dossier.ts:64-485`);
  - claims, labels and artwork (`claimsLabels.ts:118-469`);
  - DOE, compatibility and safety engines;
  - supplier SDS extraction adapters;
  - Data Exchange Center with 24 CSV/Excel templates;
  - inbound DB/REST connectors (GET only; `packages/shared/src/engine/restApiConnector.ts`, `databaseConnector.ts`, `httpFetchAdapter.ts`);
  - local username/password identity with a 12-role policy (`auth.rs`, `role_policy.rs`) and backup/restore (`backup.rs`).
- **Recorded tests** (PROGRESS.md 2026-11-12, PORT-01 on main): cargo 375/375, pytest 454, shared vitest 2297/2297, desktop vitest 1799/1799. TASKS.md shows 219/219 tasks. Not re-run here.

### PackLab (packaging capture and 3D specialist application)
- **Stack:** Python core (`core/src/packlab_core`, about 200 modules), PySide6 Windows Studio (`apps/windows-studio`), SwiftUI iOS capture (`apps/ios-capture`, not built on Windows), JSON Schema contracts (`schemas/packscan/*.schema.json`, `schemas/release/*`).
- **Size:** 4,185 tracked files, of which 3,128 are coordination records; 360 test files.
- **Implements:**
  - capture transfer over a pinned local TLS link (`transfer_protocol.py`, `transfer_security.py:21-91`);
  - photogrammetry and reconstruction (OpenMVS, SAM 2.1 segmentation);
  - scale states RELATIVE / METRIC_UNVERIFIED / METRIC_VERIFIED (`reconstruction.py:37-40`);
  - Scan Master promotion (`scan_master.py:202-260`), parametric Design Model (`design_model.py`, `revolved_design_model.py`), CAD STEP/STL export (`cad_step_export.py:107`);
  - technical drawings with validation (`technical_drawing_validation.py:144,558`);
  - label zones, artwork mapping and dieline SVG (`label_artwork.py:34-398`, `label_dieline_svg.py:80`);
  - packaging asset records with field provenance (`packaging_asset.py:64-461`), packaging SKU library (`packaging_sku_library.py:27-294`, contract `packlab.packaging-sku.v1`) and component compatibility (`packaging_components.py:27-285`);
  - PCR declarations (`pcr_material_declarations.py`), capacity estimation (`capacity_estimation.py:91`), AR/Blender previews;
  - fail-closed mould-use eligibility (`mold_use_eligibility.py:163-200`).
- **Recorded tests:** TASKS.md 2026-11-29/30 records CI green and focused suites (for example "whole studio folder 576 passed"). Physical accuracy validation remains deferred (PL-0220..0224), and all owner measurements are METRIC_UNVERIFIED.

### POVU Brand Vault
- **Contents:** public asset repository, 37 files.
  - 9 character masters, 1 group sheet, 1 logo and 16 icon files.
  - Manifests `manifests/canonical_assets.json` and `manifests/approved-release-local.json` (status APPROVED_RELEASE, SHA-256 per asset).
  - Importer `tools/import_windows_assets.py`, consumer contract `docs/CONSUMER_CONTRACT.md` and 5 unit tests.
- **Test run:** I ran the 5 unit tests here with `python -B -m unittest`: 5 passed in 0.001 s. They are manifest-contract checks only.
- **Hash check:** the ERP copies `frontend/public/brand/povu-logo.png` (d602bc99…) and `frontend/public/favicon.ico` (b4f438c6…) have the same SHA-256 as the Vault manifest (computed here).

## 2. Cross-repository capability ownership and duplication (summary)

| Function | ERP | FormuLab | PackLab | Verdict |
|---|---|---|---|---|
| Formulation design, versions, R&D approval | AI formulation store (LLM, `ai.py:336-410`) | Full (versions, human-only approval) | — | **Duplicate.** FormuLab owns. Retire or redirect the ERP AI formulation generator. |
| Production recipe / BOM | Full (recipes + advanced BOM; two parallel models inside the ERP) | Draft CSV export only (`exports.ts:134-170`) | — | ERP owns. Internal ERP duplication: `recipes` drive production orders (`models/production.py:70,101`) while `advanced_boms` drive costing and compliance. |
| Raw-material master | Item identity and commercial data (`master.py:144-164`), no chemistry | Chemistry (INCI/CAS/EC, SDS) plus its own price and inventory copies | — | **Split ownership:** ERP owns identity, price and stock; FormuLab owns chemical properties. FormuLab's price/inventory are duplicates and should be fed by the ERP. |
| Supplier records | Full (portal, scorecards) | Own supplier list | Supplier id and name on packaging assets | **Duplicate.** ERP owns. |
| Product costing | Standard and actual (BOM costing, production costing, landed cost) | R&D cost engine, SKU cost snapshots | — | **Partial duplicate.** ERP owns standard/actual cost. FormuLab keeps what-if R&D estimates fed by ERP prices. |
| Packaging BOM | Advanced BOM type PACKAGING | Packaging BOM per SKU (`costing.ts:117-145`) | Compatibility graph without quantities | **Triplicate.** ERP owns quantities. PackLab owns geometry and compatibility. FormuLab reads. |
| Packaging material master | Material type PACKAGING | Packaging components with price/weight | Material presets (visual), PCR declarations | **Triplicate.** ERP owns item and price. PackLab owns technical and geometric attributes. |
| Labels, claims and artwork | brand_assets with 4 approval stages; cs_brand_profiles claims evidence; GS1 label templates | Claims, labels, artwork, reviews | Label zones, artwork mapping on 3D, dielines | **Triplicate.** Recommended split: FormuLab owns claims and regulatory label text; PackLab owns dieline and zone geometry; ERP owns the artwork release/print approval record and GS1 printing. |
| Stability, dossiers, lab R&D results | None (shelf-life module is lot expiry/retest) | Full | — | FormuLab only. ERP needs approved shelf life and dossier status. |
| QC specs and production QC results | Full | Test definitions (R&D) | Measurement thresholds | ERP owns release specs. FormuLab proposes. |
| 3D, scan, drawings, measurement | None | — | Full | PackLab only. ERP stores a reference and verified key dimensions. |
| Barcode / GTIN / SSCC / pallet hierarchy | Full GS1 | Barcode content block only | None | ERP owns. |
| Brand masters | Copies (hash-verified) | Must not use (own branding) | Planned (PL-POVU-VAULT-001..003 open) | Vault owns. |

**Functions that stay inside the ERP:**
- master data identity;
- prices, inventory and suppliers;
- production recipes, BOMs and orders;
- QC release and CoA;
- GS1;
- costing actuals;
- traceability;
- regulatory certificate and permit validity;
- artwork print release;
- NPD portfolio gating and pilot batch execution.

**Functions that stay in FormuLab:**
- formulation design, versions and R&D approval;
- chemistry, SDS and compatibility/safety;
- lab trials, stability studies and DOE;
- dossiers;
- claim evidence.

**Functions that stay in PackLab:**
- capture and reconstruction;
- Scan Master and Design Model;
- CAD and technical drawings;
- label geometry and dielines;
- capacity and measurement;
- 3D previews.

**Adapter-only work:**
- every cross-system flow below (no entity needs a new application).

**New independent application:** not justified.
- Every function above already has a home.
- The integration needs versioned exchange contracts plus an ERP-side adapter module, built on the existing bulk-import, API-key and webhook machinery.
- One optional extraction could be considered later: a shared contract package (JSON Schemas for "formulation release package v1" and "packaging specification package v1") kept in the ERP repo. That is a folder, not an application.

## 3. FormuLab ↔ ERP integration (19 entities)

**Summary:** no runtime integration exists. FormuLab can produce "ERP draft" CSV files (`packages/shared/src/engine/exports.ts:134-170`, `labExports.ts:264`, `stabilityExports.ts`). These are headed by an R&D watermark comment unless the version is `production_approved` (`exports.ts:50-57`). The ERP has no adapter for them, and the column shapes do not match the ERP recipe import:
- FormuLab: `step,phase,itemCode,description,percent,notes`;
- ERP: `product_sku,version,name,...` (`bulk_import.py:366-372`).

FormuLab reserves an `external_ref` for an ERP item code that is empty today (`runtime/pipeline/materials.py:13-14,137`; `apps/desktop/src/lib/formulationV2.ts:818`). FormuLab's inbound GET connectors could read ERP REST data, but no ERP mapping profile is configured.

| # | Entity | FormuLab evidence | ERP evidence | State | System of record | Sync direction | Approval authority |
|---|---|---|---|---|---|---|---|
| 1 | Product master | `schemas/product.ts:53-98` (ProductFamily, PackagingSku.skuCode) | `models/master.py:101-138` (sku, barcode, eTIMS codes) | ABSENT | ERP | ERP → FL (read) | ERP master-data steward |
| 2 | Raw material master | `schemas/materials.ts:74-132` (code, INCI, CAS, EC) | `models/master.py:144-164` (code, type, uom, standard_cost; no chemistry) | ABSENT | ERP for identity and commercial data; FL for chemistry | ERP → FL identity; FL → ERP chemical summary | ERP steward; R&D for chemistry |
| 3 | Supplier records | `materials.ts:134-173` | `models/master.py:68-90`, supplier portal | ABSENT (duplicate lists) | ERP | ERP → FL | Procurement |
| 4 | Chemical properties and specs | rawMaterial fields, SDS section extractors (`engine/supplierSds*.ts`), canonicalChemical | None (no CAS/INCI/SDS/GHS columns) | EXTERNAL (FL only) | FL | FL → ERP (hazard class and storage summary, SDS document) | R&D / regulatory |
| 5 | Raw material prices and inventory | `materials.ts:181-242` (append-only prices, own inventory) | `Material.standard_cost`, stock, PO prices, landed cost | ABSENT (duplicate data) | ERP | ERP → FL (read-only feed) | Procurement / finance |
| 6 | Formulation versions | `engine/versioning.ts`, immutable versions | `recipes.version` string only; no FL version id or hash | ABSENT | FL | FL → ERP (on release only) | R&D |
| 7 | Approved formulations | `formulation.ts:74-77` HUMAN_ONLY_STATUSES; `status.ts:134-140` refuses non-human approvals | `ai_formulations.is_approved` set by one click (`ai.py:392-405`); not linked to recipes | ABSENT (and duplicated) | FL | FL → ERP | FL named approver, then ERP recipe approver |
| 8 | Production recipes and BOMs | `erpDraftRecipeCsv` / `erpDraftBomCsv` (`exports.ts:139-170`) | Recipe approve (`recipes.py:167-183`); release needs APPROVED recipe (`services/production_service.py:558-566`); MPS/MRP use APPROVED only (`mps_service.py:487`, `mrp_service.py:282`); bulk import always DRAFT (`bulk_import.py:427`) | PARTIAL (manual file only, incompatible format) | ERP | FL → ERP as DRAFT | ERP production/QA approver |
| 9 | Packaging BOM references | `costing.ts:117-145` | `bom.py:35` (PACKAGING type) | ABSENT | ERP (quantities); PackLab (geometry) | ERP → FL | Packaging engineering + planning |
| 10 | Product costing | `costing.ts:216-302` (SKU cost, snapshots) | `bom_costing_service.py`, `/production-cost/*`, landed cost | ABSENT (duplicate engines) | ERP for standard/actual; FL for R&D estimate | ERP prices → FL; FL estimate → NPD record | Finance |
| 11 | Laboratory results | `laboratory.ts`, testResults; `erpLabResultDraftCsv` (`labExports.ts:264`) | QC inspections (`quality.py:216`), CoA (`:884`) | ABSENT | FL for R&D; ERP for production QC | FL → ERP summary attached to NPD/recipe | R&D lab manager |
| 12 | Quality specifications | `testDefinitions.ts` | QCSpecification with version, approve and change request (`quality_enterprise.py:233-253`) | ABSENT | ERP for release specs | FL proposes → ERP DRAFT spec | QA |
| 13 | Stability studies | `stability.ts:97-327` | None (`shelf_life` = lot expiry; `Product.shelf_life_days`) | EXTERNAL (FL only) | FL | FL → ERP (approved shelf life and retest interval) | R&D + QA |
| 14 | Regulatory dossiers | `dossier.ts:64-485` | `regulatory_certificates` (permit and certificate tracking, `regulatory_certs.py:48`) | ABSENT (complementary) | FL for dossiers; ERP for permits and certificates | FL → ERP submission status; ERP → FL permit validity | Regulatory affairs |
| 15 | Product claims and labels | `claimsLabels.ts:118-469` | brand_assets (LABEL), `cs_brand_profiles.evidence` (`brand_context_service.py:7`) | ABSENT (duplicated) | FL for claims and label text | FL → ERP approved claims; ERP marketing reads only approved | Regulatory + marketing |
| 16 | Pilot production | pilot_candidate / pilot_approved statuses | NPDPilotBatch (`npd.py:84+`); `bom_recipe_id` soft string (`npd.py:37`) | ABSENT | FL for pilot approval of formula; ERP for pilot batch execution | Bidirectional (FL approval → ERP batch; ERP outcome → FL) | R&D (formula); operations (batch) |
| 17 | Production release approvals | production_approved | Order approve (`production_service.py:520-541`), release (`:550-566`) | ABSENT (ERP does not check FL state) | ERP | FL state → ERP gate | ERP QA/production, conditional on FL production_approved |
| 18 | Change notifications | None outbound | Webhook catalogue seeded (`webhook_service.py:325-341`) but no domain code emits it; brand-assets `flag-bom-change` is manual (`brand_assets.py:349-358`); quality change requests | ABSENT | Each owner emits | Event-based | n/a |
| 19 | Traceability and audit history | Append-only provenance, runs.jsonl | `/audit/*` with integrity check; lot traceability | ABSENT (no shared key; ERP batch does not carry FL version hash) | Each system; key = FL version id + content hash on the ERP recipe and batch | FL → ERP key | n/a |

### Guarantee: unapproved FormuLab formulations never become production recipes automatically

Status today: **holds, but only because no automated path exists.** The existing defences are:

1. FormuLab refuses `pilot_approved` and `production_approved` from non-human actors (`status.ts:134-140`). Exports of non-approved versions carry the "R&D DRAFT — NOT PRODUCTION APPROVED" watermark (`exports.ts:55-57`).
2. ERP bulk-imported recipes are always created as DRAFT (`bulk_import.py:427`).
3. ERP release of a production order requires an APPROVED recipe (`production_service.py:565-566`), and planning uses only APPROVED recipes.

Weaknesses:
- The ERP recipe carries no FormuLab version id or approval proof, so an ERP approver can approve a recipe transcribed from an R&D draft.
- There is no segregation of duties on recipe approval (`crud/recipe.py:84-91`) or BOM approve/release (`bom_service.py:216-249`).
- The ERP's own LLM formulation store has a one-click approval with no approver identity (`ai.py:392-405`).

**Required for a real integration:**
- A versioned "formulation release package v1" (FL version id, content SHA-256, status, approval record id, approver and time, lines with ERP item codes, basis and units).
- The ERP adapter rejects any package whose status is not `production_approved`.
- The adapter creates a DRAFT recipe linked to the package and keeps the ERP approval as a second, independent gate (different user from the importer).
- The adapter is idempotent on (package id, hash).

## 4. PackLab ↔ ERP integration (18 items)

**Summary:**
- PackLab has no network API and no ERP export; it is a desktop application with local projects.
- The ERP has no PackLab adapter.
- The ERP document store accepts only pdf/png/jpg/txt/csv/docx/xlsx up to 25 MiB (`document_storage_service.py:21-30`; `config.py:112`), so STEP/STL/GLB/SVG packages cannot be stored in the ERP today.

| # | Item | PackLab evidence | ERP evidence | State | System of record |
|---|---|---|---|---|---|
| 1 | Product and SKU identifiers | `packaging_sku_library.py:150-160` (sku_id, contract `packlab.packaging-sku.v1`) | `Product.sku` / `barcode` (`master.py:119-120`) | ABSENT (no mapping field) | ERP sku; PackLab stores the ERP sku as external key |
| 2 | Packaging material master | `starter_material_catalog.py:28-85`, packaging_asset base_material | Material type PACKAGING (`master.py:54-57`); FL `packagingComponentSchema` (`costing.ts:86`) | ABSENT (three copies) | ERP item; PackLab technical attributes |
| 3 | Packaging suppliers | `packaging_asset.py:355-461` (supplier id/name with SUPPLIER_FACT provenance) | Supplier master | ABSENT | ERP |
| 4 | Packaging specifications | `packaging_asset.py:87-105` (volume, neck finish, closure, weight); dossier PDF `packaging_dossier_pdf.py:59` | `qc_specifications` (material scope) | ABSENT | PackLab for geometry; ERP for incoming QC spec |
| 5 | Dimensions, weight, volume | `bounding_dimensions.py:51-52,157-167` (mm vs mm_unverified), `capacity_estimation.py:91` | `Product.weight_kg`; GS1 `net_weight_g` / `net_volume_ml` (`gs1.py` ProductGS1Config); no dimensions | ABSENT | PackLab (verified only); ERP stores the released values |
| 6 | 3D model / digital twin references | `scan_master.py:202-260`, `design_model.py`, `cad_step_export.py:107`, `ar_preview.py:41` | None; the document store refuses 3D types | ABSENT | PackLab; ERP holds reference URI + SHA-256 |
| 7 | Bottle/cap/label/carton relationships | `packaging_components.py:191-285`, assembly graph | Advanced BOM packaging lines | ABSENT | PackLab for compatibility; ERP for BOM quantities |
| 8 | Packaging BOMs | No quantities | `bom.py:35`; FL `costing.ts:124` | ABSENT | ERP |
| 9 | Packaging cost | None | `AdvancedBOM.total_packaging_cost`; FL component prices | ABSENT | ERP |
| 10 | Artwork and label versions | `label_artwork.py:34-398` (revision digests), `label_dieline_svg.py:80` | brand_assets version chain (`brand_assets.py` version / previous_version_id) | ABSENT | Split: PackLab dieline and zone geometry; ERP print release record |
| 11 | Approved engineering drawings | `technical_drawing*.py`, validation `technical_drawing_validation.py:144`; **no approved or released drawing state exists** | Generic documents with approve (`/documents/{id}/approve`) | ABSENT | PackLab after a release state is added |
| 12 | Barcode and QR identifiers | None | GS1 GTIN, SSCC, templates, printers (`gs1.py:78-286`) | ERP IMPLEMENTED; no PackLab barcode-zone check | ERP |
| 13 | Palletization | None | `cartons_per_pallet` hierarchy and SSCC pallets (`gs1.py:96-184`); "packaging optimizer" is only a completeness check (`gs1_service.py:853-878`) | PARTIAL (ERP counts only; no pattern optimizer) | ERP |
| 14 | Container loading | None | None (`/containers` is returnable packaging) | ABSENT | ERP (logistics) |
| 15 | Packaging quality specs | `acceptance_thresholds.py:194`, measurement uncertainty | QC specs and incoming QC | ABSENT | ERP |
| 16 | Packaging change approvals | Project revisions with digests; no approval workflow | brand_assets stages (see DEFECT G-03); quality change requests | ABSENT | ERP change control, with PackLab revision as evidence |
| 17 | Production line compatibility | Assembly clearance only | Work centres and routings (bulk import), machine registry | ABSENT | ERP |
| 18 | Brand Vault integration | Planned only: PL-POVU-VAULT-001..003 open (PackLab `TASKS.md:980-982`) | Done by byte-identical copies (`coordination/brand-vault/VAULT_ROLLOUT_2026-11-26.md`); hashes match today | PackLab PLANNED; ERP IMPLEMENTED (static) | Vault |

### Guarantee: unvalidated scans and meshes never become approved engineering specifications

Status today: **enforced inside PackLab; no ERP path exists.**
- Scale state is explicit: RELATIVE / METRIC_UNVERIFIED / METRIC_VERIFIED (`reconstruction.py:37-40`).
- METRIC_VERIFIED is never produced by reconstruction itself (`backend_benchmark.py:252-253`).
- Acceptance requires METRIC_VERIFIED plus a scale provenance id (`acceptance_thresholds.py:194`).
- Units print as `mm_unverified` (`bounding_dimensions.py:51`).
- Mould-use eligibility is fail-closed and never authorizes (`mold_use_eligibility.py:163-200`); physical benchmark evidence is deferred (PL-0220..0224).
- Owner scan merges are labelled OWNER_CONFIRMED_UNVERIFIED / METRIC_UNVERIFIED (PackLab `TASKS.md` status, PR #58).

Gaps:
- PackLab has no "engineering released" state at all. "Approved specification" does not exist yet as a concept and must be added: human approval, METRIC_VERIFIED only, physical-validation evidence id.
- Any future ERP import must reject METRIC_UNVERIFIED or RELATIVE values for specification fields. It should accept them only as clearly labelled reference attachments.

## 5. Brand Vault integration

- **ERP:** consumes byte-identical copies.
  - Login logo, favicon, PWA icons and service-worker cache v2 are in place (`frontend/src/app/layout.tsx:18`).
  - The CMS theme logo must reference an approved asset (`backend/app/api/v1/endpoints/cms_layout.py:42`).
  - SHA-256 of the logo and favicon match the Vault manifest today.
  - There is no automated pinned-hash test in the ERP repo (the consumer contract asks consumers to fail closed on a changed SHA).
- **Name clash:** the ERP's internal "Brand Vault" (`brand_assets` table, `brand_context_service.py:6`) is a separate DAM, not synchronized with the Vault repo.
- **PackLab:** planned only.
- **FormuLab:** excluded by contract (`docs/CONSUMER_CONTRACT.md`).
- **Vault documentation drift:** README "Ingestion status: BLOCKED_LOCAL_SOURCE … no binary brand files in this repo yet" and TASKS BV-003..BV-032 still open, although binaries and an APPROVED_RELEASE manifest are committed.

## 6. Technical integration audit

Legend: **D** = DEFECT (existing behaviour wrong or unsafe); **I** = IMPROVEMENT (proposed architecture).

1. **API contracts.**
   - ERP: OpenAPI 3,969 operations under `/api/v1`, plus GraphQL schema (`/developer/graphql/schema`).
   - FormuLab: Tauri commands only, no network API.
   - PackLab: JSON Schema file contracts (`schemas/packscan`), `packlab.*.v1` contract ids, no network API.
   - I: define two versioned exchange contracts (formulation release v1, packaging spec v1) plus an ERP read contract for master data.
2. **REST endpoints and event interfaces.**
   - ERP REST is rich. The webhook catalogue (`webhook_service.py:325-341`) advertises `production_order.completed`, `quality.inspection_failed`, `invoice.approved` and others, but nothing emits them; only a superuser `POST /webhooks/events/publish` does (`webhooks.py:160-170`).
   - **D (G-05):** advertised events never fire.
   - I: transactional outbox for recipe/BOM/spec/product changes.
3. **Authentication, SSO, RBAC.**
   - ERP: JWT, SAML and OIDC SSO (`/api/v1/sso/*`), MFA, RBAC with route guards (`core/route_guard.py`).
   - FormuLab: local SQLite identity, 12 roles, no SSO.
   - PackLab: none (single-user desktop).
   - I: FormuLab and PackLab keep local auth. Approvals exported to the ERP carry the approver identity, mapped to an ERP user by e-mail or employee id. ERP SSO for staff later.
4. **Service-to-service authorization.**
   - ERP scoped API keys `read|write|admin` with rate limits (`api_portal.py:28-92`). No OAuth client_credentials issuance.
   - I: per-application API keys with write scope limited to the import endpoints. Add per-module scopes (today write is global).
5. **Shared identifiers and mapping.** None. FormuLab `external_ref` is reserved but empty; PackLab `sku_id` is independent; ERP has no external-id columns on Material/Product/Recipe. I: crosswalk table in the ERP, or `external_refs` JSON on the masters.
6. **Database ownership.** Each system owns its own store (Postgres/RLS; JSON + SQLite; project files). No direct cross-database access found. I: keep it that way and never write into another app's store.
7. **Schema versioning.**
   - ERP: Alembic migrations, `/api/v1`, event-definition versions.
   - FormuLab: `schemaVersion` on every document plus migration runner (`engine/migrations.ts`).
   - PackLab: contract ids `*.v1` and JSON Schemas.
   - I: version the exchange packages independently.
8. **Data contracts.** Absent cross-repo. FormuLab "ERP draft" CSVs are explicitly not any ERP's format (`exports.ts:135-138`). I.
9. **Units and decimal precision.**
   - ERP: UOM enum PCS/KG/G/L/ML/BOX/CARTON/PALLET (`master.py:35-43`); Numeric(14,4) costs and Numeric(14,3) quantities; BOM basis PER_100KG/PERCENTAGE (`bom.py:59-65`). No length units, no dimension fields.
   - FormuLab: exact decimal strings and % w/w per basis batch kg.
   - PackLab: float mm with scale state.
   - I: package carries explicit unit plus verification state. The ERP needs mm/cm and dimension fields for packaging.
10. **Currency handling.**
    - ERP: KES base with `standard_cost_currency` and FX in finance.
    - FormuLab: own currencies and user-controlled exchange rates (`costing.ts:23-62`).
    - I: ERP FX rates feed FormuLab.
11. **Idempotency.**
    - ERP: Idempotency-Key on selected endpoints (finance payments `finance.py:1582-1779`, inventory `inventory.py:310`, inbound webhooks `webhooks.py:407`). Not on recipe/BOM/product create.
    - FormuLab: import preflight with crosswalk conflict detection (FVL04 doc).
    - I: idempotent package import keyed by package id and hash.
12. **Duplicate prevention.**
    - ERP: unique codes and SKUs, (product, version) unique on recipes (`recipe.py:22`), master duplicate detection (M03 tests PASS).
    - FormuLab: CROSSWALK_CONFLICT preflight.
    - Cross-system none. I.
13. **Offline operation.** FormuLab and PackLab are fully offline desktop apps; ERP is a server. I: file-package exchange (signed ZIP or JSON + SHA-256 manifest) as the first transport. This suits the pre-factory reality.
14. **Conflict resolution.** None cross-system. I: single writer per attribute (data ownership matrix), last-approved-version wins, conflicts land in an ERP review queue.
15. **Synchronization retries.** ERP outbound webhook retry, DLQ and replay exist (`reliability_service.py:209-219`). No FormuLab or PackLab sync jobs. I.
16. **Failure recovery.** ERP DR runbook and tooling (`docs/DISASTER_RECOVERY.md`, `scripts/dr/dr.py`); FormuLab backup/restore (`backup.rs`); PackLab immutable revisions. No cross-system reconciliation. I.
17. **Audit logging.**
    - ERP `/audit/*` with integrity check; FormuLab append-only provenance; PackLab digests.
    - **D (G-03):** brand-asset stage approval stores the approver as a free-text name (`brand_assets.py:225`).
    - **D (G-04):** ERP AI-formulation approval records no approver at all (`ai.py:404`).
    - **D (G-02):** BOM UNDER_REVIEW transition never records `reviewed_by_id` (`bom_service.py:226-227`).
18. **File and 3D asset transfer.**
    - ERP document store whitelist excludes STEP/STL/GLB/SVG/ZIP/JSON; 25 MiB cap.
    - PackLab iPhone→Studio transfer uses pinned TLS on the LAN.
    - I: ERP stores 3D assets as references (URI + SHA-256 + size), or adds an allow-listed asset type with a size policy.
19. **Security and secrets management.**
    - ERP: Fernet-encrypted provider secrets; keys excluded from backups (DR doc).
    - FormuLab: `credential_store.rs`.
    - PackLab: secrets policy doc.
    - I: integration API keys stored in the OS credential store on desktop clients.
20. **Backup and restore.** ERP `pg_dump` with checksums and key fingerprints; FormuLab `.formulab-backup` ZIP; PackLab no app-level backup found (projects on disk). I: PackLab backup.
21. **Contract testing.** None across repos. FormuLab export tests exist (`exports.test.ts:87-102`) but are not checked against the ERP import schema. I: shared golden fixtures tested in both repos.
22. **Deployment architecture.** ERP docker-compose (dev/LAN/staging/prod, not deployed live); FormuLab Windows installer (unsigned); PackLab Windows EXE (OwnerDev; installer publication blocked, PL-0350). I: ERP as the hub; desktop apps as clients over HTTPS with API keys once the ERP is hosted.
23. **Integration observability.** ERP `/health`, `/ready`, `/live`, `/metrics`, webhook dashboard and dead-letter; desktop apps only have local diagnostics. I: import-run history in the ERP (bulk-import history already exists: `/bulk-import/history`).

### Additional control gaps found (ERP side)

- **G-03 (D).** Brand-asset approval stages (R&D, Regulatory, Marketing, Print):
  - Any user holding an approval right in marketing, campaigns, brand_spend, social_media, quality or qms passes the module guard (`core/route_guard.py:31`).
  - The handler does not bind a stage to a role (`brand_assets.py:200-241`). The route_guard comment says "quality signs regulatory stages", but that is not enforced per stage.
  - The last stage moves the asset to PRINT_READY.
- **G-01 (I, high risk).** No segregation of duties on recipe approve (`crud/recipe.py:84-91`) or BOM approve/release (`bom_service.py:216-249`): one user with all rights can create, approve and release.
- **G-06 (D, docs).** Brand Vault README and TASKS stale versus the committed release.
- **Internal ERP duplication:** `recipes` (drive production orders) versus `advanced_boms` (costing and compliance). Both versioned, no link. One must be declared master and the other derived.

## 7. Recommended target architecture (concise)

ERP = hub and system of record for:
- identities, master data, suppliers, prices, stock, costing;
- production recipes, BOMs and orders, QC release, GS1, traceability;
- permits and certificates, artwork print release.

FormuLab = system of record for:
- formulation versions, chemistry, R&D lab, stability, dossiers, claims.

It publishes "formulation release package v1" only for `production_approved` versions. The ERP imports it as a DRAFT recipe/BOM linked by version id and hash; a second, independent ERP approval follows.

PackLab = system of record for:
- capture, geometry, design model, drawings, label geometry.

It publishes "packaging spec package v1" only for human-released METRIC_VERIFIED revisions, after a new release state is added in PackLab. The ERP stores the released values plus 3D references.

Brand Vault = system of record for brand masters. Consumers pin by commit and SHA-256 and test it.

Transport:
- Phase 1: signed file packages plus the ERP import API, works offline.
- Phase 2: HTTPS push with scoped API keys and ERP outbox webhooks back to clients.

No new application.

## 8. Capabilities owned by or shared with the specialist repositories (44 rows from the 590 matrix)

| ID | Capability | Status | Maturity | Responsible repo | Bucket | Recommended action |
|---:|---|---|---:|---|---|---|
| 051 | Formulation Management | IV | 7 | FormuLab | INTEGRATION_ONLY | Keep FormuLab as formula system of record; retire or relabel ERP ai/formulations as an idea generator; add versioned approved-formula export contract |
| 052 | Chemical Database | EX | 7 | FormuLab | INTEGRATION_ONLY | Keep in FormuLab; expose CAS/INCI/hazard summary to ERP via raw-material sync adapter |
| 053 | Raw Material Intelligence | EX | 7 | FormuLab | FORMULAB | Keep in FormuLab; send approved material technical summary to ERP |
| 054 | AI Formulation Assistant | IV | 7 | FormuLab | FORMULAB | Consolidate on FormuLab assistant; ERP links out or shows FormuLab results read-only |
| 055 | Scientific Literature Analyzer | EX | 7 | FormuLab | NONE | Keep in FormuLab |
| 056 | Patent Intelligence | PA | 3 | FormuLab | FORMULAB | Low priority; if needed extend FormuLab literature pipeline with patent metadata |
| 057 | Formula Cost Optimizer | EX | 7 | FormuLab | INTEGRATION_ONLY | Feed ERP purchase prices and stock into FormuLab via read API |
| 058 | Chemical Compatibility | EX | 7 | FormuLab | FORMULAB | Keep in FormuLab |
| 059 | Stability Study Management | EX | 7 | FormuLab | INTEGRATION_ONLY | Keep in FormuLab; sync approved shelf life to ERP shelf-life config |
| 060 | Sample Management | PA | 4 | FormuLab + fmcg-erp-system | FORMULAB | Add sample register to FormuLab laboratory module (not ERP) |
| 061 | ELN | EX | 7 | FormuLab | FORMULAB | Keep in FormuLab; add reviewer sign-off if multi-user lab starts |
| 062 | LIMS | PA | 6 | fmcg-erp-system + FormuLab | ERP_IMPROVEMENT | Extend ERP QC with sample login and worklists; keep R&D lab in FormuLab |
| 063 | SDS Management | PA | 4 | FormuLab + fmcg-erp-system | FORMULAB | Author product SDS in FormuLab from formula+hazard data; ERP stores issued SDS per SKU and serves to customers |
| 064 | GHS Classification Assistant | PA | 3 | FormuLab | FORMULAB | Add mixture classification to FormuLab safety engine |
| 066 | PLM | PA | 4 | fmcg-erp-system + FormuLab + PackLab | INTEGRATION_ONLY | Do not build a new PLM; add cross-repo IDs and change notifications so ERP product record links FormuLab and PackLab revisions |
| 068 | Formulation Version Control | IV | 7 | FormuLab | INTEGRATION_ONLY | Carry FormuLab version id/hash on ERP recipe on import |
| 069 | Competitor Formula Analysis | EX | 7 | FormuLab | NONE | Keep in FormuLab |
| 070 | Fragrance Management | PA | 2 | FormuLab | FORMULAB | Add fragrance allergen/IFRA data to FormuLab material master |
| 071 | Regulatory Ingredient Checker | EX | 7 | FormuLab | EXTERNAL_DEPENDENCY | Keep in FormuLab; regulatory expert verifies rule set |
| 072 | Pilot Production Management | PA | 4 | fmcg-erp-system + FormuLab | ERP_IMPROVEMENT | Link NPD pilot batch to ERP production order type PILOT with FormuLab version reference |
| 074 | DOE | EX | 7 | FormuLab | NONE | Keep in FormuLab |
| 075 | Product Efficacy Testing | PA | 4 | FormuLab | FORMULAB | Link FormuLab efficacy results to claim evidence (claims.ts already supports evidence) |
| 076 | Packaging Lifecycle Management | PA | 5 | PackLab + fmcg-erp-system | INTEGRATION_ONLY | Define PackLab packaging SKU revision export to ERP packaging material + BOM line |
| 077 | 3D Packaging Scanner | IV | 7 | PackLab | PACKLAB | Complete physical benchmark (caliper) and device build before using scans as engineering data |
| 078 | Photogrammetry Software | IV | 7 | PackLab | PACKLAB | Keep in PackLab |
| 079 | Packaging CAD Integration | IV | 7 | PackLab | INTEGRATION_ONLY | Publish approved drawing revision id/hash to ERP packaging material |
| 080 | Parametric Bottle Designer | IV | 7 | PackLab | PACKLAB | Keep in PackLab |
| 081 | Packaging Measurement | IV | 7 | PackLab | PACKLAB | Run physical accuracy benchmark; only METRIC_VERIFIED values may flow to ERP specs |
| 082 | Label Design Studio | PA | 5 | PackLab + FormuLab | PACKLAB | Keep artwork creation in external design tool; PackLab places, FormuLab supplies regulated text |
| 083 | Dieline Generator | PA | 5 | PackLab | PACKLAB | Extend PackLab with carton dielines if cartons are designed in-house |
| 086 | Carton Designer | MI | 0 | PackLab | EXTERNAL_DEPENDENCY | Use packaging supplier's carton design service; add carton dimensions record in ERP; only extend PackLab if in-house design needed |
| 090 | Packaging Mockup Generator | IV | 7 | PackLab | PACKLAB | Keep in PackLab; ERP DAM stores approved renders |
| 092 | Label Compliance Checker | IV | 7 | FormuLab | FORMULAB | Use FormuLab checker for home/personal care; hide food allergen label checks unless food lines start |
| 093 | Packaging Material Database | PA | 4 | fmcg-erp-system + PackLab | ERP_IMPROVEMENT | Add packaging spec attributes to ERP material via quality spec (ID 65) fed from PackLab verified dimensions |
| 095 | Packaging Sustainability Analyzer | PA | 2 | PackLab | ERP_IMPROVEMENT | Compute packaging weight per SKU in ERP from BOM and feed EPR (ID 497); no new app |
| 112 | Microbiology Lab Management | PA | 3 | fmcg-erp-system + FormuLab | ERP_IMPROVEMENT | Add micro test type with incubation/pending status to ERP QC |
| 316 | DAM | IV | 8 | fmcg-erp-system + POVU-Brand-Vault | INTEGRATION_ONLY | Import the Brand Vault release manifest (SHA-checked) into brand_assets as read-only masters; pick one ERP asset store. |
| 317 | Brand Guidelines Portal | PA | 4 | POVU-Brand-Vault + fmcg-erp-system | INTEGRATION_ONLY | Publish guidelines as a gated CMS site using existing CMS + Vault assets. |
| 319 | Brand Asset Distribution | IV | 7 | fmcg-erp-system + POVU-Brand-Vault | ERP_IMPROVEMENT | Add per-recipient share links with expiry (pattern exists in sales_docs share). |
| 322 | Product Photography Studio | PA | 4 | fmcg-erp-system + PackLab | PACKLAB | Use PackLab renders for pre-launch visuals; add SKU shot list in DAM later. |
| 323 | Virtual Product Studio | EX | 6 | PackLab | INTEGRATION_ONLY | Integration-only: push approved PackLab renders into ERP DAM with provenance. |
| 326 | Mascot Content Studio | PA | 2 | POVU-Brand-Vault | INTEGRATION_ONLY | Use ERP content/media studio with Vault masters as locked references; drafts need owner approval. |
| 424 | Competitor Packaging Analysis | MI | 0 | unassigned (PackLab candidate) | PACKLAB | If needed, PackLab measurement of competitor packs; ERP stores reference only. |
| 521 | Product Registration | PA | 4 | fmcg-erp-system + FormuLab | INTEGRATION_ONLY | Dossier content in FormuLab; ERP keeps registration status/expiry via adapter |

## 9. Limitations
- FormuLab and PackLab were not launched. Their tests were not re-run; the recorded results come from FormuLab PROGRESS.md (2026-11-12) and PackLab TASKS.md (2026-11-29/30). The Brand Vault unit tests were run: 5 passed.
- The PackLab iOS capture app was never built on this machine.
- The FormuLab working tree holds 3 uncommitted owner changes, which were read but not used as evidence of committed behaviour.
