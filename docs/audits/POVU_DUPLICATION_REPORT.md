# POVU duplication report

**Audit date:** 2026-11-30. Commits audited:

| Repository | Commit |
|---|---|
| ERP | `9fd3abd` |
| FormuLab | `dbe64bb` |
| PackLab | `f8cf9ae` |
| Brand Vault | `2e910f6` |

**Companion files:**
- Evidence for each capability: `POVU_590_ERP_MATRIX.csv`.
- Ownership decisions: `POVU_DATA_OWNERSHIP_MATRIX.csv`.

A duplicate here means two code paths that hold or decide the same business fact. Two screens over the same data are not duplicates. For every item the report gives where it lives, the risk, and the recommendation; nothing has been changed.

## 1. Cross-repository duplicates

| # | Function | ERP | FormuLab | PackLab | Risk | Recommendation (owner) |
|---|---|---|---|---|---|---|
| X1 | Formulation design and approval | LLM "AI formulation" store with one-click approval and no approver (`backend/app/api/v1/endpoints/ai.py:336-410`) | Full: immutable versions, human-only approval (`packages/shared/src/schemas/status.ts:120-140`) | — | Two sources of "approved formula"; the ERP one has no audit trail | **FormuLab owns.** Retire the ERP generator, or turn it into a read-only link to FormuLab. |
| X2 | Supplier records | Supplier master, portal and scorecards (`backend/app/models/master.py:68-90`) | Own supplier list (`packages/shared/src/schemas/materials.ts:134-173`) | Supplier id/name on packaging assets (`packaging_asset.py:355-461`) | Divergent supplier identity | **ERP owns**; FormuLab and PackLab read ERP supplier ids. |
| X3 | Raw-material prices and inventory | Standard cost, stock, PO prices, landed cost | Append-only prices and own inventory (`materials.ts:181-242`) | — | R&D costs drift from the real cost | **ERP owns**, with a read-only feed to FormuLab. |
| X4 | Product costing | BOM costing, production costing, landed cost | SKU cost engine and snapshots (`costing.ts:216-302`) | — | Two "product cost" numbers | ERP owns standard and actual cost. FormuLab keeps what-if estimates, labelled as estimates and fed by ERP prices. |
| X5 | Packaging BOM | Advanced BOM type PACKAGING (`backend/app/models/bom.py:35`) | Packaging BOM per SKU (`costing.ts:117-145`) | Component compatibility graph without quantities (`packaging_components.py:191-285`) | Three structures with no shared id | ERP owns quantities. PackLab owns geometry and compatibility. FormuLab reads. |
| X6 | Packaging material master | Material type PACKAGING | Packaging components with price/weight (`costing.ts:86`) | Material presets and PCR declarations | Same | ERP owns the item and its price. PackLab owns the technical and geometric attributes. |
| X7 | Labels, claims and artwork | `brand_assets` with 4 approval stages; `cs_brand_profiles` claims evidence; GS1 label templates | Claims, labels, artwork and reviews (`claimsLabels.ts:118-469`) | Label zones, artwork mapping and dielines (`label_artwork.py:34-398`) | A label could be approved in one place and printed from another | FormuLab owns claims and regulatory label text. PackLab owns dieline and zone geometry. ERP owns the print-release record and GS1 printing, after the stage-role defect (D4) is fixed. |
| X8 | Product / QC specifications | QC specifications with versions and change requests (`backend/app/api/v1/endpoints/quality_enterprise.py:233-253`) | Finished-product specs and test definitions | Measurement thresholds | Mismatched release specifications | ERP owns release specifications. FormuLab and PackLab propose; the ERP creates a DRAFT spec. |
| X9 | Formulation version control | Recipe `version` string only | Versioning engine (`engine/versioning.ts`) | — | No link between an ERP recipe and an R&D version | FormuLab owns versions. The ERP recipe stores the FormuLab version id and content hash. |
| X10 | AI formulation / regulatory label check | Food-oriented allergen and nutrition label checks | Claims and label consistency for home care | — | Wrong rule set for POVU products | FormuLab owns the home-care label and claims rules. Keep the ERP allergen module only where it applies. |
| X11 | Brand masters | ERP internal "Brand Vault" = the `brand_assets` DAM (`backend/app/services/brand_context_service.py:6`) plus byte-identical copies of the logo and favicon | Excluded by contract | Planned (PL-POVU-VAULT-001..003) | A name clash, and a second DAM that the Vault repo does not know about | The Vault repo owns brand masters, consumed by SHA-256. Rename the ERP DAM to "Marketing asset library" in documentation. |

## 2. Duplicates inside the ERP

| # | Function | Parallel implementations | Risk | Recommendation |
|---|---|---|---|---|
| E1 | Production recipe vs BOM | `recipes` (drive production orders, `backend/app/models/production.py:70,101`) and `advanced_boms` (drive costing and compliance), both versioned with no link | Costing and compliance can be computed on a structure production does not use | Declare one master (recommended: advanced BOM with type FORMULA/PACKAGING) and derive the other, or add a mandatory link. |
| E2 | Downtime | Four endpoint families: production, production-adv, shop-floor, machine-ops | Inconsistent OEE and MTBF inputs | Single downtime event table; the other modules read it. |
| E3 | Work / production orders | Parallel order models in production, production-advanced and production-execution | Orders can diverge | Consolidate on the execution model; keep the others as views. |
| E4 | Targets | Field daily targets, commission targets and CRM quotas are three stores | Conflicting targets for the same rep | One target model with type and period. |
| E5 | Trips | Fleet trips vs delivery trips | Double entry for drivers | Delivery trip references the fleet trip. |
| E6 | Maintenance | Fleet maintenance is separate from CMMS work orders | Vehicle costs missing from the maintenance analytics | Vehicles become CMMS assets. |
| E7 | Marketing assets | The `brand_assets` table, marketing-creative documents and the M51 media store | Assets approved in one store and used from another | One asset store with typed views. |
| E8 | Legacy marketing modules | Legacy campaigns, trade spend, social-media records and the manual ad-performance/ROAS page overlap the newer studio, TPM, social and ads modules | Users enter data twice; reports disagree | Mark the legacy pages read-only and migrate the data. |
| E9 | M-Pesa | `backend/app/services/mpesa_service.py` and `backend/app/services/mpesa_daraja_service.py` (delegation tested, but two entry points) | Divergent callback handling | One Daraja client and one transaction model. |
| E10 | Spare parts | Spare-part stock kept outside the main stock ledger | Valuation and reorder gaps | Spares become stock items in a maintenance store location. |

## 3. Not duplicates (checked)
- **PackLab "digital twin" vs ERP Digital Twin (45).** PackLab's is packaging geometry, not a factory twin, so there is no overlap.
- **ERP shelf-life vs FormuLab stability.** The ERP tracks lot expiry and retest; FormuLab runs stability studies. They are complementary: FormuLab should push the approved shelf life to the ERP.
- **ERP regulatory certificates vs FormuLab dossiers.** The ERP holds permit validity; FormuLab holds dossier content. They are complementary.
- **ERP GS1 vs any other repo.** Only the ERP implements GTIN/SSCC, so there is no duplicate.

## 4. Summary
- Cross-repo duplicates: 11. Internal ERP duplicates: 10.
- None of them justifies a new application. Each is resolved by:
  - a single-writer ownership rule (see `POVU_DATA_OWNERSHIP_MATRIX.csv`);
  - a versioned exchange package and an ERP import adapter;
  - internal consolidation inside the ERP.
