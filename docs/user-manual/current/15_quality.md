# 15. Quality

## Purpose
Inspect incoming, in-process and finished goods; hold, quarantine and release lots; manage deviations, corrective actions (CAPA), HACCP/CCPs, calibration, AQL plans, certificates of analysis, allergens, regulatory certificates, training and ESG. Example: a POVU 2-for-1 dish soap lot (SKU M52-DS-750) inspected before release.

## Who can use it
Module rights `quality.*` and `qms.*` (both belong to the quality group); read = any right in the group, change = a right other than view/export.
- Inspection decision (Accept / Reject / Conditional / Rework) and Release Quarantine need `quality.approve` (or `quality.approve_all`, or approve in the record's scope). Otherwise: "You can view this quality record but cannot modify it in this scope."
- Recording results and creating inspections: `quality.create` / `quality.edit` (or `_all`).
- Lot hold / release, gate waivers, deviations, CAPA, HACCP: the QMS routes check `quality.view/create/edit/approve` (or `_all`).
- Allergen: quality group plus `production`, `recipe`, `bom` or `npd`. Regulatory certificates: quality group. Training: HR group (`hr`), not quality. ESG: `esg.*`.
- Segregation of duties: whoever inspected or decided any inspection of a lot cannot release that lot. Refusal: "You cannot release a lot you inspected or decided yourself." (HTTP 409.)

## Screens (Dashboard prefix)
- Quality `/quality`: tabs Inspections, Parameters, Reports, Certificates, Consumer Complaints, Allergen, Brand Assets, Quality Gates, QA Governance. Inspection detail `/quality/[id]`.
- QMS `/qms`: dashboard (pass rate 7d, failed today, quarantined, open deviations and corrective actions, CCP violations, calibration) with sub-pages for QC Templates, Inspections, HACCP and CCP, Deviations, Corrective Actions, Lot Quality and Release (`/qms/quarantine`), Calibration, AQL, COA, Audit Checklists, Supplier Safety, Allergen, AI Quality Agents, Reports.
- Allergen `/allergen` (allergens, material and product profiles, nutrition, rollup, cleaning, label readiness, change logs, reports).
- Compliance `/compliance` (hub linking GS1 and labels, barcodes and Regulatory Certs); Training `/training` (programs, sessions, assignments, certifications, skill matrix, feedback); ESG `/esg` (activities, carbon, factors, targets, intelligence, reports).

## Main tasks
**Inspect a lot.** Quality, then Inspections, then New Inspection (QC Type: Incoming, In-Process, Finished Goods; also Retest). Incoming inspections can also be created from a GRN and in-process or finished-goods ones from a production order. Finished-goods QC requires a completed production order and a traceable finished-goods lot; an in-process inspection requires the order to have started. Enter a result for every template parameter; measurements must use the template's test method, a current calibrated instrument and a qualified tester.

**Decide.** Open the inspection, Record QC Decision: Accept (release for use), Conditional Release (use with caution), Reject (non-conforming), Rework Required.
- Accept is refused while any parameter has no result or any result failed ("Inspection cannot be accepted ...").
- Conditional release applies only to an identified lot and needs an approved, unexpired concession for a deviation.
- Reject or the quarantine option places the lot's stock on hold. Release Quarantine is only allowed on an accepted, passed inspection ("No quarantine to release on this inspection").

**Hold and release a lot (QMS).** Lot Quality and Release shows the lot's release status. Hold (optionally quarantine with a location) or Release. Finished-goods release is evaluated against mandatory quality gates; a gate failure can be waived only through a gate waiver that is decided (approved/rejected) and can be revoked.

**Deviation and CAPA.** Raise a deviation (OPEN, UNDER_REVIEW, RESOLVED, CLOSED), create a corrective action from it (OPEN, IN_PROGRESS, COMPLETED, VERIFIED, OVERDUE), complete its steps, then Verify. Consumer complaints and recalls can create a CAPA link (`/complaints/{id}/capa`, `/recalls/{id}/capa`; API). Recall handling itself is in Traceability (guide 14).

**HACCP.** Define hazards and CCPs, record monitoring readings; out-of-limit readings appear as CCP violations on the dashboard and in reports.

**Other.** Calibration register and schedule; AQL plans; COA create and issue; audit checklists; retain samples, specifications and QC plans, test methods, SPC charts, quality costs, change requests and concessions (quality enterprise features, mainly API-backed with limited screens).

## Statuses
- Inspection: PENDING, IN_PROGRESS, PASSED, FAILED, CONDITIONAL_RELEASE, CANCELLED. Decision: ACCEPT, REJECT, CONDITIONAL_RELEASE, REWORK.
- Lot release status: UNRELEASED, QUARANTINED, ON_HOLD, RELEASED, REJECTED, REWORK, SCRAPPED. A held or quarantined lot is marked not FEFO-eligible and not shipment-eligible.

## Rules that refuse actions
- Self-release (above). Inspection status changes outside the allowed list: "Inspection is X; allowed: [...]".
- Duplicate active finished-goods inspection for the same lot and template: 409.
- In shop-floor dispensing and scan-consume, a lot in QUARANTINE (and any lot not RELEASED as a prepared lot) is refused. Picking and putaway skip blocked stock. A generic Issue Stock form check against quarantine status was not verified in code.

## Simulator vs live
- Working in the app: inspections, decisions, release, QMS, HACCP, CAPA, allergen, training and ESG records, COA documents, certificates tracking.
- Uploaded documents are scanned by ClamAV when `DOCUMENT_CLAMAV_HOST` is set; with no scanner configured the file stays NOT_SCANNED (quarantined) and an infected file is rejected.
- Calibration, CCP readings and measurements are entered by people; automatic capture from lab instruments or sensors is only possible through the generic IoT ingest (guide 13); there is no LIMS or instrument driver.
- ESG emission factors and training content are data you maintain; no external sustainability registry is called.
