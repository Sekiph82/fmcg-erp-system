# M52.S02.T047: persona matrix closure (independent review)

- **Reviewer:** independent reviewer agent (Opus), read-only. Nothing was run except a local read of the JSON artefacts.
- **Inputs, read after the closure rerun** (`11_persona_closure_rerun.log`, candidate `beced5a`, done 2026-11-28 22:25):
  - `personas/matrix.json` (22:25);
  - `personas/results/*.json`;
  - `gate/10_persona_summary.json` (22:26);
  - `personas/SOCIAL_ADS_MATRIX.md`;
  - `M48/PERSONA_INVENTORY.md`;
  - `personas/ROLE_INVENTORY.md`.
- **Method:** every applicable matrix cell (`personas.*.rows[].cells`, expect ≠ NOT_APPLICABLE) was joined to `results/*.json` by the key `<row id>|<viewport>.<locale>`.
- **Verdict: T047 FAIL.**

## 1. Inventory count vs covered count

| Item | Count |
|---|---|
| Personas in the matrix | 91 (42 staff `S.*` + 49 external `M52.S02.T045.P01–P49`) |
| Identities in `M48/PERSONA_INVENTORY.md` | 92 (42 + 50) |
| Screens | 384 |
| Matrix cells | 65,040 (564 NOT_APPLICABLE) |
| **Applicable cells** | **64,476** |
| Result cells | 61,896 (30 of them are keys no longer in the matrix, left over from the regeneration) |
| **Applicable cells with a result** | **61,866** |
| **Applicable cells with no result at all** | **2,610** |

Status of the applicable cells that have a result:

| Status | Cells |
|---|---|
| PASS | 55,299 |
| BLOCKED | 6,078 |
| ACTION_VISIBLE_ONLY | 473 |
| FAIL | 16 |

Against the inventory, PASS is **85.8 %** (55,299 / 64,476). The 89.4 % in GATE_REPORT used result cells as the denominator, so it overstates coverage.

The inventory has 92 identities and the matrix 91. The one missing identity is not reconciled anywhere; T045 needs a line that names it and says where it is covered or why it is excluded.

## 2. Unaccounted cells (must be zero; they are not)

These 2,610 applicable cells have no PASS, FAIL, BLOCKED or ACTION_VISIBLE_ONLY entry and no reason:

| Group | Cells | Detail |
|---|---|---|
| `global:notifications`, `global:global_search`, `global:change_password` | 354 each (1,062) | 59 personas × 6 cells. |
| P11 `sso_user` and P13 `mcp_client` | 534 each (1,068) | Only the special rows ran (`special:act:sso_login`, …). The 79 DENY routes and the global rows of each never ran. |
| Portal and supplier action rows | about 400 | `ext:portal:act:{create_ticket, change_password, sign_out, pay_mpesa, submit_claim, place_order, reorder}`, `ext:supplier:act:{sign_out, upload_document, acknowledge_po, propose_eta}`. |
| Other | about 80 | `nav:dashboard` (24), `page:/dashboard/marketing/ads/[id]` (18), `marketing/ecommerce/stores` (18), `shop-floor#terminal`, `crm#email-campaigns`, `crm#landing`, and `global:*` for a few personas. |

By expectation: ALLOW global 1,122; DENY denied 936; ALLOW action 498; ALLOW route 42; DENY action 12. The same shortfall appears in all six cell keys (435 each).

The 30 orphaned result keys need to be dropped or re-mapped. Examples: `S.brand_manager|nav:crm#email-campaigns::crm.edit_all`, `S.read_only_auditor|page:/dashboard/qms/calibration::quality.*`.

## 3. BLOCKED classes: exclusion or coverage gap?

| Count | Reason (driver text) | Verdict |
|---|---|---|
| 2,442 | no label or data-testid next to the guard | **Coverage gap.** This is a driver and markup limitation, not an API limit. Each guarded control needs a `data-testid`, or a by-hand walk with a click log, before it counts. MATRIX.md lists 25 guard sites; fix them. |
| 1,956 | no ALLOW run has shown this label yet | **Coverage gap.** DENY action rows prove nothing without an ALLOW sighting. The closure rerun did not resolve them (rerun TOTAL: 3,346 of 3,428 rerun cells came back BLOCKED). Fix the ALLOW detection, or assert DENY by testid. |
| 1,403 | label not found on the screen (behind a dialog or row selection, or data-dependent) | **Coverage gap.** These are ALLOW actions that were never exercised. They need seeded rows and a scripted open of the dialog or row. |
| 114 | needs seeded stop/trip data and a submit; walk by hand | **Coverage gap.** "By design never auto-submitted" is a driver policy. The rubric and T045 require these field/POD actions to be clicked. It is acceptable only with a by-hand click log and screenshots, and none exists. |
| 103 | locale word shared with other labels (sw "Futa", tr "Onayla", …) | **Acceptable as an interim,** because the EN cell decides. These used to be FAIL; the driver now turns them into BLOCKED. Matching by testid would close them. |
| 18 + 18 | impersonation target not found; no label for `act:pay_mpesa` | **Coverage gap** (driver and seed). |
| 24 | no synthetic token for `/d`, `/docs`, `/pay`, `/v/[token]` | **Coverage gap** (seed): these are public token flows the owner listed (signature, payment). |
| 12 | portal session needed; covered by the portal personas | **Acceptable exclusion,** provided the portal personas cover those same routes. Today that is unproven, because the portal action rows above are unaccounted. |

About 6,060 of the 6,078 BLOCKED cells are coverage gaps. Only about 115 are defensible exclusions. "Coverage limits of the automated driver, not failures" (GATE_REPORT §6) is true as a description, but these cells are not covered, and the rubric's "no evidence = FAIL" applies to them.

ACTION_VISIBLE_ONLY (473):
- 409 controls were clicked, but no dialog opened and nothing was submitted;
- 64 controls are destructive or external, so they were never clicked.

Neither group proves "action completes and the backend state changes" (`meta.cell_checklists.action`). They are visibility evidence only, not action acceptance.

## 4. Viewport, locale and device coverage

Per cell key (all results):

| Cell key | PASS | FAIL | BLOCKED | ACTION_VISIBLE_ONLY |
|---|---|---|---|---|
| desktop.en | 9,231 | 8 | 1,004 | 73 |
| desktop.sw | 9,194 | 0 | 1,043 | 79 |
| desktop.tr | 9,233 | 0 | 1,000 | 83 |
| mobile.en | 9,231 | 8 | 1,004 | 73 |
| mobile.sw | 9,195 | 0 | 1,039 | 82 |
| mobile.tr | 9,233 | 0 | 1,000 | 83 |

- **Viewports.** Desktop is ≥1280 px. Mobile is **375×812**. The rubric asks for 390 px for LM-2; G-U1 says "phone", so 375 is acceptable there but not for LM-2.
- **Physical devices.** None were tested. These are viewport emulations, so no physical-device or PWA-install acceptance may be claimed (T047 text).
- **Locales.** The button sweep runs on ALLOW rows in **EN only**. SW and TR cells prove route render, denial and labels, not actions.
- **Social/ads/audience matrix.** It ran in en and tr only, with **no sw**: 1,868 PASS and 4 BLOCKED (TikTok insights) out of 1,872.
- **Public flows.** 60/60 PASS in 3 locales on both viewports (GATE_REPORT §6).

## 5. Screenshot and click evidence

- 23,945 result cells reference a screenshot, and **all 23,945 files exist on disk** (`personas/results/shots/`, not in git). 23,929 of them are PASS cells.
- 8,489 PASS cells carry a click-sweep log (`sweep.clicked[]`).
- 768 PASS cells have `ms = 0` and no screenshot (`global:login` and similar). Their evidence is the login itself.
- About 31,000 PASS cells have neither a screenshot nor a sweep.
- **The evidence is weaker than PASS implies.** The driver records only 401/403/≥500 responses on `/api/v1` URLs (`frontend/e2e/persona-matrix.mjs:147`). Before `695d8e2`, the BOM, planning, logs and chemical-treatment clients called paths without `/api/v1`, so every one of their requests returned 404. Even so, the matrix shows 990 planning PASS cells, 120 logs PASS cells and 720 `nav:bom` PASS cells. A PASS cell therefore does not prove "no failed XHR". The driver must record every non-2xx response and console errors, and those screens must be rerun.

## 6. Are the remaining FAILs correctly classified?

**Current FAILs (16):** all 16 are `page:/dashboard/bom/[id]` in EN, desktop and mobile, for admin, ceo, coo, factory_manager, owner, production_manager, quality_manager and read_only_auditor. The text is "BOM not found."
- GATE_REPORT §6 classed these as a seed-placement issue ("the app's isolation is correct"). **That was a misclassification.** Commit `695d8e2` shows the actual cause: `frontend/src/lib/bom.ts` (and `planning.ts`, `logs.ts`, `chemicalTreatment.ts`) called paths without `/api/v1`, so every request returned 404. This is an **app defect**.
- It is fixed in code after the rerun candidate (`beced5a`), but **not re-verified**. These cells must be rerun on the new SHA. The planning, logs and chemical-treatment screens must be re-verified too, because their PASS cells were false.

**FAILs from the previous summary (69), as handled by the closure rerun:**

| Previous FAIL | Count | Now | Assessment |
|---|---|---|---|
| sw "Futa" | 32 | BLOCKED by the shared-word rule | The classification as a driver false positive is plausible: the same rows PASS in EN and TR. |
| Stale "route rendered for DENY" / "empty main region" (P16, P17 and staff) | ~14 | Now PASS or BLOCKED | P16 528 PASS / 6 BLOCKED. |
| `digital_marketing_manager` CRM campaigns 403 | 3 | The `nav:crm` rows are 306 PASS / 12 BLOCKED | The cells that would prove the tab is hidden are among the BLOCKED. Accepted only once those 12 are resolved. |
| `trade-spend/%5Bid%5D` network error (called a "real minor defect, open") | 2 | `S.owner page:/dashboard/marketing/trade-spend/[id]` PASS in 6 locales | Treat it as resolved only after the no-404 driver fix in §5, because the old driver would also miss a 404. |

## 7. Other closure requirements (T047 text)

- **"All selected M43–M52 workflows accessible only to relevant roles, no generic owner-only check."** Partly met. `matrix.json` has `features_reachable_by_at_most_one_role` and `features_unmapped`, but this review found no evidence that those lists were resolved. List them as empty, or justify each entry.
- **Personas with zero FAIL:** 83 of 91. The 8 others are the BOM rows above.
- **T045:** P16 and P17 now have no FAIL. They are still [v] because of the unaccounted rows (P17 24, P08/P09 30 each, P18–P28 42 each).

## 8. Verdict and remaining actions

**M52.S02.T047: FAIL.** Unaccounted cells are 2,610, not zero; about 6,060 BLOCKED cells are real coverage gaps; 16 FAILs remain and were misclassified.

Remaining actions, each testable:
1. **Run the 2,610 unaccounted cells** until the join shows 0 applicable cells without a result:
   - `global:{notifications, global_search, change_password}` for 59 personas;
   - P11 and P13 full DENY sets;
   - portal and supplier act rows.
2. **Drop or re-map the 30 orphaned result keys.** The summary must then equal the matrix applicable count (64,476).
3. **Make the driver fail on any non-2xx XHR** (including 404 and non-`/api/v1` paths) **and on console errors**, unless the row whitelists an intended 4xx. Rerun at least BOM, planning, logs, chemical-treatment and trade-spend on the post-`695d8e2` SHA.
4. **Add `data-testid` to the 25 unlabelled guard sites.** Assert DENY by testid so that the 2,442 no-label and 1,956 no-sighting cells become PASS or FAIL.
5. **Seed the data needed for the 1,403 label-not-found ALLOW actions,** script the dialog or row opening, and give each action a backend-state assertion.
6. **Cover the 114 field and POD submit cells, plus `/d`, `/docs`, `/pay`, `/v/[token]`,** either with seeded tokens and scripted submits or with a by-hand click log and screenshots per cell.
7. **Run the action sweep in SW and TR** (not EN only), and rerun the social/ads/audience matrix in sw.
8. **Reconcile the 92 inventory identities with the 91 matrix personas,** and resolve `features_reachable_by_at_most_one_role` and `features_unmapped`.
9. **Record the device limitation:** 375 px emulation only; LM-2 needs a 390 px run, and no physical device was used.
10. **Freeze one SHA, rerun, and have this closure re-reviewed.**
