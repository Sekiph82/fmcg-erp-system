# M57.S04.T002: specialist rows of the 590 capability inventory (received 2026-12-09)

These are peer reports, relayed by the specialists' Claude sessions. They have not been re-verified here.

Inventory: `docs/POVU_SOFTWARE_CAPABILITIES_590.md`. Row format: `id | capability | status | specialist tasks | commit/PR | evidence path`.

Reconciliation rule: when ERP also implements a row, ERP owns the row and the specialist entry counts as specialist evidence. A row is never counted twice.

## FormuLab (main 51a44f1): 46 rows, 17 DONE, 29 PARTIAL

Method: starts from FormuLab `docs/audits/POVU_590_FORMULAB_MATRIX.csv` (570da47), updated with the ECO-01..03 work.

DONE = full specialist (R&D/lab/regulatory) scope. PARTIAL = only part of the row, or an enterprise/IT capability that ERP owns.

009 | Document Management | PARTIAL | REF-01.012, ECO-03.005 | 1409d65 | apps/desktop/src/components/dataExchange/connectors/SupplierAcquiredDocumentsScreen.tsx
010 | Digital Approval | PARTIAL | ECO-01.006, ECO-01.007, ECO-03.007, COUNCIL-01.001 | 066ade3 | docs/APPROVAL_WORKFLOW.md
011 | Electronic Signature | PARTIAL | ECO-01.006, ECO-01.007 | aa2adbe | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
029 | Recipe Management | PARTIAL | ECO-03.007 | 066ade3 | docs/ecosystem/FORMULAB_ECO03_REHEARSAL.md
051 | Formulation Management | DONE | FVL-01, FVL-02, FVL-03, FVL-11, REF-01 | 5c1a387 | docs/FORMULA_BUILDER.md
052 | Chemical Database | DONE | REF-01.005, REF-01.009, ECO-01.010 | 73d4ea2 | docs/RAW_MATERIALS.md
053 | Raw Material Intelligence | DONE | REF-01.012, REF-01.013 | 4860f8f | docs/RAW_MATERIALS.md
054 | AI Formulation Assistant | DONE | FVL-01, FVL-02, FVL-03, REF-01.014 | 85d4d48 | docs/SOLVER_ARCHITECTURE.md
055 | Scientific Literature Analyzer | DONE | FVL-01.003..007 | 67fc94a | docs/PHASE14_LITERATURE_INTELLIGENCE_ARCHITECTURE.md
056 | Patent Intelligence | PARTIAL | ECO-01.014 | 4fc672c | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
057 | Formula Cost Optimizer | DONE | FVL-03.003, FVL-03.005, FVL-08.004, FVL-08.005 | c2ef4e5 | docs/ADVANCED_OPTIMIZER.md
058 | Chemical Compatibility | DONE | FVL-03.008 | cd19551 | docs/COMPATIBILITY_ENGINE.md
059 | Stability Study Management | DONE | FVL-05.006, ECO-03.008 | ea1aa3c | docs/STABILITY_STUDIES.md
060 | Sample Management | DONE | ECO-01.015 | 7eed1eb | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
061 | ELN | DONE | ECO-01.016 | 7eed1eb | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
062 | LIMS | PARTIAL | FVL-06.006, FVL-06.010, ECO-01.015 | 2f4ef98 | docs/LABORATORY_TRIALS.md
063 | SDS Management | DONE | REF-01.012, ECO-01.012, ECO-03.005 | 1409d65 | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
064 | GHS Classification Assistant | DONE | ECO-01.011 | 3e0c85c | docs/SAFETY_ENGINE.md
065 | Product Specification Management | DONE | FVL-04.005 | 1d96ff5 | docs/DATA_EXCHANGE_TEMPLATE_CATALOG.md
068 | Formulation Version Control | DONE | ECO-01.005, ECO-02.007 | 65936b3 | docs/FORMULA_VERSIONING.md
069 | Competitor Formula Analysis | PARTIAL | legacy (reverse formulation) | 1144e0d | docs/DATA_EXCHANGE_TEMPLATE_CATALOG.md
070 | Fragrance Management | PARTIAL | ECO-01.013 | 3e0c85c | docs/REGULATORY_RULES.md
071 | Regulatory Ingredient Checker | DONE | FVL-03.010, ECO-01.013, ECO-01.019 | fa96142 | docs/REGULATORY_ENGINE.md
072 | Pilot Production Management | PARTIAL | ECO-03.008 | ea1aa3c | docs/ecosystem/FORMULAB_HANDOFF_STATUS.md
073 | Scale-up Calculator | PARTIAL | ECO-01.018 | 6cc653f | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
074 | DOE | DONE | FVL-09.001, FVL-09.010 | b1097c0 | docs/DESIGN_OF_EXPERIMENTS.md
075 | Product Efficacy Testing | PARTIAL | FVL-06, ECO-01.017 | 2afd7f2 | docs/CLAIM_EVIDENCE.md
089 | Artwork Approval System | PARTIAL | legacy (label reviews) | 36c7fec | docs/LABEL_REVIEWS.md
092 | Label Compliance Checker | DONE | legacy (formula-label consistency) | 36c7fec | docs/FORMULA_LABEL_CONSISTENCY.md
100 | CAPA Management | PARTIAL | FVL-05.008, FVL-10.004 | b1c52ba | docs/CORRECTIVE_ACTIONS.md
101 | Nonconformance Management | PARTIAL | legacy (trial execution) | 628b586 | docs/TRIAL_EXECUTION.md
112 | Microbiology Lab Management | PARTIAL | ECO-01.017 | 2afd7f2 | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
520 | KEBS Compliance Management | PARTIAL | FVL-03.010 | fa96142 | docs/EAC_MARKET_PROFILES.md
521 | Product Registration | PARTIAL | legacy (regulatory dossiers) | b81aef9 | docs/DOSSIER_SUBMISSIONS.md
528 | Regulatory Change Monitor | PARTIAL | ECO-01.019 | 511cfd6 | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
531 | IAM | PARTIAL | ECO-02.004, ECO-03.002 | 08171c6 | docs/PHASE13_IDENTITY_SECURITY_ARCHITECTURE.md
532 | SSO | PARTIAL | ECO-03.002, ECO-03.011 | 51a44f1 | docs/ecosystem/FORMULAB_ECO03_REHEARSAL.md
533 | RBAC | PARTIAL | ECO-02.004 | 8a83350 | docs/ecosystem/FORMULAB_ECO02_ACCEPTANCE.md
534 | MFA | PARTIAL | ECO-01.007 | aa2adbe | docs/ecosystem/FORMULAB_ECO01_VERIFICATION.md
541 | Backup Management | PARTIAL | ECO-02.009, FVL-11.008 | e1ac70b | docs/PHASE11_BACKUP_RESTORE_ARCHITECTURE.md
542 | Disaster Recovery | PARTIAL | ECO-02.009 | e1ac70b | docs/PHASE11_BACKUP_RESTORE_ARCHITECTURE.md
543 | Secrets Management | PARTIAL | REV-01.013 | 8dc0115 | docs/PHASE13_IDENTITY_SECURITY_ARCHITECTURE.md
546 | Integration Platform | PARTIAL | FVL-04.013, FVL-04.024, ECO-03.003, ECO-03.004, ECO-03.007 | 64ac6fb | docs/FVL04_EXTERNAL_SOURCE_CONNECTOR_ARCHITECTURE.md
548 | Audit Logging | PARTIAL | ECO-02.004, FVL-08.007 | 8a83350 | docs/ecosystem/FORMULAB_ECO02_ACCEPTANCE.md
557 | Predictive Analytics | PARTIAL | FVL-05, FVL-07, FVL-08 | 903c642 | docs/PROPERTY_TARGETS.md
569 | AI Document Processing | PARTIAL | REF-01.001, REF-01.012, REF-01.017 | 5bfa551 | docs/audits/POVU_590_FORMULAB_AUDIT.md

Left out by FormuLab:
- Retired or frozen FormuLab copies, now owned by ERP: 084, 088, 093, 140, 145.
- Rows where FormuLab only consumes ERP data: 002, 028, 030, 037, 050, 066, 067, 097-099, 103-105, 519.

Caveats:
- 054 and 557 have no model trained on the owner's measured data yet (0 laboratory trials).
- 063 SDS drafts need approval by a qualified human.

## PackLab (main 31f0c8de): 32 rows, all PARTIAL

Source: PackLab `docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv` (audit PR #69, merge 85158ae4).

The other rows: 546 not PackLab, 6 not started, 5 external, 1 out of scope.

002 | MDM | PARTIAL | PL-0507; PL-0508 | PR #78, PR #86 | core/src/packlab_core/erp_sync.py
028 | BOM Management | PARTIAL | PL-0509; PL-0484 | PR #81 | core/src/packlab_core/erp_contract.py
045 | Digital Twin | PARTIAL | PL-0332..PL-0346; PL-0508 | - | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
066 | PLM | PARTIAL | PL-0504; PL-0510 | PR #109 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
076 | Packaging Lifecycle Management | PARTIAL | PL-0332..0338, PL-0344, PL-0415..0417; PL-0504; PL-0510; PL-0514; PL-0410; PL-0419 | PR #109, PR #107 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
077 | 3D Packaging Scanner | PARTIAL | M03-M05; PL-0440; PL-0478; PL-0481; PL-0482; PL-0489; PL-0491 | - | coordination/sessions/M18-C001/CLAUDE_TEST_EVIDENCE_REAL_DEVICE_PACKSCAN_V01.md
078 | Photogrammetry Software | PARTIAL | M07-M08; PL-0386; PL-0437; PL-0481 | - | core/src/packlab_core/reconstruction_orchestrator.py
079 | Packaging CAD Integration | PARTIAL | PL-0289..0302; PL-0498; PL-0471 | PR #83, PR #92, PR #149 | docs/ecosystem/PL-0498_NIST_STEP_INTEROP.md
080 | Parametric Bottle Designer | PARTIAL | M11-M12; PL-0388; PL-0389; PL-0462; PL-0488; PL-0492 | - | core/src/packlab_core/revolved_design_model.py
081 | Packaging Measurement | PARTIAL | PL-0202..0219; PL-0068; PL-0220..0224; PL-0387; PL-0446; PL-0501 | - | docs/calibration/verification-records/2026-10-04-a4-owner-print-v01.md
082 | Label Design Studio | PARTIAL | PL-0310..0317; PL-0497; PL-0487; PL-0475; PL-0511 | PR #80 | core/src/packlab_core/sleeve_label.py
083 | Dieline Generator | PARTIAL | PL-0313, PL-0314, PL-0317; PL-0496; PL-0497 | PR #73, PR #80 | core/src/packlab_core/carton_case.py
085 | Pallet Pattern Optimizer | PARTIAL | PL-0513; PL-0496 | PR #91, PR #105 | core/src/packlab_core/load_plan.py
087 | Container Load Optimizer | PARTIAL | PL-0513 | PR #91 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
088 | Artwork Management | PARTIAL | PL-0315, PL-0316, PL-0336, PL-0416; PL-0512 | - | core/src/packlab_core/label_artwork.py
090 | Packaging Mockup Generator | PARTIAL | PL-0324..0331; PL-0475 | - | core/src/packlab_core/blender_render.py
093 | Packaging Material Database | PARTIAL | PL-0318..0323; PL-0499; PL-0508; PL-0410 | PR #77, PR #86 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
095 | Packaging Sustainability Analyzer | PARTIAL | PL-0322; PL-0500; PL-0522 | PR #77 | core/src/packlab_core/pack_sustainability.py
097 | Incoming Quality Control | PARTIAL | PL-0514; PL-0221 | PR #107 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
098 | In-process Quality Control | PARTIAL | PL-0514 | PR #107 | coordination/sessions/M21-C001/CLAUDE_PEER_REVIEW_PL0514_V02.md
204 | Vehicle Load Optimization | PARTIAL | PL-0513 | - | coordination/sessions/M21-C001/ERP_GATE_E2E_KEYCLOAK_V01.md
323 | Virtual Product Studio | PARTIAL | PL-0327..0329 | - | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
424 | Competitor Packaging Analysis | PARTIAL | PL-0494 | PR #79 | apps/windows-studio/src/packlab_studio/supplier_comparison.py
493 | Carbon Footprint Calculator | PARTIAL | PL-0500; PL-0510 | PR #81 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
497 | EPR Management | PARTIAL | PL-0500; PL-0510 | PR #77 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
531 | IAM | PARTIAL | PL-0506 | PR #94, PR #97, PR #102, PR #106 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
532 | SSO | PARTIAL | PL-0506 | - | coordination/sessions/M21-C001/ERP_GATE_E2E_KEYCLOAK_V01.md
533 | RBAC | PARTIAL | PL-0506; PL-0504 | PR #109 | server/src/packlab_server/oidc.py
541 | Backup Management | PARTIAL | PL-0345, PL-0418; PL-0516; PL-0412 | PR #108 | server/src/packlab_server/backup.py
542 | Disaster Recovery | PARTIAL | PL-0516 | - | docs/ecosystem/PL-0516_OPERATIONS.md
546 | Integration Platform | PARTIAL | PL-0505; PL-0507..PL-0510 | PR #96, PR #107 | docs/ecosystem/PL-0517_CAPABILITY_RECONCILIATION.csv
548 | Audit Logging | PARTIAL | PL-0338 | - | apps/windows-studio/src/packlab_studio/packaging_library_audit.py

## Status (open)
- Both specialist lists are in. The 590-row reconciliation is still to be done, and it closes only after the S04.T001 three-app gate.
- PackLab PL-0502..0510 are all open on PackLab's side.
- FormuLab's pin is 1.2.1 and PackLab's is 1.5.0. Both will re-pin to 1.6.0.
