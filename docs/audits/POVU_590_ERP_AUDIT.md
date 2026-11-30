# POVU 590-capability ERP audit

**Audit date:** 2026-11-30. **Type:** audit only. No application code, TASKS.md, AGENTS.md or CLAUDE.md was changed.

**Machine-readable twins:**
- `POVU_590_ERP_MATRIX.csv` and `POVU_590_ERP_MATRIX.json`: one row per capability, with every field the owner asked for.
- `POVU_CROSS_REPO_INTEGRATION_AUDIT.md`, `POVU_DATA_OWNERSHIP_MATRIX.csv`, `POVU_INTEGRATION_GAP_MATRIX.csv`, `POVU_DUPLICATION_REPORT.md`, `POVU_NEW_PROJECT_RECOMMENDATIONS.md`
- `POVU_ERP_EXECUTIVE_SUMMARY_TR.md` (Turkish).

> **Evidence caveat.** Every "verified" result here is local evidence: a disposable PostgreSQL, a synthetic POVU seed, provider simulators and emulated phone viewports. No result is live production validation. POVU has no running factory, staff, products, customers, distributors, ad accounts, Shopify store, corporate mail or phone provider, and none were invented.

## 1. Repository synchronization record

| Repository | Audited commit | Equal to origin/main after `git fetch` | Working tree |
|---|---|---|---|
| fmcg-erp-system | `9fd3abd6bfc641fe49742a9fba3b27a6dfb84e54` | yes | Uncommitted work of another agent in ~136 paths (frontend/e2e, frontend/src, backend/app, backend/scripts, coordination/milestones/M52). Not staged, reverted or modified. |
| FormuLab | `dbe64bbea26de8bcfd78d3e4a1256d417cdbd58d` | yes | 3 owner changes (`formulas/index.json` modified; `project-control/codex/owner-answers.jsonl` and `reports/` untracked). Read only. |
| PackLab | `f8cf9ae1edcbee9c5ec832b01f3b40d2e2f38aa6` | yes | Clean. It contains a `.claude/worktrees/audit-590` folder from another session; not touched. |
| POVU-Brand-Vault | `2e910f6ee5a39afef98b636a1fac806c4f6b5f81` | yes | Clean |

- **How synchronization was done:** only `git fetch`. No pull, reset, stash or checkout, and no GitHub Actions workflow was triggered.
- **Instructions read:** AGENTS.md, CLAUDE.md and TASKS.md.
- **Code state:** the audit reads the committed code plus the other agent's uncommitted edits present in the working tree. Where that matters, it is said; for example, the payroll endpoint has a one-line uncommitted list-limit change.

## 2. Method

### 2.1 Evidence sources
- **Code.** Each capability was checked against the actual code, with `path:line` references in the matrix. File names, navigation entries, README text and TASKS marks were not accepted as evidence. Redirect stubs and placeholder pages count as an absent UI.
- **Live OpenAPI.** The running local backend (`http://127.0.0.1:8262/api/v1/openapi.json`) exposes **3,969 operations on 3,204 paths**. The models hold **1,008 tables**, and the frontend has **869 Next.js page routes**.
- **Tests run during this audit.** The no-DB backend suite ran: `python -m pytest tests -q -p no:cacheprovider` gave **2,302 passed, 960 skipped, 0 failed, exit 0**, in 339 s.
  - The expected figure was 2,304 passed. The two-test difference was not investigated; it most likely comes from the other agent's uncommitted tree.
  - DB-gated suites were not run, by session rule.
- **Recorded DB-gated run.** The M52 gate run at `013f9d7` passed 278/279 files; the one failure (tenancy test fixture) was fixed and re-ran 1/1 PASS, per `coordination/milestones/M52/gate/GATE_REPORT.md`. That commit is 70 commits older than the audited HEAD.
- **Recorded runtime UI evidence.** The M52 persona matrix covers 91 personas, 384 screens, desktop and phone viewports, and EN/SW/TR (`coordination/milestones/M52/personas/`). Its cells were tallied per screen, tab and action:
  - 60,330 PASS, 126 FAIL and 3,204 BLOCKED cells, per `COVERAGE_AUDIT.md`;
  - about 55k PASS cells come from commits older than f7a6743;
  - screenshots exist locally but are git-ignored, so they are not committed.
- **Ads, social and audience.** These used the simulator matrix `SOCIAL_ADS_MATRIX.*`, in English only by owner decision. Provider facts come from `coordination/milestones/M48/CAPABILITY_MATRIX.md` (official docs, checked 2026-11-26).
- **Other repositories.** FormuLab, PackLab and Brand Vault were read only. Their test results come from their own recorded evidence:
  - FormuLab `PROGRESS.md`/`TASKS.md`, 2026-11-12;
  - PackLab `TASKS.md`, 2026-11-29/30;
  - the Brand Vault unit tests were run here: 5 passed.
- **Kenya facts.** These were checked on official web pages on 2026-11-30; see Appendix A, where every fact that could not be confirmed is marked UNVERIFIED.
- **Signed-in pages.** These were not re-opened during this audit: the credentials of the running stack were deliberately not used. Runtime evidence for those pages is the recorded persona matrix.

### 2.2 Status definitions (exactly one per capability)

| Status | Meaning |
|---|---|
| IMPLEMENTED_VERIFIED | The core exists end to end in the responsible repo: logic, persistence, API, and a UI where a UI is inherent. Recorded passing evidence also exists: a DB-gated test, a no-DB test, or persona ALLOW PASS cells. |
| IMPLEMENTED_UNVERIFIED | The core exists end to end, but no passing test or runtime evidence was found. |
| PARTIAL | Real code exists, but the commonly understood core scope is substantially incomplete. |
| PLANNED_ONLY | There is no code, only a TASKS.md/PLANS.md row. |
| MISSING | There is no code and no plan. |
| EXTERNAL_ONLY | It is implemented outside the ERP (FormuLab, PackLab, Brand Vault or third party), and the ERP has no own implementation beyond hooks. |
| NOT_APPLICABLE | It does not apply to POVU. Not used: every capability has some relevance. |
| UNKNOWN | It could not be determined. Not used. |

### 2.3 Maturity scale (0-10)

| Score | Meaning |
|---|---|
| 0 | Nothing |
| 1 | Planned or documented only |
| 2 | Schema, model or stub only |
| 3 | Partial backend logic, no usable UI |
| 4 | Backend and API for the core; UI absent or a placeholder |
| 5 | Backend, API and UI for the core flows; no test evidence |
| 6 | Score 5 plus automated tests that exist but have no recorded passing run |
| 7 | Score 5 plus tests passing in a recorded run |
| 8 | Score 7 plus persona UI PASS evidence with RBAC |
| 9 | Score 8 plus provider contract or simulator tests including failure paths; only real-world activation is left |
| 10 | Validated live in production. Nobody can score 10 today. |

How the scale is applied:
- **Score ranges per status:**
  - IMPLEMENTED_VERIFIED: 7 or more
  - IMPLEMENTED_UNVERIFIED: 4-6
  - PARTIAL: 2-6
  - PLANNED_ONLY: 1
  - MISSING: 0
- **EXTERNAL_ONLY rows** are scored on the external implementation.
- **UNKNOWN and NOT_APPLICABLE** would receive no score; neither status occurs.
- **Complexity** is the remaining work to reach maturity 9:

| Size | Effort |
|---|---|
| XS | under 1 day |
| S | 1-3 days |
| M | 1-2 weeks |
| L | 2-6 weeks |
| XL | over 6 weeks |

- **Verification basis.** For IMPLEMENTED_VERIFIED rows the matrix adds a `verification_basis` column:
  - TESTS_AND_RUNTIME
  - TESTS_ONLY
  - RUNTIME_ONLY: persona page and action cells, with no business-logic test
  - EXTERNAL_RECORDED_RUN
  - RECORDED_DR_DRILL
- **Blocker classes** are recorded separately from status, so a capability can be implemented and still need real-world activation:

| Class | What activation needs |
|---|---|
| NONE | Nothing external |
| PUBLIC_API | Public API documentation only |
| SANDBOX | A sandbox or simulator |
| REAL_ACCOUNT | Real accounts or credentials |
| HARDWARE | Physical hardware |
| FACTORY_OPS | Actual factory operations |
| REGULATORY | Regulatory approval |

### 2.4 How the 590 rows were produced
- **Domain workers.** Eight workers each audited a contiguous ID range against one shared brief, with the same rubric, evidence rules and schema.
- **Coordinator cross-check.** The coordinator then cross-checked against the Kenya and cross-repository workers, spot-checked claims in the code, and adjusted 9 rows; each change is written into the row.

| ID | Capability | Change | Reason |
|---|---|---|---|
| 465 | Payroll | IMPLEMENTED_VERIFIED 7 → PARTIAL 6 | PAYE defect confirmed against KRA notice 2157 |
| 451 | M-Pesa | 8 → 7 | The callback amount is not checked |
| 411 | Market intelligence | → IMPLEMENTED_UNVERIFIED 5 | Reference-number defect, and no create test |
| 218 | Offline sales | → PARTIAL 6 | Only van POS queues offline |
| 28 | BOM | 8 → 7 | G-01/G-02 |
| 89 | Artwork approval | 8 → 7 | G-03 |
| 546 | Integration platform | 8 → 7 | G-05 |
| 29, 54 | Recipe, AI formulation | Notes added | — |

- **Spot checks.** Re-verified in code: OEE, bank reconciliation, social scheduler, forecasting, payroll, brand-asset approval, webhook emission and market-intelligence references.

## 3. Results: all 590 capabilities

### 3.1 Status totals (validated: the sum is exactly 590; every ID 001-590 appears exactly once)

| Status | Count | Share of 590 |
|---|---:|---:|
| IMPLEMENTED_VERIFIED | 247 | 41.9 % |
| IMPLEMENTED_UNVERIFIED | 6 | 1.0 % |
| PARTIAL | 224 | 38.0 % |
| PLANNED_ONLY | 3 | 0.5 % |
| MISSING | 99 | 16.8 % |
| EXTERNAL_ONLY | 11 | 1.9 % |
| NOT_APPLICABLE | 0 | 0.0 % |
| UNKNOWN | 0 | 0.0 % |
| **Total** | **590** | **100 %** |

### 3.2 Coverage and verification percentages

| Measure | Definition | Count | % of 590 |
|---|---|---:|---:|
| Ecosystem coverage | Some real code anywhere: IV + IU + PARTIAL + EXTERNAL_ONLY | 488 | 82.7 % |
| ERP code coverage | Real ERP code: IV + IU + PARTIAL | 477 | 80.8 % |
| Full implementation | Core complete: IV + IU | 253 | 42.9 % |
| Verified implementation | IV | 247 | 41.9 % |
| Test-backed verified | IV with a passing business-logic test (TESTS_AND_RUNTIME 203 + TESTS_ONLY 27) | 230 | 39.0 % |
| Persona-only verified | IV whose only proof is UI walk cells | 12 | 2.0 % |
| Not started | PLANNED_ONLY + MISSING | 102 | 17.3 % |

- **Average maturity:** **4.81 / 10** over all 590 rows. Every row is scored: there are no UNKNOWN or NOT_APPLICABLE rows, and the 11 EXTERNAL_ONLY rows are scored on their external implementation.
- **Maturity distribution:**

| Maturity | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Rows | 99 | 3 | 47 | 42 | 65 | 63 | 14 | 106 | 148 | 3 | 0 |

- **The three 9s:**
  - 11 Electronic Signature (DocuSign/Adobe simulator contract tests with failure paths)
  - 296 Social Media Management
  - 297 Social Content Scheduler
- **No 10:** nothing is live.

### 3.3 Results per domain

| Domain | Original name | IDs | n | IV | IU | PARTIAL | PLANNED | MISSING | EXTERNAL | N/A | UNKNOWN | Avg maturity | Verified % |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Corporate management | Kurumsal yönetim | 1-20 | 20 | 9 | 1 | 6 | 0 | 4 | 0 | 0 | 0 | 5.1 | 45% |
| Production | Üretim | 21-50 | 30 | 18 | 0 | 11 | 0 | 1 | 0 | 0 | 0 | 5.9 | 60% |
| R&D | Ar-Ge | 51-75 | 25 | 5 | 0 | 10 | 0 | 0 | 10 | 0 | 0 | 5.8 | 20% |
| Packaging | Ambalaj | 76-95 | 20 | 11 | 0 | 6 | 0 | 3 | 0 | 0 | 0 | 5.1 | 55% |
| Quality | Kalite | 96-115 | 20 | 13 | 0 | 6 | 0 | 1 | 0 | 0 | 0 | 6.5 | 65% |
| Maintenance | Bakım | 116-130 | 15 | 9 | 0 | 6 | 0 | 0 | 0 | 0 | 0 | 5.9 | 60% |
| Supply Chain | Tedarik | 131-150 | 20 | 12 | 0 | 8 | 0 | 0 | 0 | 0 | 0 | 6.1 | 60% |
| Warehouse | Depo | 151-170 | 20 | 12 | 0 | 4 | 0 | 4 | 0 | 0 | 0 | 5.3 | 60% |
| Distribution | Dağıtım | 171-195 | 25 | 9 | 0 | 12 | 0 | 4 | 0 | 0 | 0 | 4.7 | 36% |
| Logistics | Lojistik | 196-215 | 20 | 8 | 0 | 10 | 0 | 2 | 0 | 0 | 0 | 4.9 | 40% |
| Field Sales | Saha satış | 216-240 | 25 | 17 | 0 | 6 | 0 | 2 | 0 | 0 | 0 | 6.4 | 68% |
| CRM | CRM | 241-260 | 20 | 18 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 7.6 | 90% |
| Digital Marketing | Dijital marketing | 261-295 | 35 | 19 | 0 | 14 | 0 | 2 | 0 | 0 | 0 | 5.7 | 54% |
| Social Media | Sosyal medya | 296-315 | 20 | 5 | 1 | 8 | 0 | 6 | 0 | 0 | 0 | 4.0 | 25% |
| Brand | Marka | 316-335 | 20 | 5 | 0 | 8 | 0 | 6 | 1 | 0 | 0 | 3.5 | 25% |
| Trade Marketing | Trade marketing | 336-355 | 20 | 1 | 3 | 12 | 0 | 4 | 0 | 0 | 0 | 2.8 | 5% |
| E-commerce | E-ticaret | 356-375 | 20 | 8 | 0 | 8 | 1 | 3 | 0 | 0 | 0 | 4.5 | 40% |
| POVU CONNECT | CONNECT | 376-390 | 15 | 10 | 0 | 5 | 0 | 0 | 0 | 0 | 0 | 6.7 | 67% |
| Loyalty | Sadakat | 391-410 | 20 | 1 | 0 | 11 | 0 | 8 | 0 | 0 | 0 | 2.2 | 5% |
| Market research | Pazar araştırması | 411-430 | 20 | 1 | 1 | 9 | 0 | 9 | 0 | 0 | 0 | 2.0 | 5% |
| Finance | Finans | 431-460 | 30 | 12 | 0 | 14 | 0 | 4 | 0 | 0 | 0 | 4.8 | 40% |
| HR | İK | 461-480 | 20 | 9 | 0 | 9 | 0 | 2 | 0 | 0 | 0 | 5.0 | 45% |
| EHS | EHS | 481-500 | 20 | 3 | 0 | 9 | 0 | 8 | 0 | 0 | 0 | 2.4 | 15% |
| Energy | Enerji | 501-515 | 15 | 7 | 0 | 5 | 0 | 3 | 0 | 0 | 0 | 4.4 | 47% |
| Legal | Hukuk | 516-530 | 15 | 3 | 0 | 5 | 0 | 7 | 0 | 0 | 0 | 2.9 | 20% |
| IT | IT | 531-550 | 20 | 10 | 0 | 6 | 2 | 2 | 0 | 0 | 0 | 5.1 | 50% |
| AI & Analytics | AI ve analitik | 551-575 | 25 | 12 | 0 | 11 | 0 | 2 | 0 | 0 | 0 | 5.7 | 48% |
| Facilities | Tesis | 576-590 | 15 | 0 | 0 | 3 | 0 | 12 | 0 | 0 | 0 | 0.5 | 0% |
| **Total** | | 1-590 | **590** | **247** | **6** | **224** | **3** | **99** | **11** | **0** | **0** | **4.81** | **41.9 %** |

**Readout.**

Strong domains (CRM, quality, field sales, supply chain, maintenance, production, POVU CONNECT's B2B portal functions):
- most rows are verified at 7-8;
- they have DB-gated tests and persona UI evidence.

Weak domains:

| Domain | Verified | Average maturity |
|---|---:|---:|
| Facilities | 0 % | 0.5 |
| Market research | 5 % | 2.0 |
| Loyalty | 5 % | 2.2 |
| EHS | 15 % | 2.4 |
| Trade marketing | 5 % | 2.8 |
| Legal | 20 % | 2.9 |
| Brand studio | — | 3.5 |

These are where most MISSING rows sit.

### 3.4 External blockers (recorded separately from status)
- **Rows with at least one blocker:** 347 of 590. **Rows with NONE:** 243.
- Rows per blocker class (a row can carry several classes):

| Class | Rows |
|---|---:|
| REAL_ACCOUNT | 142 |
| FACTORY_OPS | 135 |
| HARDWARE | 72 |
| REGULATORY | 39 |
| PUBLIC_API | 20 |
| SANDBOX | 4 |

- **Already-verified rows still needing real-world activation:** 142 of the 247 IMPLEMENTED_VERIFIED rows; 71 of them need a real account. Examples:
  - ads for Meta, Google, TikTok and LinkedIn (263-266)
  - M-Pesa (451)
  - SSO with a corporate IdP (532)
  - e-signature (11)
  - mail (280)
  - telephony (255)
- **What each class means for POVU** (concrete IDs per class are in Appendix A §8):

| Class | Meaning |
|---|---|
| REAL_ACCOUNT | KRA PIN and eTIMS device, M-Pesa paybill/till and Daraja go-live, ad and social accounts, Shopify, a corporate mail domain, a telephony provider, a corporate IdP. |
| FACTORY_OPS | Real lines, batches, QC samples, staff, stock counts, EHS incidents and maintenance history. |
| HARDWARE | PLC/SCADA/IoT, scales, a weighbridge, RFID, biometric readers, access control/CCTV, energy meters, GPS trackers and real Android phones. |
| REGULATORY | eTIMS certification, the KEBS Standardization Mark and PVoC, ODPC registration, NEMA licences and EPR (the last two UNVERIFIED). |

## 4. Key findings

### 4.1 Defects found in existing code (actual defects, not proposals)

| # | ID(s) | Defect | Evidence | Severity |
|---|---|---|---|---|
| D1 | 465 | PAYE taxable pay = gross − NSSF only. Under KRA public notice 2157 (Tax Laws (Amendment) Act 2024, from the Dec 2024 computation), SHIF and the Housing Levy are also deductible. PAYE is therefore over-deducted for every period since Dec 2024. Pension/PRMF/mortgage caps are absent. | `backend/app/services/payroll_ke_service.py:267-268` | High |
| D2 | 465 | NSSF "Year 4" limits (from Feb 2026) are missing; the newest phase in code is Feb 2025 (8,000 / 72,000). The official notice exists; the figures 9,000 / 108,000 are UNVERIFIED (image-only notice). | `payroll_ke_service.py:217-231` | High for 2026 periods |
| D3 | 465 | Off-by-one in PAYE band 1: taxes 24,001 shillings. | `payroll_ke_service.py:192-196` | Low |
| D4 | 89, 333 | Artwork/label approval stages are not bound to roles. Any user passing the `/brand-assets` route guard (marketing/campaign/brand-spend/social/quality permissions) can approve the Regulatory stage, and the final stage moves the asset to PRINT_READY. The approver is stored as a free-text name. | `backend/app/api/v1/endpoints/brand_assets.py:200-241`, `backend/app/core/route_guard.py:31` | High (label compliance) |
| D5 | 546, 18-entity integration | The webhook event catalogue advertises `production_order.completed`, `invoice.approved`, `quality.inspection_failed` and others, but no domain code emits them. Only `POST /webhooks/events/publish` stages events. | `backend/app/services/webhook_service.py:325-341`; the only caller is `backend/app/api/v1/endpoints/webhooks.py:429` | Medium |
| D6 | 54 | The ERP AI-formulation approval is one click and records no approver. | `backend/app/api/v1/endpoints/ai.py:392-405` | Medium |
| D7 | 28 | The BOM UNDER_REVIEW transition never records `reviewed_by_id`. | `backend/app/services/bom_service.py:226-227` | Low-medium |
| D8 | 411 | Market-observation reference numbers come from a per-process counter, so they collide after a restart or with several workers. | `backend/app/api/v1/endpoints/market_intelligence.py:22-28` | Medium |
| D9 | 451 | The M-Pesa callback amount is never compared with the requested amount. Unconfigured STK returns a labelled simulated success instead of failing closed. | `backend/app/services/mpesa_service.py:92-170`, `backend/app/services/mpesa_daraja_service.py:114-125` | Medium |
| D10 | 436 | Cost-allocation runs are marked POSTED but write only a text reference ("ALLOC-…") and no journal. The HEADCOUNT/FLOOR_AREA bases use typed weights. | `backend/app/services/dimensions_service.py:305-357` | Medium |
| D11 | Brand Vault | The Vault README and TASKS still say "no binary brand files" although the APPROVED_RELEASE binaries and manifest are committed. | POVU-Brand-Vault `README.md`, `TASKS.md` | Low (docs) |

Proposed architectural improvements (not defects) are in `POVU_INTEGRATION_GAP_MATRIX.csv` (34 gaps, 6 of them DEFECT). One of the most important is **G-01**:
- nothing prevents one user from creating, approving and releasing the same recipe or BOM (`backend/app/crud/recipe.py:84-91`, `bom_service.py:216-249`);
- a four-eyes rule is strongly recommended before any FormuLab import exists.

### 4.2 Most important gaps per area
- **Cross-repository.** There is **no runtime integration** between the ERP and FormuLab or PackLab.
  - FormuLab exports "ERP draft" CSVs whose columns do not match the ERP recipe import.
  - PackLab has no network API or ERP export.
  - The ERP document store refuses STEP/STL/GLB/SVG/ZIP/JSON.
  - Details are in the cross-repository report.
- **Finance (431-460).**
  - The GL backend is tested, but the frontend has no trial balance, P&L, balance sheet, chart of accounts, general ledger, manual journal or period-close screens. Those 8 routes under `/dashboard/finance/accounting/` are 5-line redirect stubs, while the ledger, invoice and payment sub-pages are real (431 and 434 PARTIAL).
  - No cash-flow forecast, IFRS mapping or consolidation exists.
  - eTIMS is simulator only, with a home-made payload and no OSCU/VSCU protocol (450 PARTIAL 5).
- **HR and EHS.**
  - There is no health-and-safety module: incident, near miss, inspection, permit to work, PPE, exposure, emergency and occupational health are all MISSING or minimal.
  - An accepted offer does not create an employee record.
  - There is no succession planning.
- **Production (21-50).**
  - The electronic batch record is a read-only aggregate (27 PARTIAL 4).
  - SCADA/PLC use MQTT only: OPC-UA is deferred and there are no PLC drivers.
  - Mixing, filling and packaging lines, CIP, weighing, work instructions and Andon are generic or partial.
  - Digital twin is MISSING.
- **Corporate (1-20).** Strategic planning, OKR, portfolio and business continuity are MISSING. Risk management is only AI risk monitors. Enterprise search covers only 7 entity types.
- **Logistics and field (196-240).**
  - No carrier master, freight rates or geofencing.
  - No continuous GPS.
  - Route optimisation is a greedy endpoint behind a redirect stub.
  - The field app has no offline queue; only the van POS has one.
- **Marketing, brand and trade (261-355).** All of these are simulator only.
  - Ads (Meta, Google, TikTok, LinkedIn) and the social scheduler are strong.
  - SMS marketing is not wired: `send_marketing_sms` is never called.
  - YouTube ads lack Demand Gen video and Performance Max.
  - TPM has no backend tests.
  - Missing: UGC, hashtags, trends, competitor social intelligence, crisis communication, contests, media-mix modelling, affiliate marketing, and the brochure/POS/billboard/vehicle/signage designers.
  - The sentiment lexicon contains food words, which do not fit cleaning products.
- **E-commerce, loyalty and market research (356-430).**
  - There is no ERP B2C storefront; Shopify is the intended path and needs an account.
  - Coupons, abandoned-cart recovery, reviews and a store locator are absent.
  - Loyalty serves B2B shops only.
  - Product authentication uses one QR per lot, so copied QR codes still verify.
  - Market research is entirely manual entry.
- **Legal, facilities, IT (516-590).**
  - Legal matters, trademark, IP, insurance and governance are MISSING.
  - Facilities: 12 of 15 MISSING.
  - IT: IAM, SSO, RBAC, MFA and audit logging are verified at 8. Network monitoring and MDM are PLANNED_ONLY. Endpoint security and licence management are MISSING.
  - The domain "AI assistants" (finance, HR, quality, procurement) are rule-based; the LLM layer is off by default.

## 5. Kenya operating constraints (summary; full detail in Appendix A)

| Topic | Verdict | Main points |
|---|---|---|
| KRA eTIMS (450) | PARTIAL 5 | Simulator by default. The HTTP connector is a self-declared skeleton: no auth, a middleware path, and a non-spec payload. No device initialisation, item registration, code lists or stock reporting. The KRA sandbox and certification need a KRA PIN. |
| M-PESA (451) | VERIFIED 7 (simulator) | STK push, query and reversal, with idempotent callbacks. C2B register-URL, B2C, B2B and account balance are missing; the callback amount is unchecked. Daraja endpoint paths are UNVERIFIED on the official portal, which is rendered with JavaScript. |
| Payroll (465) | PARTIAL 6 | PAYE bands and relief match KRA. Defects D1-D3. No P9, P10/iTax, NSSF return, SHA or AHL files. |
| KEBS (520, 521) | PARTIAL | A certificate register only. No Standardization Mark permit, PVoC/CoC or ISM tracking. The NPD regulatory checklist is food-oriented (allergen/HACCP/nutrition), not home care. |
| English/Swahili | Key coverage complete; quality unverified | 19,983 keys per locale, 0 empty sw values, 176 sw strings identical to en. Native Kiswahili review is an open owner item. Ads/social/audience are English-only by owner decision. |
| Offline field sales (218) | PARTIAL 6 | The service worker caches static pages only. The van POS outbox uses localStorage, with duplicate-safe sync and server-wins conflicts. The field app has no offline queue. Real low-end Android testing is pending. |
| Data protection (525, 526) | 526 VERIFIED, 525 PARTIAL | Consent, suppression and retention purges exist. There is no DSAR workflow, no erasure API/UI, no breach register with the 72-hour clock (DPA s.43, verified), and no ODPC, DPIA, processing-records or cross-border registers. |

## 6. Recommendations by category

The categories follow the owner's request. Counts come from the matrix column `recommendation_bucket`; IDs in parentheses.

### 6.1 Existing ERP improvements (360 rows)
- **Fix defects D1-D10 first.**
  - Payroll statutory rules and their tests.
  - Artwork stage-role binding.
  - Emit catalogued webhook events from domain services through an outbox.
  - Record the BOM reviewer.
  - Make market-observation references DB-sequence based.
  - Check the M-Pesa callback amount and fail closed when unconfigured.
  - Post allocation journals.
- **Kenya compliance software.** P9/P10/NSSF/SHA/AHL returns; an eTIMS OSCU payload built from the public KRA spec; KEBS permit and PVoC tracking; a home-care NPD regulatory checklist; DSAR, erasure and breach register.
- **Finance UI.** Trial balance, P&L, balance sheet, chart of accounts, manual journals and period close on the existing tested GL API; a cash-flow forecast.
- **A new EHS module inside the ERP** (incident, near miss, inspection, permit to work, PPE, exposure, emergency, occupational health), reusing documents, approvals, training and the shop-floor qualification models.
- **Offline field app.** Generalise the van outbox to IndexedDB for orders, collections and merchandising, with a conflict UI.
- **Production depth.**
  - An executable electronic batch record (steps, signatures, review and release).
  - Weighing-scale and OPC-UA adapters behind the existing MQTT gateway.
  - Generate preventive-maintenance work orders automatically.
- **Consolidate internal duplicates** (see the duplication report).
- **Smaller gaps.** Facilities basics (visitor, gate pass, contractor, pest control, the last needed for GMP), the legal register, and the SMS marketing wiring.

### 6.2 FormuLab improvements (12 rows: 53, 54, 56, 58, 60, 61, 63, 64, 70, 73, 75, 92)
- Publish a versioned **"formulation release package v1"** only for `production_approved` versions. It carries the version id, content SHA-256, approver and lines with ERP item codes.
- Populate `external_ref` with ERP item codes.
- Feed raw-material price and inventory from the ERP instead of keeping copies.
- **Home-care regulatory content:** SDS authoring, GHS mixture classification, patents, fragrance, efficacy testing and sample management.

### 6.3 PackLab improvements (9 rows: 77, 78, 80, 81, 82, 83, 90, 322, 424)
- Add an **engineering-release state**: human approval, METRIC_VERIFIED only, and a physical-validation evidence id.
- Publish a **"packaging spec package v1"** for released revisions only. It carries the ERP SKU, dimensions with units and verification state, and 3D references with SHA-256.
- Complete physical calibration (PL-0220..0224).
- Consume the Brand Vault by SHA (PL-POVU-VAULT-001..003).

### 6.4 Integration-only work (28 rows: 2, 28, 29, 50, 51, 52, 57, 59, 65, 66, 68, 76, 79, 84, 88, 89, 140, 316, 317, 323, 326, 363, 364, 467, 494, 497, 521, 546)
- **ERP import adapter.** Idempotent on package id and hash. It lands records as DRAFT, rejects packages that are not production_approved and values that are METRIC_UNVERIFIED, and requires a second ERP approver who is not the importer.
- **Shared identifiers.** A crosswalk or `external_refs` column on Material, Product and Recipe.
- **ERP read feed** for FormuLab (items, suppliers, prices, FX).
- **Asset handling.** An allow-listed 3D/asset type, or reference-only storage, in the ERP document store.
- **Brand Vault.** A pinned-hash test for brand assets in the ERP.
- **Transport.** Phase 1 signed file packages (works offline); phase 2 HTTPS with scoped API keys and outbox webhooks.

### 6.5 Existing planned tasks (22 rows)
These are already in TASKS.md and should not be duplicated:
- POVU CONNECT M53-M55 (376-382, 387-390, 358)
- M56 open-source reuse: OCR (395, 569), Uptime Kuma (537, 538, 549)
- intranet (12)
- push (283)
- catalogue and brochure via pdfme (327, 328)

### 6.6 Potential new applications (7 rows flagged as candidates; none recommended now)
- Consumer gamification and loyalty: 398-403, 409.
- See `POVU_NEW_PROJECT_RECOMMENDATIONS.md`. Conclusion: **no new independent application is justified today.** Consumer-facing loyalty belongs to the planned D2C/CONNECT path once products are on the market.

### 6.7 External dependencies (71 rows)
- Real accounts: ads/social, Shopify/marketplaces, M-Pesa, eTIMS, mail, telephony, IdP.
- Hardware: PLC/SCADA/IoT, scales, RFID, biometric readers, CCTV/access control, energy meters.
- Third-party products: SIEM/EDR, MDM, data warehouse.
- Regulatory approvals.

These are activation prerequisites, not software defects (owner directive 2026-11-25).

## 7. Proposed prioritized backlog (for owner review; NOT added to TASKS.md)

| Priority | Item | IDs | Repo | Size | Needs external input? |
|---|---|---|---|---|---|
| P0 | Payroll statutory fixes D1-D3, with tests built from KRA/NSSF published examples; P9/P10/NSSF/SHA/AHL exports | 465 | ERP | M | No. Confirm the NSSF 2026 figures with a payroll accountant. |
| P0 | Artwork stage-role binding and approver user id (D4) | 89, 333 | ERP | S | No |
| P0 | Four-eyes rule on recipe/BOM approve and release; record the BOM reviewer (G-01, D7) | 28, 29 | ERP | S | No |
| P0 | M-Pesa callback amount check and fail-closed when unconfigured (D9); market-observation reference fix (D8); allocation journal posting (D10) | 451, 411, 436 | ERP | S | No |
| P1 | Domain event emission through an outbox for the catalogued webhooks (D5) | 546 | ERP | M | No |
| P1 | Formulation release package v1, ERP import adapter (DRAFT plus second approval) and the identifier crosswalk | 29, 51, 66, 68 | FormuLab + ERP | M | No |
| P1 | PackLab engineering-release state, packaging spec package v1 and ERP packaging dimension fields | 76, 79, 81 | PackLab + ERP | M | No |
| P1 | eTIMS OSCU client from the public KRA spec (simulator first) | 450 | ERP | L | KRA PIN and sandbox for real tests |
| P1 | DSAR, erasure API/UI, breach register (72 h) and ODPC/DPIA/cross-border registers | 525 | ERP | M | No |
| P1 | Offline queue for the field app (IndexedDB plus conflict UI) | 218, 217, 225 | ERP | M | Real phones later |
| P2 | Finance statements UI, period close and cash-flow forecast | 431, 434, 441 | ERP | M | No |
| P2 | EHS module (incident to occupational health) | 481-488, 500 | ERP | L | No |
| P2 | Executable EBR, weighing and OPC-UA adapters, automatic preventive-maintenance work orders | 27, 49, 34, 118 | ERP | L | Hardware for real tests |
| P2 | KEBS permit/PVoC tracking and a home-care NPD checklist | 520, 521, 92 | ERP | S | KEBS for real permits |
| P2 | Consolidate internal duplicates: downtime, work orders, recipes vs advanced BOM, targets, asset stores, M-Pesa services | multiple | ERP | M | No |
| P3 | Trade marketing depth, social intelligence, market research tooling, legal register, facilities basics | 336-355, 305-315, 411-430, 516-530, 576-590 | ERP | L-XL | Partly data or accounts |

## 8. Capability index (all 590 rows)

Columns: ID, name, primary status, maturity, verification basis, responsible repository and complexity. The full evidence, missing requirements, TASKS refs, blockers and actions are in the CSV/JSON matrix.

Status abbreviations used here:

| Abbreviation | Status |
|---|---|
| IV | IMPLEMENTED_VERIFIED |
| IU | IMPLEMENTED_UNVERIFIED |
| PA | PARTIAL |
| PL | PLANNED_ONLY |
| MI | MISSING |
| EX | EXTERNAL_ONLY |

| ID | Capability | Domain | Status | Maturity | Verification basis | Responsible repo | Size |
|---:|---|---|---|---:|---|---|---|
| 001 | ERP | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | L |
| 002 | MDM | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 003 | BPM | Corporate management | PA | 6 | NOT_VERIFIED | fmcg-erp-system | L |
| 004 | Corporate Performance Management | Corporate management | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 005 | Strategic Planning | Corporate management | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 006 | OKR Management | Corporate management | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 007 | Project Management | Corporate management | IU | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 008 | Portfolio Management | Corporate management | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 009 | Document Management | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 010 | Digital Approval | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 011 | Electronic Signature | Corporate management | IV | 9 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 012 | Corporate Intranet | Corporate management | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 013 | Knowledge Management | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 014 | Meeting Management | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 015 | Enterprise Search | Corporate management | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 016 | Corporate Calendar | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 017 | Risk Management | Corporate management | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 018 | Internal Audit | Corporate management | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 019 | Business Continuity Management | Corporate management | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 020 | Executive Dashboard | Corporate management | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 021 | MES | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 022 | MRP I | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 023 | MRP II | Production | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 024 | APS | Production | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 025 | Production Order Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 026 | Batch Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 027 | Electronic Batch Record | Production | PA | 4 | NOT_VERIFIED | fmcg-erp-system | L |
| 028 | BOM Management | Production | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 029 | Recipe Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 030 | Mixing Management | Production | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 031 | Filling Line Management | Production | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 032 | Packaging Line Management | Production | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 033 | OEE Monitoring | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 034 | SCADA Integration | Production | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 035 | PLC Data Gateway | Production | PA | 3 | NOT_VERIFIED | third-party | S |
| 036 | Industrial IoT Platform | Production | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 037 | Production Traceability | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 038 | Downtime Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 039 | Scrap Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 040 | Yield Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 041 | Capacity Planning | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 042 | Shift Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 043 | Work Instruction System | Production | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 044 | Production Andon | Production | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 045 | Digital Twin | Production | MI | 0 | NOT_VERIFIED | fmcg-erp-system | XL |
| 046 | Factory Simulation | Production | PA | 4 | NOT_VERIFIED | fmcg-erp-system | L |
| 047 | Changeover Management | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 048 | CIP Management | Production | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 049 | Weighing System | Production | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 050 | Production Costing | Production | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 051 | Formulation Management | R&D | IV | 7 | TESTS_AND_RUNTIME | FormuLab | M |
| 052 | Chemical Database | R&D | EX | 7 | NOT_VERIFIED | FormuLab | S |
| 053 | Raw Material Intelligence | R&D | EX | 7 | NOT_VERIFIED | FormuLab | S |
| 054 | AI Formulation Assistant | R&D | IV | 7 | EXTERNAL_RECORDED_RUN | FormuLab | S |
| 055 | Scientific Literature Analyzer | R&D | EX | 7 | NOT_VERIFIED | FormuLab | XS |
| 056 | Patent Intelligence | R&D | PA | 3 | NOT_VERIFIED | FormuLab | L |
| 057 | Formula Cost Optimizer | R&D | EX | 7 | NOT_VERIFIED | FormuLab | S |
| 058 | Chemical Compatibility | R&D | EX | 7 | NOT_VERIFIED | FormuLab | S |
| 059 | Stability Study Management | R&D | EX | 7 | NOT_VERIFIED | FormuLab | S |
| 060 | Sample Management | R&D | PA | 4 | NOT_VERIFIED | FormuLab + fmcg-erp-system | M |
| 061 | ELN | R&D | EX | 7 | NOT_VERIFIED | FormuLab | M |
| 062 | LIMS | R&D | PA | 6 | NOT_VERIFIED | fmcg-erp-system + FormuLab | M |
| 063 | SDS Management | R&D | PA | 4 | NOT_VERIFIED | FormuLab + fmcg-erp-system | M |
| 064 | GHS Classification Assistant | R&D | PA | 3 | NOT_VERIFIED | FormuLab | L |
| 065 | Product Specification Management | R&D | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 066 | PLM | R&D | PA | 4 | NOT_VERIFIED | fmcg-erp-system + FormuLab + PackLab | L |
| 067 | NPD | R&D | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 068 | Formulation Version Control | R&D | IV | 7 | TESTS_AND_RUNTIME | FormuLab | S |
| 069 | Competitor Formula Analysis | R&D | EX | 7 | NOT_VERIFIED | FormuLab | XS |
| 070 | Fragrance Management | R&D | PA | 2 | NOT_VERIFIED | FormuLab | M |
| 071 | Regulatory Ingredient Checker | R&D | EX | 7 | NOT_VERIFIED | FormuLab | S |
| 072 | Pilot Production Management | R&D | PA | 4 | NOT_VERIFIED | fmcg-erp-system + FormuLab | M |
| 073 | Scale-up Calculator | R&D | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 074 | DOE | R&D | EX | 7 | NOT_VERIFIED | FormuLab | XS |
| 075 | Product Efficacy Testing | R&D | PA | 4 | NOT_VERIFIED | FormuLab | S |
| 076 | Packaging Lifecycle Management | Packaging | PA | 5 | NOT_VERIFIED | PackLab + fmcg-erp-system | M |
| 077 | 3D Packaging Scanner | Packaging | IV | 7 | EXTERNAL_RECORDED_RUN | PackLab | M |
| 078 | Photogrammetry Software | Packaging | IV | 7 | EXTERNAL_RECORDED_RUN | PackLab | S |
| 079 | Packaging CAD Integration | Packaging | IV | 7 | TESTS_ONLY | PackLab | S |
| 080 | Parametric Bottle Designer | Packaging | IV | 7 | TESTS_ONLY | PackLab | S |
| 081 | Packaging Measurement | Packaging | IV | 7 | TESTS_ONLY | PackLab | S |
| 082 | Label Design Studio | Packaging | PA | 5 | NOT_VERIFIED | PackLab + FormuLab | L |
| 083 | Dieline Generator | Packaging | PA | 5 | NOT_VERIFIED | PackLab | M |
| 084 | Packaging Cost Calculator | Packaging | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 085 | Pallet Pattern Optimizer | Packaging | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 086 | Carton Designer | Packaging | MI | 0 | NOT_VERIFIED | PackLab | L |
| 087 | Container Load Optimizer | Packaging | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 088 | Artwork Management | Packaging | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 089 | Artwork Approval System | Packaging | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 090 | Packaging Mockup Generator | Packaging | IV | 7 | TESTS_ONLY | PackLab | S |
| 091 | Barcode & QR Generator | Packaging | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 092 | Label Compliance Checker | Packaging | IV | 7 | EXTERNAL_RECORDED_RUN | FormuLab | S |
| 093 | Packaging Material Database | Packaging | PA | 4 | NOT_VERIFIED | fmcg-erp-system + PackLab | M |
| 094 | Print Quality Management | Packaging | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 095 | Packaging Sustainability Analyzer | Packaging | PA | 2 | NOT_VERIFIED | PackLab | M |
| 096 | QMS | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 097 | Incoming Quality Control | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 098 | In-process Quality Control | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 099 | Finished Goods QC | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 100 | CAPA Management | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 101 | Nonconformance Management | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 102 | SPC | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 103 | COA Generator | Quality | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 104 | Supplier Quality Management | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 105 | Calibration Management | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 106 | GMP Compliance | Quality | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 107 | ISO Management | Quality | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 108 | Product Recall Management | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 109 | Consumer Complaint Analysis | Quality | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 110 | Machine Vision QC | Quality | MI | 0 | NOT_VERIFIED | third-party | M |
| 111 | Retention Sample Management | Quality | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 112 | Microbiology Lab Management | Quality | PA | 3 | NOT_VERIFIED | fmcg-erp-system + FormuLab | M |
| 113 | Cleaning Validation | Quality | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 114 | Hygiene Monitoring | Quality | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 115 | Quality Risk Assessment | Quality | PA | 6 | NOT_VERIFIED | fmcg-erp-system | S |
| 116 | CMMS | Maintenance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 117 | EAM | Maintenance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 118 | Preventive Maintenance | Maintenance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 119 | Predictive Maintenance | Maintenance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 120 | Spare Parts Management | Maintenance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 121 | Maintenance Work Orders | Maintenance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 122 | MTBF/MTTR Analytics | Maintenance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 123 | Machine History | Maintenance | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 124 | Warranty Management | Maintenance | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 125 | Technical Drawing Library | Maintenance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 126 | Technician Mobile App | Maintenance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 127 | Remote Equipment Monitoring | Maintenance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 128 | Maintenance Cost Analysis | Maintenance | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 129 | Lubrication Management | Maintenance | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 130 | Equipment Lifecycle Planning | Maintenance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 131 | SCM | Supply Chain | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | L |
| 132 | SRM | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 133 | E-Procurement | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 134 | RFQ Management | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 135 | E-Tender Management | Supply Chain | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 136 | Purchase Order Management | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 137 | Supplier Portal | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 138 | Supplier Scorecard | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 139 | Supplier Risk Intelligence | Supply Chain | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 140 | Raw Material Price Intelligence | Supply Chain | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 141 | Contract Management | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 142 | Import Management | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 143 | Export Management | Supply Chain | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 144 | Customs Documentation | Supply Chain | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 145 | Landed Cost Calculator | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 146 | S&OP | Supply Chain | PA | 3 | NOT_VERIFIED | fmcg-erp-system | L |
| 147 | IBP | Supply Chain | PA | 2 | NOT_VERIFIED | fmcg-erp-system | XL |
| 148 | Inventory Optimization | Supply Chain | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 149 | Demand Forecasting | Supply Chain | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 150 | Supply Chain Control Tower | Supply Chain | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 151 | WMS | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 152 | Barcode Warehouse App | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 153 | RFID Inventory | Warehouse | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 154 | Bin Location Management | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 155 | FIFO/FEFO Engine | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 156 | Picking & Packing | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 157 | Wave Picking | Warehouse | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 158 | Cross Docking | Warehouse | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 159 | Stock Counting | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 160 | Cycle Counting | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 161 | Expiry Management | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 162 | Warehouse Slotting | Warehouse | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 163 | Yard Management | Warehouse | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 164 | Dock Scheduling | Warehouse | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 165 | Returns Management | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 166 | Virtual Warehouse | Warehouse | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 167 | Multi-Warehouse Management | Warehouse | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 168 | Stock Replenishment | Warehouse | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 169 | Warehouse Labor Management | Warehouse | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 170 | Warehouse Heatmap | Warehouse | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 171 | DMS | Distribution | PA | 6 | NOT_VERIFIED | fmcg-erp-system | L |
| 172 | Distributor Portal | Distribution | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 173 | Dealer Management | Distribution | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 174 | Retailer Management | Distribution | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 175 | Wholesaler Management | Distribution | PA | 5 | NOT_VERIFIED | fmcg-erp-system | XS |
| 176 | Primary Sales Management | Distribution | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 177 | Secondary Sales Management | Distribution | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 178 | Tertiary Sales Tracking | Distribution | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 179 | RTM | Distribution | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 180 | Outlet Mapping | Distribution | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 181 | Territory Management | Distribution | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 182 | Distributor Stock Visibility | Distribution | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 183 | Distributor Credit Management | Distribution | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 184 | Distributor Incentive Management | Distribution | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 185 | Dealer Loyalty Program | Distribution | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 186 | Order Allocation | Distribution | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 187 | Distribution Replenishment | Distribution | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 188 | Coverage Gap Analyzer | Distribution | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 189 | Distributor Profitability | Distribution | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 190 | Retailer Onboarding | Distribution | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 191 | Distribution Network Simulator | Distribution | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 192 | Distributor Audit | Distribution | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 193 | Channel Conflict Management | Distribution | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 194 | Franchise Management | Distribution | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 195 | Distributor Price Compliance | Distribution | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 196 | TMS | Logistics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | L |
| 197 | Fleet Management | Logistics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 198 | GPS Tracking | Logistics | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 199 | Route Optimization | Logistics | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 200 | Last Mile Delivery | Logistics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 201 | Driver Mobile App | Logistics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 202 | Electronic Proof of Delivery | Logistics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 203 | Delivery Scheduling | Logistics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 204 | Vehicle Load Optimization | Logistics | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 205 | Fuel Management | Logistics | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 206 | Vehicle Maintenance | Logistics | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 207 | Driver Performance | Logistics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 208 | Transportation Costing | Logistics | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 209 | Real-time ETA | Logistics | IV | 7 | TESTS_ONLY | fmcg-erp-system | M |
| 210 | Carrier Management | Logistics | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 211 | Freight Rate Management | Logistics | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 212 | Delivery Exception Management | Logistics | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 213 | Geofencing | Logistics | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 214 | Reverse Logistics | Logistics | PA | 6 | NOT_VERIFIED | fmcg-erp-system | M |
| 215 | Logistics Control Tower | Logistics | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 216 | SFA | Field Sales | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 217 | Mobile Order Taking | Field Sales | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 218 | Offline Sales | Field Sales | PA | 6 | NOT_VERIFIED | fmcg-erp-system | M |
| 219 | Van Sales | Field Sales | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 220 | Pre-Sales Management | Field Sales | IV | 8 | TESTS_ONLY | fmcg-erp-system | S |
| 221 | Sales Beat Planning | Field Sales | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 222 | Store Check-in/out | Field Sales | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 223 | Sales Target Management | Field Sales | IV | 8 | TESTS_ONLY | fmcg-erp-system | S |
| 224 | Sales Commission | Field Sales | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 225 | Field Collection | Field Sales | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 226 | Mobile Product Catalog | Field Sales | IV | 8 | TESTS_ONLY | fmcg-erp-system | S |
| 227 | Price List Manager | Field Sales | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 228 | Merchandising Management | Field Sales | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 229 | Planogram Compliance | Field Sales | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 230 | Shelf Photo Audit | Field Sales | IV | 7 | TESTS_ONLY | fmcg-erp-system | S |
| 231 | AI Shelf Recognition | Field Sales | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 232 | Share of Shelf Analyzer | Field Sales | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 233 | Competitor Shelf Monitoring | Field Sales | IV | 7 | TESTS_ONLY | fmcg-erp-system | S |
| 234 | Out-of-Stock Detection | Field Sales | IV | 7 | TESTS_ONLY | fmcg-erp-system | S |
| 235 | Mystery Shopper | Field Sales | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 236 | Promotional Material Tracking | Field Sales | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 237 | Sales Representative Dashboard | Field Sales | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 238 | Field Expense Management | Field Sales | IV | 8 | TESTS_ONLY | fmcg-erp-system | S |
| 239 | Digital Sales Training | Field Sales | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 240 | Perfect Store Score | Field Sales | PA | 6 | NOT_VERIFIED | fmcg-erp-system | S |
| 241 | CRM | CRM | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 242 | Lead Management | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 243 | Lead Scoring | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 244 | Sales Pipeline | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 245 | Opportunity Management | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 246 | Contact Management | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 247 | Account Management | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | S |
| 248 | CPQ | CRM | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 249 | Customer 360 | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 250 | Customer Segmentation | CRM | IV | 7 | TESTS_ONLY | fmcg-erp-system | S |
| 251 | Customer Lifetime Value | CRM | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 252 | Customer Churn Prediction | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 253 | Helpdesk | CRM | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 254 | Omnichannel Inbox | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 255 | Call Center Software | CRM | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 256 | AI Support Chatbot | CRM | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 257 | Customer Survey | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 258 | NPS Management | CRM | IV | 8 | TESTS_ONLY | fmcg-erp-system | XS |
| 259 | Service Level Management | CRM | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 260 | Customer Journey Mapping | CRM | PA | 6 | NOT_VERIFIED | fmcg-erp-system | M |
| 261 | Marketing Automation | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 262 | Campaign Management | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 263 | Meta Ads Manager Integration | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 264 | Google Ads Integration | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 265 | TikTok Ads Integration | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 266 | LinkedIn Ads Integration | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 267 | YouTube Advertising | Digital Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 268 | Cross-platform Ad Dashboard | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 269 | Automated Budget Allocation | Digital Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 270 | Audience Management | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 271 | Audience Segmentation | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 272 | Retargeting Manager | Digital Marketing | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 273 | Conversion Tracking | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 274 | Marketing Attribution | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 275 | ROAS Analyzer | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 276 | Marketing Mix Modeling | Digital Marketing | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 277 | A/B Testing Platform | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 278 | Landing Page Builder | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 279 | Funnel Builder | Digital Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 280 | Email Marketing | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 281 | SMS Marketing | Digital Marketing | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 282 | WhatsApp Marketing Integration | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 283 | Push Marketing | Digital Marketing | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 284 | Geotargeted Marketing | Digital Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 285 | Marketing Calendar | Digital Marketing | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 286 | Marketing Budget Management | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 287 | AI Campaign Planner | Digital Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 288 | Ad Creative Generator | Digital Marketing | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 289 | Ad Copy Generator | Digital Marketing | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 290 | Campaign Approval Workflow | Digital Marketing | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 291 | Marketing Experiment Manager | Digital Marketing | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 292 | UTM Campaign Manager | Digital Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 293 | Affiliate Marketing | Digital Marketing | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 294 | Referral Marketing | Digital Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 295 | Marketing ROI Dashboard | Digital Marketing | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 296 | Social Media Management | Social Media | IV | 9 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 297 | Social Content Scheduler | Social Media | IV | 9 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 298 | Social Listening | Social Media | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 299 | Sentiment Analysis | Social Media | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 300 | Community Management | Social Media | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 301 | Influencer Discovery | Social Media | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 302 | Influencer CRM | Social Media | IU | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 303 | Influencer Campaign Management | Social Media | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 304 | Influencer ROI | Social Media | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 305 | UGC Management | Social Media | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 306 | Hashtag Research | Social Media | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 307 | Trend Discovery | Social Media | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 308 | Competitor Social Intelligence | Social Media | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 309 | Social Media Analytics | Social Media | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 310 | Comment Moderation | Social Media | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 311 | Brand Reputation Monitoring | Social Media | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 312 | Crisis Communication | Social Media | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 313 | Content Idea Generator | Social Media | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 314 | Automated Content Localization | Social Media | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 315 | Social Contest Manager | Social Media | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 316 | DAM | Brand | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system + POVU-Brand-Vault | M |
| 317 | Brand Guidelines Portal | Brand | PA | 4 | NOT_VERIFIED | POVU-Brand-Vault + fmcg-erp-system | S |
| 318 | Brand Consistency Checker | Brand | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 319 | Brand Asset Distribution | Brand | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system + POVU-Brand-Vault | S |
| 320 | AI Image Studio | Brand | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 321 | AI Video Studio | Brand | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 322 | Product Photography Studio | Brand | PA | 4 | NOT_VERIFIED | fmcg-erp-system + PackLab | M |
| 323 | Virtual Product Studio | Brand | EX | 6 | NOT_VERIFIED | PackLab | S |
| 324 | AI Voiceover Studio | Brand | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 325 | AI Jingle Studio | Brand | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 326 | Mascot Content Studio | Brand | PA | 2 | NOT_VERIFIED | POVU-Brand-Vault | M |
| 327 | Catalogue Generator | Brand | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 328 | Brochure Generator | Brand | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 329 | POS Material Designer | Brand | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 330 | Billboard Designer | Brand | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 331 | Vehicle Branding Designer | Brand | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 332 | Digital Signage | Brand | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 333 | Creative Approval System | Brand | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 334 | Creative Rights Management | Brand | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 335 | Brand Asset Localization | Brand | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 336 | TPM | Trade Marketing | IU | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 337 | TPO | Trade Marketing | PA | 3 | NOT_VERIFIED | fmcg-erp-system | L |
| 338 | Trade Spend Management | Trade Marketing | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | M |
| 339 | Retail Promotion Calendar | Trade Marketing | IU | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 340 | In-store Activation | Trade Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 341 | Sampling Management | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 342 | Brand Ambassador Management | Trade Marketing | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 343 | Event Management | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 344 | Roadshow Management | Trade Marketing | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 345 | Outdoor Advertising Management | Trade Marketing | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 346 | Radio Advertising Planner | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 347 | TV Advertising Planner | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 348 | Media Buying Management | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 349 | Sponsorship Management | Trade Marketing | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 350 | Promotional Stock Management | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 351 | Display Material Management | Trade Marketing | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 352 | Retailer Rebate Management | Trade Marketing | IU | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 353 | Listing Fee Management | Trade Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 354 | Promotional Lift Analyzer | Trade Marketing | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 355 | Marketing Field Audit | Trade Marketing | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 356 | B2C E-commerce Website | E-commerce | PA | 4 | NOT_VERIFIED | third-party (Shopify) + fmcg-erp-system connector | M |
| 357 | B2B E-commerce Portal | E-commerce | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 358 | D2C Mobile App | E-commerce | PL | 1 | NOT_VERIFIED | fmcg-erp-system (POVU CONNECT, planned) | XL |
| 359 | PIM | E-commerce | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 360 | OMS | E-commerce | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 361 | Shopping Cart | E-commerce | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 362 | Payment Gateway Integration | E-commerce | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 363 | Marketplace Integration | E-commerce | PA | 3 | NOT_VERIFIED | fmcg-erp-system | L |
| 364 | Marketplace Listing Manager | E-commerce | PA | 2 | NOT_VERIFIED | fmcg-erp-system | L |
| 365 | Inventory Synchronization | E-commerce | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 366 | Subscription Commerce | E-commerce | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 367 | Coupon Engine | E-commerce | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 368 | Bundle Management | E-commerce | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 369 | Recommendation Engine | E-commerce | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 370 | Abandoned Cart Recovery | E-commerce | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 371 | E-commerce Analytics | E-commerce | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 372 | SEO Management | E-commerce | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 373 | CMS | E-commerce | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 374 | Product Review Management | E-commerce | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 375 | Store Locator | E-commerce | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 376 | Instant Messaging | POVU CONNECT | PA | 5 | NOT_VERIFIED | fmcg-erp-system | XL |
| 377 | Group Messaging | POVU CONNECT | PA | 5 | NOT_VERIFIED | fmcg-erp-system | L |
| 378 | Business Channels | POVU CONNECT | PA | 5 | NOT_VERIFIED | fmcg-erp-system | L |
| 379 | B2B Ordering | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 380 | Order Tracking | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 381 | Delivery Tracking | POVU CONNECT | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 382 | PUSH Notifications | POVU CONNECT | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 383 | Digital Invoices | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 384 | Account Statement | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 385 | Payment Requests | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 386 | Product Catalogue | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 387 | Personalized Offers | POVU CONNECT | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 388 | Customer Support | POVU CONNECT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 389 | Voice & Video Calling | POVU CONNECT | PA | 4 | NOT_VERIFIED | fmcg-erp-system | L |
| 390 | Business Verification | POVU CONNECT | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 391 | Consumer Loyalty Platform | Loyalty | PA | 4 | NOT_VERIFIED | fmcg-erp-system | L |
| 392 | Unique QR Reward System | Loyalty | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 393 | Digital Rewards Wallet | Loyalty | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 394 | Points Redemption | Loyalty | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 395 | Receipt Scanner | Loyalty | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 396 | Consumer Cashback | Loyalty | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 397 | Reward Coupon System | Loyalty | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 398 | Gamified Loyalty | Loyalty | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 399 | Mobile Game Integration | Loyalty | MI | 0 | NOT_VERIFIED | unassigned (not built in any repo) | XL |
| 400 | Cross-game Rewards | Loyalty | MI | 0 | NOT_VERIFIED | unassigned (not built in any repo) | XL |
| 401 | Consumer Challenges | Loyalty | MI | 0 | NOT_VERIFIED | unassigned (not built in any repo) | M |
| 402 | Digital Collectibles | Loyalty | MI | 0 | NOT_VERIFIED | unassigned (not built in any repo) | L |
| 403 | Mascot Collection System | Loyalty | MI | 0 | NOT_VERIFIED | unassigned (not built in any repo) | L |
| 404 | Product Authentication | Loyalty | PA | 6 | NOT_VERIFIED | fmcg-erp-system | M |
| 405 | Counterfeit Detection | Loyalty | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 406 | Consumer Feedback App | Loyalty | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 407 | Product Usage Guide | Loyalty | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 408 | Cleaning Assistant | Loyalty | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 409 | Home Cleaning Planner | Loyalty | MI | 0 | NOT_VERIFIED | unassigned (not built in any repo) | M |
| 410 | Product Reorder Reminder | Loyalty | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 411 | Market Intelligence | Market research | IU | 5 | NOT_VERIFIED | fmcg-erp-system | XS |
| 412 | Competitor Product Database | Market research | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 413 | Competitor Price Monitoring | Market research | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 414 | FMCG Price Index | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 415 | Price per Liter/kg Analyzer | Market research | PA | 2 | NOT_VERIFIED | fmcg-erp-system | XS |
| 416 | Market Share Analytics | Market research | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 417 | Retail Census | Market research | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 418 | Geographic Market Analysis | Market research | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 419 | Population Intelligence | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 420 | Consumer Research Platform | Market research | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 421 | Focus Group Management | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 422 | Product Concept Testing | Market research | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 423 | Price Sensitivity Analysis | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 424 | Competitor Packaging Analysis | Market research | MI | 0 | NOT_VERIFIED | unassigned (PackLab candidate) | M |
| 425 | Product Review Intelligence | Market research | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 426 | New Product Launch Tracker | Market research | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 427 | Trend Forecasting | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 428 | Market Expansion Simulator | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 429 | Export Market Intelligence | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 430 | AI Market Research Assistant | Market research | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 431 | General Ledger | Finance | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 432 | Accounts Payable | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 433 | Accounts Receivable | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 434 | Financial Accounting | Finance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 435 | Management Accounting | Finance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 436 | Cost Center Accounting | Finance | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 437 | Activity Based Costing | Finance | PA | 3 | NOT_VERIFIED | fmcg-erp-system | L |
| 438 | Fixed Asset Accounting | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 439 | Budget Management | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 440 | Financial Planning & Analysis | Finance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | L |
| 441 | Cash Flow Forecasting | Finance | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 442 | Treasury Management | Finance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | L |
| 443 | Bank Reconciliation | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 444 | Foreign Exchange Management | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 445 | Credit Control | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 446 | Debt Collection | Finance | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 447 | Expense Management | Finance | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 448 | Corporate Card Management | Finance | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 449 | Tax Management | Finance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 450 | KRA eTIMS Integration | Finance | PA | 5 | NOT_VERIFIED | fmcg-erp-system | L |
| 451 | Mobile Money Integration | Finance | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 452 | Financial Consolidation | Finance | MI | 0 | NOT_VERIFIED | fmcg-erp-system | L |
| 453 | IFRS Reporting | Finance | PA | 2 | NOT_VERIFIED | fmcg-erp-system | L |
| 454 | Product Profitability | Finance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 455 | Channel Profitability | Finance | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 456 | Customer Profitability | Finance | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 457 | Transfer Pricing Management | Finance | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 458 | Investment Appraisal | Finance | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 459 | Financial Scenario Simulator | Finance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 460 | Fraud Detection | Finance | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 461 | HRMS | HR | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 462 | ATS | HR | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 463 | Employee Onboarding | HR | PA | 3 | NOT_VERIFIED | fmcg-erp-system | M |
| 464 | Employee Self Service | HR | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 465 | Payroll Management | HR | PA | 6 | NOT_VERIFIED | fmcg-erp-system | S |
| 466 | Time & Attendance | HR | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 467 | Biometric Attendance Integration | HR | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 468 | Leave Management | HR | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 469 | Workforce Scheduling | HR | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 470 | Overtime Management | HR | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 471 | Performance Management | HR | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 472 | LMS | HR | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 473 | Skills Matrix | HR | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 474 | Succession Planning | HR | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 475 | Employee Engagement | HR | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 476 | Employee Survey | HR | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | XS |
| 477 | Benefits Management | HR | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 478 | Employee Travel Management | HR | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 479 | Workforce Analytics | HR | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 480 | Employee Offboarding | HR | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 481 | EHS Management | EHS | PA | 2 | NOT_VERIFIED | fmcg-erp-system | L |
| 482 | Incident Management | EHS | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 483 | Near Miss Reporting | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 484 | Safety Inspection | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 485 | Permit to Work | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 486 | PPE Management | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 487 | Chemical Exposure Monitoring | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 488 | Emergency Management | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 489 | Waste Management | EHS | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 490 | Hazardous Waste Tracking | EHS | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 491 | Wastewater Monitoring | EHS | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 492 | ESG Reporting | EHS | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 493 | Carbon Footprint Calculator | EHS | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | XS |
| 494 | Product Lifecycle Assessment | EHS | PA | 3 | NOT_VERIFIED | fmcg-erp-system | L |
| 495 | Water Footprint | EHS | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 496 | Recycling Management | EHS | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 497 | EPR Management | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 498 | Environmental Compliance | EHS | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 499 | Safety Training | EHS | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | XS |
| 500 | Occupational Health Records | EHS | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 501 | EMS | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 502 | Solar Monitoring | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 503 | Battery Management Integration | Energy | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 504 | Electricity Consumption Analytics | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 505 | Peak Demand Management | Energy | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 506 | Generator Monitoring | Energy | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 507 | Water Management System | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 508 | RO Monitoring | Energy | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 509 | Steam Management | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 510 | Compressed Air Monitoring | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 511 | HVAC Monitoring | Energy | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 512 | Energy Cost Allocation | Energy | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 513 | Utility Consumption Forecast | Energy | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 514 | Water Leak Detection | Energy | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 515 | Building Management System | Energy | MI | 0 | NOT_VERIFIED | third-party | M |
| 516 | Legal Management | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 517 | Contract Lifecycle Management | Legal | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 518 | License Management | Legal | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | XS |
| 519 | Regulatory Calendar | Legal | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 520 | KEBS Compliance Management | Legal | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 521 | Product Registration | Legal | PA | 4 | NOT_VERIFIED | fmcg-erp-system + FormuLab | M |
| 522 | Trademark Management | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 523 | Intellectual Property Management | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 524 | Legal Case Management | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 525 | Data Privacy Management | Legal | PA | 6 | NOT_VERIFIED | fmcg-erp-system | M |
| 526 | Consent Management | Legal | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 527 | Policy Management | Legal | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 528 | Regulatory Change Monitor | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | M |
| 529 | Insurance Management | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 530 | Corporate Governance | Legal | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 531 | IAM | IT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 532 | SSO | IT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 533 | RBAC | IT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 534 | MFA | IT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 535 | ITSM | IT | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 536 | IT Asset Management | IT | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 537 | Network Monitoring | IT | PL | 1 | NOT_VERIFIED | third-party | S |
| 538 | Server Monitoring | IT | PA | 4 | NOT_VERIFIED | fmcg-erp-system | S |
| 539 | SIEM | IT | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 540 | Endpoint Security Integration | IT | MI | 0 | NOT_VERIFIED | third-party | S |
| 541 | Backup Management | IT | IV | 7 | RECORDED_DR_DRILL | fmcg-erp-system | S |
| 542 | Disaster Recovery | IT | PA | 6 | NOT_VERIFIED | fmcg-erp-system | M |
| 543 | Secrets Management | IT | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 544 | Vulnerability Management | IT | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 545 | API Gateway | IT | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 546 | Integration Platform | IT | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | M |
| 547 | Software License Management | IT | MI | 0 | NOT_VERIFIED | fmcg-erp-system | XS |
| 548 | Audit Logging | IT | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 549 | Application Monitoring | IT | IV | 7 | TESTS_ONLY | fmcg-erp-system | S |
| 550 | Mobile Device Management | IT | PL | 1 | NOT_VERIFIED | third-party | S |
| 551 | Business Intelligence | AI & Analytics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 552 | Enterprise Data Warehouse | AI & Analytics | PA | 6 | NOT_VERIFIED | fmcg-erp-system + third-party | M |
| 553 | Data Lake | AI & Analytics | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 554 | ETL/ELT Platform | AI & Analytics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 555 | Data Quality Management | AI & Analytics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 556 | Data Catalog | AI & Analytics | PA | 3 | NOT_VERIFIED | fmcg-erp-system | S |
| 557 | Predictive Analytics | AI & Analytics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 558 | AI Demand Forecasting | AI & Analytics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 559 | Dynamic Pricing Assistant | AI & Analytics | IV | 7 | RUNTIME_ONLY | fmcg-erp-system | S |
| 560 | Revenue Growth Management | AI & Analytics | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |
| 561 | Price Pack Architecture | AI & Analytics | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 562 | AI Procurement Assistant | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 563 | AI Production Planner | AI & Analytics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 564 | AI Sales Assistant | AI & Analytics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 565 | AI Finance Assistant | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 566 | AI HR Assistant | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 567 | AI Quality Assistant | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 568 | AI Marketing Assistant | AI & Analytics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 569 | AI Document Processing | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | M |
| 570 | AI Translation Platform | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 571 | AI Corporate Knowledge Assistant | AI & Analytics | IV | 7 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 572 | AI Agent Orchestrator | AI & Analytics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | XS |
| 573 | Workflow Automation | AI & Analytics | IV | 8 | TESTS_AND_RUNTIME | fmcg-erp-system | S |
| 574 | RPA | AI & Analytics | MI | 0 | NOT_VERIFIED | third-party | XS |
| 575 | CEO AI Dashboard | AI & Analytics | PA | 5 | NOT_VERIFIED | fmcg-erp-system | S |
| 576 | CAFM | Facilities | PA | 2 | NOT_VERIFIED | fmcg-erp-system | M |
| 577 | Visitor Management | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 578 | Contractor Management | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 579 | Access Control Integration | Facilities | MI | 0 | NOT_VERIFIED | third-party | S |
| 580 | CCTV Management Integration | Facilities | MI | 0 | NOT_VERIFIED | third-party | S |
| 581 | Perimeter Security Monitoring | Facilities | MI | 0 | NOT_VERIFIED | third-party | S |
| 582 | Gate Pass Management | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 583 | Weighbridge Integration | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 584 | Canteen Management | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 585 | Employee Transport | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 586 | Cleaning Schedule Management | Facilities | PA | 2 | NOT_VERIFIED | fmcg-erp-system | S |
| 587 | Pest Control Management | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | S |
| 588 | Parking Management | Facilities | MI | 0 | NOT_VERIFIED | fmcg-erp-system | XS |
| 589 | Facility Space Planning | Facilities | MI | 0 | NOT_VERIFIED | third-party | S |
| 590 | Construction Project Management | Facilities | PA | 4 | NOT_VERIFIED | fmcg-erp-system | M |

## 9. Limitations
- **No signed-in page was re-opened during this audit.** UI runtime evidence is the recorded M52 persona matrix. About 55k of its PASS cells were produced at commits before f7a6743, and 3,204 cells are BLOCKED, mostly because the seed lacks records.
- **DB-gated suites were not re-run** (session rule). Their evidence is the M52 run at `013f9d7`, which is 70 commits before the audited HEAD. Some newer DB tests (for example MK-1/MK-2 marketing, WhatsApp consent, workflow crash-resume) have no recorded DB run.
- **The no-DB run included the other agent's uncommitted tree.** It produced 2,302 passed against 2,304 expected; the difference was not investigated.
- **FormuLab and PackLab** were not launched or tested here; their recorded results are cited. The PackLab iOS capture app has never been built on this Windows machine.
- **Official web facts.** Daraja, the OSCU spec text, NSSF 2026 figures, SHIF minimum, NITA, DSAR deadline, NEMA and EPR could not be fully confirmed on official pages; each is marked UNVERIFIED.
- **Verification basis.** For IMPLEMENTED_VERIFIED rows, the basis is derived from each row's recorded test text. 12 rows rest on persona UI cells alone; workers flagged about 20 further rows as "page-walk heavy". A stricter reading would move those rows to IMPLEMENTED_UNVERIFIED 5-6. The test-backed figure (230, 39.0 %) is the conservative number.
- **Scoring judgement.** Doubtful judgement calls noted by the workers are kept in each row's text. Examples: 23/24 MRP II/APS, 77/81 PackLab capture on unvalidated hardware, 117 EAM, 209 "real-time" ETA, 404 lot-level authentication.

## Appendix A. Kenya operating constraints: full findings


Audited code: fmcg-erp-system @ 9fd3abd (working tree; `backend/app/api/v1/endpoints/payroll_ke.py` has a one-line uncommitted change by another agent, list limit only). Web facts checked 2026-11-30. Anything not confirmed on an official page is marked **UNVERIFIED**. All ERP evidence below is local code, simulator or synthetic-seed evidence. None of it is live validation.

### A.1. KRA eTIMS (capabilities 449 and 450)

**What is coded**
- Two connectors, `backend/app/services/etims_connector.py`:
  - `SimulationETIMSConnector` (:156-282) is the default (`ETIMS_PROVIDER="simulation"`, `backend/app/core/config.py:424`). It returns fake acceptance and supports reject/error test flags (:179-205).
  - `HttpETIMSConnector` (:284-381) is self-described as a "skeleton ... Not production-ready" (:286-290). It has no authentication: `# TODO: add provider-specific auth header` (:305-306). It posts to a configurable path that defaults to `/api/method/saveSales` (config.py:427), which is a middleware-style path, not the KRA OSCU path.
- The payload builder `build_etims_payload` (:112-153) uses simplified, home-made field names: `invoiceNo`, `invoiceDate`, `custNm`, `subtotal`, and `itemList` with `taxRt` as a fraction. Tax-type mapping (:86-98) is A exempt, B 16 %, C zero, D non-VAT, E 8 %. Line `taxAmt` is computed in float (:126).
- Not coded:
  - OSCU device initialisation (`selectInitOsdcInfo` / `cmcKey`)
  - item registration
  - code-list sync
  - purchase/import sync
  - stock-IO/stock-master reporting
  - VSCU (local JAR) mode
  - Searching `cmcKey|selectInitOsdc|saveItem|insertStockIO|selectCodeList` finds 0 hits.
- `cancel_invoice` exists, but eTIMS corrections are normally done with credit notes: **UNVERIFIED** against the spec text.
- API: `POST /api/v1/tax/etims/submit/{invoice_id}`, `/retry`, `/cancel`, `/status/{id}/poll`, `GET /etims/provider/health` (`backend/app/api/v1/endpoints/tax_regulatory.py:359-570`). Payroll has its own `POST /payroll-ke/etims/submit` (payroll_ke.py:450).
- UI: `frontend/src/app/dashboard/finance/etims/page.tsx`. Persona matrix `nav:finance#etims`: 54 ALLOW PASS and 18 DENY PASS.
- Tests (no-DB run today):
  - `test_etims_skeleton.py`: 6 passed
  - `test_task005_1a_etims_models.py`: 10 passed

**Official facts**
- [KRA eTIMS system-to-system page](https://www.kra.go.ke/business/etims-electronic-tax-invoice-management-system/learn-about-etims/etims-system-to-system-integration):
  - OSCU is for always-online invoicing; VSCU is for bulk or not-always-online invoicing.
  - Self-integration or a KRA-certified third-party integrator.
  - The integration requires "development, testing, vetting, and certification".
  - A sandbox exists.
- [OSCU spec v2.0 PDF](https://www.kra.go.ke/images/publications/OSCU_Specification_Document_v2.0.pdf) link annotations name the sandbox `https://etims-api-sbx.kra.go.ke/etims-api/` and production `https://etims-api.kra.go.ke/etims-api/`. The PDF text layer could not be decoded, so the function names and header names (`tin`/`bhfId`/`cmcKey`) are **UNVERIFIED**.

**Verdict**
- PARTIAL. The invoice-side workflow, state machine, retry and UI are there. A real OSCU/VSCU client against the KRA schema is not.
- Blockers:
  - REAL_ACCOUNT: KRA PIN, eTIMS sandbox registration, device/branch
  - REGULATORY: KRA certification of the integration
  - SANDBOX: the KRA sandbox needs registration

### A.2. M-PESA / Safaricom Daraja (capabilities 362, 385 and 451)

**What is coded**
- `backend/app/services/mpesa_daraja_service.py`:
  - OAuth `/oauth/v1/generate` (:73-81)
  - STK Push `/mpesa/stkpush/v1/processrequest` (:101-146): Password is base64(shortcode + passkey + timestamp) (:67)
  - STK Query `/mpesa/stkpushquery/v1/query` (:174-192)
  - Reversal `/mpesa/reversal/v1/request` (:209-223)
  - Base URLs: sandbox `https://sandbox.safaricom.co.ke` or production `https://api.safaricom.co.ke`, or a local simulator override (config.py:338-346)
- A second, overlapping service exists: `backend/app/services/mpesa_service.py` (sales-order STK, query, settlement). The `*_delegation` tests show the delegation between the two.
- Callback security, `backend/app/core/callback_security.py:18-28`:
  - a shared-secret `?token=` in the callback URL, compared with `hmac.compare_digest`
  - no Safaricom source-IP allow-list
  - no comparison of the callback `Amount`/`PhoneNumber` with the requested transaction: `mpesa_service.handle_callback` (:92-170) accepts `amount` but never checks it
- Idempotency:
  - row lock with `FOR UPDATE`, and replays of a COMPLETED transaction are ignored (mpesa_service.py:104-121)
  - `idempotency_key=checkout_id` (mpesa_daraja_service.py:317, :413)
- Reconciliation: `/finance/mpesa/reconciliation`, `/auto-match` (finance.py:363-407).
- Unconfigured behaviour: when no credentials are set, `_stk_push_request` returns a **simulated success** flagged `_simulated: True` (mpesa_daraja_service.py:114-125). This is labelled, but it is a soft-success path rather than fail-closed.
- **Not coded:**
  - C2B Register URL with validation/confirmation (paybill/till payments made outside STK)
  - B2C (refunds/payouts to customers, distributor commissions)
  - B2B
  - Transaction Status API (other than STK query)
  - Account Balance
  - Searching `c2b|b2c|registerurl` gives 0 hits in `backend/app`.
- Tests:
  - DB: `test_m52_s01_t016_mpesa_so_db.py` PASS in the M52 gate run at 013f9d7 (7 passed)
  - no-DB today: `test_m52_re22_mpesa_reversal` 2 passed / 1 skipped; `test_mpesa_service_delegation` 3 passed; `test_moto_sales_mpesa_delegation` 3 passed
  - Persona: 48 `portal pay_mpesa` cells FAILed on seed data at f7a6743; commit 5117f87 says it fixed and re-ran them (`coordination/milestones/M52/personas/COVERAGE_AUDIT.md`)

**Official facts**
- The Daraja portal is rendered with JavaScript, and `developer.safaricom.co.ke/APIs` returned 404 to the fetcher. Endpoint paths are therefore **UNVERIFIED** on the official portal today; they match the M48 matrix, which also marked Daraja UNVERIFIED.
- A [Safaricom EOI document](https://www.safaricom.co.ke/images/Downloads/Tender_Documents/EOI_Safaricom_M-PESA_Integration_V1_002.pdf) confirms:
  - C2B register URL with validation and confirmation
  - validation must be activated by the shortcode owner
  - HTTPS in production
  - B2C callbacks are not retried, so the Transaction Status query is needed
- Callback IP allow-listing: **UNVERIFIED** (no official source found).

**Verdict**
- STK collection, query and reversal: IMPLEMENTED (simulator-verified). C2B, B2C and B2B: MISSING.
- Blockers: REAL_ACCOUNT (paybill/till shortcode, Daraja go-live approval, initiator credential); SANDBOX (Daraja sandbox app).

### A.3. Kenya payroll (capability 465)

**What is coded** (`backend/app/services/payroll_ke_service.py`)
- PAYE bands (:47-51): 10 % up to 24,000; 25 % to 32,333; 30 % to 500,000; 32.5 % to 800,000; 35 % above. Personal relief is KES 2,400 (:33).
- SHIF (:211-223): 2.75 %, minimum KES 300, from Oct 2024. NHIF tiers are used before that date (:290-294).
- NSSF (:217-231): dated limits `[(2025,2): LEL 8,000 / UEL 72,000, (2024,2): 7,000 / 36,000]`, at 6 % for the employee and 6 % for the employer.
- Affordable Housing Levy (AHL): 1.5 % for the employee and the same again for the employer (:296-300, :341-348). NITA: a flat KES 50 a month for the employer (:343).
- Run → calculate → approve → payslips → GL journal (payroll_ke.py:204-405; service :740-760). Reports are `paye`, `nhif`, `nssf` and `summary` (payroll_ke.py:378-405). ESS payslips are at `ess_self.py:225`.
- Tests:
  - `test_m52_t019_payroll_ke_rules.py`: 3 passed (SHIF and NSSF only)
  - `test_m39_payroll_gl_db.py`: PASS in the M52 gate DB run (10 tests)
  - `test_gap011_hrms_payroll_access.py`: 7 passed
- Persona: `nav:payroll*` has ALLOW PASS cells. Approve/create actions on `payroll/runs/[id]` are partly BLOCKED (18 and 24 cells).

**Official facts and discrepancies**
- **PAYE bands and relief: match.** [KRA "More about PAYE"](https://www.kra.go.ke/helping-tax-payers/faqs/more-about-paye) gives the same five bands and KES 2,400 relief, effective 1 July 2023.
- **DEFECT, taxable pay since December 2024.** [KRA public notice 2157](https://www.kra.go.ke/news-center/public-notices/2157-amendments-to-paye-computation-pursuant-to-the-tax-laws-amendment-act,-2024) says that under the Tax Laws (Amendment) Act 2024, in force 27 Dec 2024 and applying from the December 2024 PAYE computation:
  - SHIF and AHL contributions are deductible before PAYE.
  - Pension contributions are capped at KES 30,000 a month.
  - Post-retirement medical fund (PRMF) contributions are capped at KES 15,000 a month.
  - Mortgage interest is capped at KES 30,000 a month.
  - Affordable Housing Relief and PRMF relief are removed.
  - The code computes `taxable = gross - NSSF` only (payroll_ke_service.py:267-268). It omits the SHIF and AHL deductions, so PAYE is **over-deducted** for every period from Dec 2024 on.
  - No pension, PRMF or mortgage deduction inputs exist.
- **DEFECT, NSSF Year 4 (from Feb 2026) missing.** The latest phase in the code is Feb 2025 (8,000 / 72,000). An official [NSSF "Notice to employers Year 4 2026"](https://www.nssf.or.ke/notice-to-employers-year-4-2026-nssf-contribution-rates) dated 18 Feb 2026 exists, but its figures are only in an image. PwC and KPMG Kenya alerts report LEL 9,000 / UEL 108,000 from 1 Feb 2026. The figures are **UNVERIFIED on official text**; the existence of the notice is verified.
  - Today is Nov 2026, so every 2026 period from February on is computed with the Year 3 limits.
  - The comment at :75-78 ("from Feb 2025 ... max 4,320") is internally consistent but stale.
- **Minor: off-by-one in `_calc_paye`** (:192-196). For band 1 (`lower = 0`), `min(T, 24000) - 0 + 1` taxes 24,001 shillings, which over-taxes by KES 0.10 a month. Later bands use lower = n+1 and are correct.
- **SHIF minimum KES 300: UNVERIFIED.** SHA documents confirm 2.75 % but not the floor.
- **Missing statutory outputs.** There is:
  - no P9 (KRA publishes a [P9 template 2025](https://www.kra.go.ke/images/publications/P9-FORM-Template-2025.pdf))
  - no iTax P10 / PAYE CSV
  - no NSSF return file (NSSF publishes a [return file specification](https://selfservice.nssf.or.ke/wp-content/uploads/download-manager-files/Return%20Specifications.pdf))
  - no SHA or AHL remittance file
  - Searching `p9|p10|itax` finds 0 hits.
- NITA at KES 50 a month per employee is plausible but **UNVERIFIED** on an official page.

**Verdict:** PARTIAL (maturity about 6). The engine and workflow exist, but two statutory-rule defects affect current periods, and the statutory returns are missing.

### A.4. KEBS (capabilities 520, 521, 92 and 144)

- Coded:
  - certificate register `regulatory_certificates` with `CertAuthority.KEBS` (`backend/app/models/regulatory_certs.py:12-77`), expiry tracking `GET /regulatory-certs/expiring` (`endpoints/regulatory_certs.py:150`) and audit entries
  - tax/regulatory flags with `KEBS_STANDARD` (`backend/app/models/tax_regulatory.py:42`)
  - an NPD checklist flag `kebs_check` (`endpoints/npd_workflow.py:30`)
  - a brand-asset flag `kebs_mark` (`endpoints/brand_assets.py:34`)
- The connector catalogue lists "KEBS Standards API" as `coming_soon` (`endpoints/integrations.py:867`). KEBS publishes no public API for this; the KIMS portal is manual, **UNVERIFIED**.
- Not coded:
  - a Standardization Mark permit application, renewal and fee workflow
  - PVoC / CoC tracking on imports: no `coc`/`pvoc` fields; logistics only has an `IMPORT_DECLARATION` document type (`backend/app/models/logistics.py:67`)
  - Import Standardization Mark (ISM) stickers
  - test-report linkage to the permit
- The NPD defaults are food-oriented: `allergen_review`, `haccp_review`, `nutritional_calc` (`npd_workflow.py:30`). They do not fit POVU home/personal-care products, where the right checks would be KS standards for detergents and cosmetics, the Pharmacy and Poisons Board for some cosmetics, and GHS/SDS.
- Official facts ([KEBS QA FAQs](https://www.kebs.org/wp-content/uploads/2024/11/FAQs-Quality-Assurance.pdf), [PVoC manual v12](https://www.kebs.org/wp-content/uploads/2023/09/PVOC-MANUAL_v12.pdf)):
  - The Standardization Mark is valid for 2 years, issued via KIMS after an inspection.
  - Imports need a PVoC CoC or a destination inspection, at 0.6 % of the customs value (minimum USD 265, maximum USD 2,700).
  - The documents are dated 2023-2024. Re-check them.
- **Verdict:** 520 PARTIAL (register only); 521 PARTIAL. Blockers: REGULATORY (actual permits require a running factory and product samples) and FACTORY_OPS.

### A.5. English and Swahili (owner requirement; capability 570 adjacent)

- Catalogs in `frontend/src/lib/i18n/messages/*.json` hold 19,983 keys per locale across 7 files, with en, sw and tr all at the same counts:

| File | Keys |
|---|---|
| staff_ui | 15,928 |
| backend_messages | 3,564 |
| portal | 186 |
| staff | 119 |
| public | 108 |
| common | 39 |
| docs | 39 |

- Measured on 2026-11-30:
  - empty sw values: 0
  - sw strings identical to en for words of 4 or more letters: 176 (likely untranslated or brand terms)
  - `node frontend/scripts/i18n-report.mjs`: `missing_sw: []` for every catalog
- The M52 gate records `test:i18n` 5/5 (`coordination/milestones/M52/gate/GATE_REPORT.md`).
- Gap: Kiswahili native-speaker review is still an open owner item (TASKS.md owner decisions; M52 re-score method note). The translations are not human-verified. Ads, social and audience screens are judged in English only, by owner decision.
- Verdict: implemented and verified for key coverage. Linguistic quality is unverified.

### A.6. Offline field sales (capabilities 218, 219, 217 and 126)

- Service worker `frontend/public/sw.js` (66 lines):
  - static/offline-page cache only
  - the header states "ERP writes are never queued offline" (:4)
  - push and notificationclick handlers (:49-66)
- Offline outbox exists **only for van-sales POS**:
  - `frontend/src/lib/van_outbox.ts` stores in **localStorage** (not IndexedDB), keyed per user and van (M52 LG-4)
  - each sale and payment carries an `offline_id`
  - `POST /api/v1/van-sales/vans/{van_id}/sync` (`backend/app/api/v1/endpoints/van_sales.py:329-335`) leads to `process_sync`, which skips duplicates by `offline_id` (`duplicates_skipped`) and collects per-row errors (`backend/app/services/van_sales_service.py` around :505-570)
- Conflict handling is server-wins with error lists. There is no UI to resolve stock or price conflicts and no offline price/stock snapshot policy.
- The field app (`/dashboard/field`), pre-sales orders, merchandising and collections have **no offline queue**: they need connectivity.
- localStorage has a small quota of about 5 MB and is not encrypted at rest on the device.
- The van outbox has a unit test (`frontend/tests/unit/van-outbox.test.mjs`, per the source comment). Persona `ext:field:act:van_stock` is BLOCKED in 6 of 6 cells.
- Verdict: 218 PARTIAL (van POS only); 219 implemented. POVU CONNECT (M53-M55, TASKS.md) plans offline/reconnect: PLANNED.
- Real-device testing on low-end Android in poor coverage: HARDWARE (owner phone pending, see the score-targets memory).

### A.7. Kenya Data Protection Act 2019 / ODPC (capabilities 525, 526 and 527)

**What is coded**
- Consent register with double opt-in, suppression, signed unsubscribe and keyed-hash IPs (`backend/app/services/crm_outbound_service.py`; documented in `docs/PRIVACY_RETENTION.md`). WhatsApp consent is in `test_m52_rf_mk2_whatsapp_consent`.
- Retention purge jobs for chats, web events, lead submissions, e-mail events and others (PRIVACY_RETENTION.md table).
- Consent anonymisation `crm_outbound_service.anonymise_consent`. This is a **backend function only**: no API and no UI. An administrator must run it in code, and other records must be erased screen by screen (PRIVACY_RETENTION.md "Anonymising").
- Sensitive-field masking and reveal with permission (`backend/app/api/v1/endpoints/sensitive_data.py:20-57`).
- Social-listening author opt-out and erasure (`endpoints/social_m49.py:210-215`).
- Audit log; RLS company isolation (`docs/MULTI_COMPANY.md`).
- Tests: `test_m36_outbound_consent_db.py` and `test_m48_s01_t022_consent_outbound.py` PASS in the M52 DB run.

**Not coded**
- data-subject request (DSAR) intake and tracking, or a person-wide export across modules
- a one-step erasure or rectification workflow
- breach register and the 72-hour ODPC notification workflow
- ODPC registration record (controller/processor)
- data protection impact assessment (DPIA) register
- record of processing activities
- cross-border transfer register. This matters because AI providers (Gemini/OpenAI) and ad/social platforms process data outside Kenya.
- data protection officer (DPO) role
- Searching `dsar|breach|odpc|data protection act` finds 0 hits in `backend/app`.

**Official facts**
- [Data Protection Act No. 24 of 2019 (ODPC copy)](https://www.odpc.go.ke/wp-content/uploads/2024/02/TheDataProtectionAct__No24of2019.pdf), s.43:
  - the controller notifies the Data Commissioner within 72 hours of becoming aware of a breach with real risk of harm
  - the processor notifies the controller within 48 hours where practicable
- Registration with the Data Commissioner is mandatory, subject to thresholds (ODPC guidance).
- The DSAR response deadline is **UNVERIFIED**: there is no official confirmation of a specific number of days.

**Verdict**
- 526 Consent Management: IMPLEMENTED_VERIFIED for CRM, WhatsApp and outbound.
- 525 Data Privacy Management: PARTIAL.
- 527 Policy Management: not a privacy item; out of scope here.
- Blockers: REGULATORY (ODPC registration needs an operating legal entity).

### A.8. Backlog classification by what validation needs

Each group lists the capability IDs and the work.

**1. Completable now** (pure software, local tests):
- 465: fix the post-Dec-2024 taxable pay (SHIF and AHL deductible; pension, PRMF and mortgage inputs), add the NSSF Feb 2026 phase, fix the band off-by-one, and generate P9, P10/iTax CSV, NSSF return and SHA/AHL files from published templates
- 525: DSAR, erasure API/UI, breach register with the 72-hour clock, ODPC/DPIA/processing/cross-border registers
- 520, 521: KEBS permit, PVoC/CoC and ISM tracking
- 218: generalise the van outbox to the field app (IndexedDB, conflict UI)
- 92: replace the food-oriented NPD regulatory checklist with home/personal-care checks
- 451: check the M-Pesa callback amount; fail closed when unconfigured
- i18n: review the 176 sw==en strings

**2. Testable with public APIs or public documents** (no account):
- 450: build the payload against the OSCU/VSCU spec PDFs from KRA
- 465: P9/P10 and NSSF return formats from public templates
- 451: Daraja request/response shapes from the Daraja docs (needs a browser; the portal is rendered with JavaScript)
- 263-267, 296-315 (ads/social): see the M48 CAPABILITY_MATRIX

**3. Needs sandbox or simulated services:**
- 450: KRA eTIMS sandbox (`etims-api-sbx.kra.go.ke`), which needs sandbox registration with a PIN
- 451, 362, 385: Daraja sandbox app (free developer account), plus the local Daraja simulator already used
- 280-282: Mailpit/SMTP, the WhatsApp Cloud API test number
- 402-404 product authentication: none

**4. Needs real accounts or credentials:**
- 450: KRA PIN, eTIMS production device/branch registration and certification
- 451: M-Pesa paybill/till, Daraja go-live, B2C initiator
- 263-267: Meta/Google/TikTok/LinkedIn ad accounts
- 296-297: social pages
- 356, 363: Shopify store and marketplaces
- 280: corporate mail domain
- 255, 389: telephony provider
- 532: corporate IdP for SSO

**5. Needs physical hardware:**
- 34, 35, 36, 110, 127: SCADA/PLC/IoT/machine vision
- 49, 583: weighing scales, weighbridge
- 153: RFID
- 467: biometric attendance
- 579, 580: access control, CCTV
- 502-511: energy meters, solar, battery, generator, RO, steam, compressed air, HVAC
- 198, 213: GPS trackers
- 126, 201: real Android phones for offline and field testing

**6. Needs actual factory operations:**
- 21-50: MES, OEE, batch records, CIP and yield on real lines
- 97-99, 102: QC on real samples
- 113, 114: cleaning validation, hygiene
- 116-123: maintenance history
- 159, 160: real stock counts
- 466: time and attendance with real staff
- 482-491: EHS incidents, waste, wastewater
- 493: carbon footprint data
- 497: EPR obligations once products are on the market

**7. Needs regulatory approval:**
- 450: eTIMS integration certification
- 520, 521: KEBS Standardization Mark and product permits
- 63, 64: SDS/GHS conformity for detergents
- Pharmacy and Poisons Board registration where cosmetic claims apply: **UNVERIFIED** scope
- 525: ODPC registration as data controller/processor
- 489, 490, 498: NEMA licences (effluent, waste); not researched, **UNVERIFIED**
- 497: EPR registration under the Sustainable Waste Management Act 2022; not researched, **UNVERIFIED**
- 462-465: employer registration with NSSF, SHA and KRA (operational registration rather than approval)

### A.9. Outdated or incorrect rules in code (summary)

| # | Rule | Code | Official | Severity |
|---|---|---|---|---|
| 1 | PAYE taxable pay | gross - NSSF (payroll_ke_service.py:267-268) | Since Dec 2024, SHIF and AHL are also deductible; pension, PRMF and mortgage deductions are capped (KRA notice 2157) | High: over-deduction of PAYE |
| 2 | NSSF limits | newest phase Feb 2025: 8,000 / 72,000 (:218) | Year 4 notice dated 18 Feb 2026 exists; 9,000 / 108,000 per PwC/KPMG (official figures UNVERIFIED, image only) | High for 2026 periods |
| 3 | PAYE band 1 | counts 24,001 shillings (:193) | 24,000 | Low: KES 0.10 a month |
| 4 | eTIMS payload | home-made schema, no auth, middleware path | OSCU/VSCU spec with certification | Blocks live use (known, labelled skeleton) |
| 5 | M-Pesa callback | Amount not compared; token-only security | — (IP allow-list UNVERIFIED) | Medium (hardening) |
| 6 | NPD regulatory checklist | food (allergen/HACCP/nutrition) | home-care: KS standards, GHS/SDS | Low (fit) |

