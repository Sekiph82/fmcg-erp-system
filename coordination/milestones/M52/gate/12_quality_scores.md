# M52.S01.T014: independent quality scores (rubric M48/QUALITY_RUBRIC.md)

- **Reviewer:** independent reviewer agent (Opus), read-only. I ran no servers, browsers, DB tests or docker, and changed no app code.
- **Code inspected:** main at `695d8e2`.
- **Gate evidence:**
  - backend `013f9d7`;
  - persona closure rerun on `beced5a`, finished 2026-11-28 22:25;
  - `10_persona_summary.json` re-read after that rerun.
- **Method:** each criterion was checked against artefacts in `coordination/milestones/M48..M52/` and against code and tests at file:line. Three read-only sub-checks covered categories 1–3/7–9, 10–16 and 17–20; I spot-checked their key claims myself:
  - Flutterwave is absent;
  - SHIF is computed through `_calc_nhif`;
  - quality release has no segregation check;
  - the AI SDK clients have no `base_url`.
- **Verdict: T014 FAIL.** All 20 categories are below threshold, and hard gates 1, 2, 5 and 6 do not hold.

## 0. How the formula was applied

- **Formula:** §3 exactly. r = 1 for PASS and 0 for FAIL. A dimension with no eligible criteria is dropped. Scores are rounded down to one decimal.
- **PARTIAL:** not used. No criterion in §4 defines what partial means. A multi-part criterion with one part missing is FAIL, and the missing part is named.
- **Inventory actions:** the rubric does not enumerate them. I took each category's specific **W** criteria as its inventory actions (n actions).
  - G-W1, G-U1 and G-E1 are scored per action.
  - The other generic criteria are counted once per action, which gives n identical entries.
- **G-W1 / G-U1 (click evidence):** these need an action completed in the real UI. The evidence accepted is the M48–M51 `05_browser_walkthrough.md` steps and the `SOCIAL_ADS_MATRIX` cells (desktop and mobile).
  - The M52 persona driver does **not** complete actions. Nothing is submitted, and `ACTION_VISIBLE_ONLY` means "nothing submitted". It is not G-W1 evidence.
  - Its route PASS cells do not prove "no failed XHR" either: `frontend/e2e/persona-matrix.mjs:147` records only 401/403/≥500 responses on `/api/v1` paths. Proof: before `695d8e2`, every request from the BOM, planning, logs and chemical-treatment clients went to a path without `/api/v1` and returned 404. The matrix still holds 990 planning PASS cells, 120 logs PASS cells and 720 `nav:bom` PASS cells.
  - The phone viewport is 375 px. I accepted that for G-U1; LM-2 asks for 390 px.
- **G-U2 is FAIL everywhere:**
  - `M52/I18N_REVIEW_NOTE.md` says "dynamic backend text, exports and PDFs" are not localized. Backend refusals are English f-strings, for example `audience_sync_service.py:152`. That meets the rubric's FAIL condition "error text is untranslated".
  - `SOCIAL_ADS_MATRIX` ran in en and tr only, with no sw.
- **G-U3 is FAIL everywhere:** no axe run and no contrast measurement exists. TASKS M52.S01.T008 says `a11y.spec.ts` "is structural, since axe is not installed", and no a11y result file exists in M52.
- **G-E2 is FAIL wherever no current user guide exists.**
  - The user manuals date from 2026-06-05 (CRM, finance, marketing), 2026-10-29 (supply chain) and 2026-11-20 (manufacturing).
  - `docs/CRM_GUIDE.md` dates from 2026-11-21 and still calls Gmail/Graph sync "a live gate".
  - `docs/CONNECTORS.md` is a developer index.
  - Only categories 19 and 20 have current docs: `I18N_REVIEW_NOTE`, `MULTI_COMPANY`, `DISASTER_RECOVERY`, `DEPENDENCIES_SBOM` and `PERFORMANCE_BUDGETS`, all from 2026-11-27.
- **N/A:** used only where a generic criterion has no object in the category, for example G-C3 when nothing is calculated, or G-R2 when no provider or dependency is involved. No API operation was declared N/A, because none met the three-part rule in §3.

**Recompute:** with the per-criterion vectors below, the formula gives exactly the scores in the table. The script is in the reviewer scratchpad; the arithmetic is W·aW/eW + … over the present dimensions.

## 1. Scores

| # | Category | W | U | C | R | E | Score | Threshold | Result |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Core CRM | 1/6 | 0/9 | 6/10 | 3/4 | 3/6 | **3.1** | 9.0 | FAIL |
| 2 | Sales / communication | 3/6 | 0/9 | 7/7 | 7/7 | 3/6 | **5.5** | 9.0 | FAIL |
| 3 | Sales automation | 1/6 | 0/9 | 7/10 | 3/4 | 3/6 | **3.3** | 9.0 | FAIL |
| 4 | Advertising | 5/8 | 2/12 | 14/14 | 8/10 | 3/9 | **5.9** | 9.5 | FAIL |
| 5 | Audience management | 6/6 | 3/9 | 11/11 | 7/7 | 3/7 | **8.0** | 9.5 | FAIL |
| 6 | Social automation | 4/6 | 2/9 | 11/11 | 7/8 | 3/7 | **6.4** | 9.5 | FAIL |
| 7 | Marketing / e-mail / analytics | 1/6 | 0/9 | 6/10 | 4/7 | 3/6 | **2.9** | 9.0 | FAIL |
| 8 | Service | 3/6 | 0/9 | 7/7 | 3/4 | 3/6 | **5.2** | 9.0 | FAIL |
| 9 | Data / integration | 3/8 | 0/12 | 12/13 | 9/9 | 4/8 | **4.8** | 9.0 | FAIL |
| 10 | AI | 3/6 | 0/9 | 7/8 | 3/7 | 3/6 | **4.6** | 9.0 | FAIL |
| 11 | CPQ / finance | 2/6 | 0/9 | 10/10 | 7/7 | 3/6 | **4.8** | 9.0 | FAIL |
| 12 | CMS / SEO / AEO | 2/4 | 0/6 | 5/5 | 2/5 | 2/4 | **4.9** | 9.0 | FAIL |
| 13 | Manufacturing / MES | 1/4 | 0/6 | 7/7 | 3/3 | 1/4 | **4.2** | 9.0 | FAIL |
| 14 | Stock / warehouse | 1/4 | 0/6 | 7/7 | 3/3 | 2/4 | **4.5** | 9.0 | FAIL |
| 15 | Quality | 1/2 | 0/3 | 2/3 | 1/2 | 1/2 | **4.3** | 9.0 | FAIL |
| 16 | Procurement | 1/2 | 0/3 | 4/4 | 2/2 | 1/2 | **5.5** | 9.0 | FAIL |
| 17 | Logistics / field / distribution | 2/4 | 0/6 | 4/5 | 4/5 | 2/4 | **4.9** | 9.0 | FAIL |
| 18 | HR / payroll | 1/4 | 0/6 | 5/7 | 2/2 | 2/4 | **3.9** | 9.0 | FAIL |
| 19 | Localization / mobile | 0/4 | 0/7 | 5/5 | — | 4/4 | **3.3** | 9.0 | FAIL |
| 20 | Security / reliability / performance | 2/2 | 2/3 | 3/4 | 2/4 | 2/3 | **8.0** | 9.0 | FAIL |

**Sensitivity check (not a score).** I recomputed with every click, accessibility and locale criterion set to PASS (G-W1, G-U1–3, LM-2). Even then only Procurement (9.5) would reach its threshold; Audience would be 9.4 and every other category 6.9–8.9. The functional FAILs in §2 block every category on their own, not only the missing UI evidence.

## 2. Per-category criteria (evidence | result | what costs points)

Abbreviations: "DB" means the file is PASS in `02_db_tests_full_report.md`. "walk Mxx" means `Mxx/gate/05_browser_walkthrough.md`. "SAM" means `M52/personas/SOCIAL_ADS_MATRIX.md`.

These generic results are the same in every category unless the category says otherwise:
- G-U2 FAIL and G-U3 FAIL (see §0);
- G-C2 PASS (`01_migrations.txt`: 975 FORCE-RLS tables; `test_m52_s01_t017_tenancy_db` 45 passed on rerun);
- G-E2 FAIL (stale or missing user guide).

### 1 Core CRM (actions CRM-1..3)
| ID | Result | Evidence / gap |
|---|---|---|
| CRM-1 | PASS | `test_m47_s01_t002_integrated_flow.py:290-450` (lead→opportunity→won→customer). Stage history comes from the `models/crm.py:421` hook (`test_m36_s02_sales_intelligence_db.py:110`). |
| CRM-2 | FAIL | Custom objects are tested (`test_m45_s01_t015`). No test creates, edits or filters custom fields, and nothing asserts they appear in list views. |
| CRM-3 | FAIL | `test_m45_s01_t010_dedupe_merge.py:77-120` moves orders, tickets and associations. Activities and audit rows are never asserted after a merge. |
| CRM-4 | FAIL | `crm_pipeline.py:40-58` has only view_all / own_scope / own_region scopes. There is **no team scope**, and list, detail and export are not tested per scope. |
| CRM-5 | FAIL | There is no CRM bulk-edit endpoint. All-or-nothing merge under a partial failure is untested. |
| G-W1 ×3 | FAIL | No walkthrough step for any of the three actions. |
| G-U1 ×3 | FAIL | Persona route cells only; no action was clicked. |
| G-C1 | PASS | Persona DENY routes plus `test_m52_s01_t006_authz_db`. |
| G-C3 | FAIL | No reconciliation evidence for pipeline amounts or forecast values. |
| G-R1 | PASS | Concurrent merge, one wins (`t010:127-151`). |
| G-R2 | N/A | |
| G-E1 ×3 | PASS | The tests above. |

### 2 Sales / communication (actions COM-1..3)
| ID | Result | Evidence / gap |
|---|---|---|
| COM-1 | FAIL | Gmail and Graph run against the simulator (`test_m43_s01_t001_t002_oauth_mail_db`). **IMAP/SMTP is monkeypatched** (`test_m36_s01_t001_mailbox_db.py:40-87`) and never reaches a simulator. |
| COM-2 | PASS | `test_m36_s01_t005_meetings_db` (409 on double booking, ICS feed), calendar sync, booking and recurring meetings. walk M49 covers the London DST change. |
| COM-3 | PASS | `test_m36_s04_t002_telephony_db.py:69-157` (consent, retention, purge, click-to-call). |
| COM-4 | PASS | `voip.py:30`, `email_integration.py:75`. Note: the mailbox exception is superuser, not `view_all`. |
| COM-5 | PASS | `test_m49_s01_t002_calendar_webhooks.py:167-242`. |
| G-W1 | PASS for COM-2 (walk M49); FAIL for COM-1 and COM-3 | The shared mailbox and click-to-call were not clicked (walk M49:50). |
| G-U1 ×3 | FAIL | Desktop only; no phone action. |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | PASS | |
| G-R2 | PASS | Polling fallback (`t002:242`). |
| G-E1 | PASS | |

### 3 Sales automation (actions SA-1..3)
| ID | Result | Evidence / gap |
|---|---|---|
| SA-1 | FAIL | `test_m36_s01_t002_sequences_db.py:82-103` tests reply, unsubscribe and won. **Bounce is not tested** (3 of 4). |
| SA-2 | PASS | `test_m36_s03_t004_workflow_designer_db.py:60-165`. |
| SA-3 | FAIL | Round-robin, weighted and fixed are tested. "Unavailable owner skipped" has **no test** (`test_m43_s01_t014_routing_db`, 4 tests). |
| SA-4 | PASS | CHECK `ck_no_self_approval` (`alembic/.../20261125_0073...py:494`) and API refusal (`crm_routing_service.py:123`). |
| SA-5 | FAIL | SKIP LOCKED is in place (`crm_workflow_service.py:533`). **No crash/resume test** for CRM workflow runs. |
| G-W1 ×3 | FAIL | |
| G-U1 ×3 | FAIL | |
| G-C1 | PASS | |
| G-C3 | FAIL | Quotas and forecast are not reconciled by any test. |
| G-R1 | PASS | |
| G-E1 | PASS | |

### 4 Advertising, threshold 9.5 (actions AD-1..4; all criteria reviewed)
| ID | Result | Evidence / gap |
|---|---|---|
| AD-1 | PASS | SAM `create_paused_draft`: 4 providers × 4 cells, PASS. Builders in `ads_adapters.py:813+`. |
| AD-2 | PASS | SAM `edit_budget_new_version`, `pause`, `resume`, `reconcile`. Read-back of `effective_status` at `ads_adapters.py:850-856`. |
| AD-3 | **FAIL** | `ads_adapters.py:634-638` limits the build to one creative type per provider: Meta `link_data` link ad (`:829`), Google responsive search ad, LinkedIn an existing post URN, TikTok `SINGLE_VIDEO` (`:1074`). CAPABILITY_MATRIX marks these as API-supported but they are neither buildable nor shown disabled: Meta carousel and video (§153-162), Google RDA and Demand Gen carousel (§240-246), LinkedIn CAROUSEL and SINGLE_VIDEO (§318-325), TikTok CAROUSEL_ADS (§402). |
| AD-4 | PASS | `report()` for all 4 providers (`:132`, `:217`, `:278`, `:344`). `test_m49_s01_t006_ads_lifecycle.py:49` covers per-node reporting, parametrised by provider. |
| AD-5 | PASS | SAM `live_never_reached`, caps, approval by a second person. Fail-closed gate in `ads_service`. |
| AD-6 | PASS | Credentials stay in settings headers only. The ledger stores the request "without credentials" (`m48_ads.py:96`, `ads_adapters.py:Req.log`). Note: these are env secrets, not DB-encrypted rows. |
| AD-7 | **FAIL** | No provider review **rejection** path (DISAPPROVED / rejected) exists in the simulator (`provider_sim/ads_app.py:208` only models IN_PROCESS) or the service. There is no async ad-video upload: TikTok needs a pre-existing `video_id`. |
| AD-8 | **FAIL** | Backend back-off and `Retry-After` exist (`ads_adapters.py:68, 790`; `ads.py:45`). Nothing in `frontend/src/app/dashboard/marketing/ads/**` renders a retry time. |
| AD-9 | **FAIL** | Google partial-failure and LinkedIn version-header tests exist. **No Meta or TikTok review-rejection contract test.** |
| G-W1 | PASS for AD-1, AD-2; FAIL for AD-3, AD-4 | AD-3: formats missing. AD-4: no reporting cell in SAM or the walkthrough. |
| G-U1 | PASS for AD-1, AD-2 (SAM desktop and mobile); FAIL for AD-3, AD-4 | |
| G-C1 | PASS | SAM restricted DENY cells. |
| G-C3 | PASS | AD-4 reconciliation. |
| G-R1 | PASS | SAM `double_click`/`failure_injection_then_retry`, claim-first ledger. |
| G-R2 | PASS | SAM failure injection. |
| G-E1 | PASS for AD-1, AD-2, AD-4; FAIL for AD-3 | |

### 5 Audience management, threshold 9.5 (actions AU-1..3; all criteria reviewed)
| ID | Result | Evidence / gap |
|---|---|---|
| AU-1 | PASS | SAM `preview_members`, `suppression_count`. |
| AU-2 | PASS | `audience_sync_adapters.py:7-24`: Meta customaudiences, Google Data Manager `audienceMembers:ingest`, LinkedIn dmpSegments, TikTok file upload. SAM sync on 4 platforms. SHA-256 at `test_m49_s01_t011_audience_lifecycle.py:184`. |
| AU-3 | PASS | SAM `consent_withdrawal_removes_member`; `t011:185` (REMOVED). |
| AU-4 | PASS | SAM `no_raw_pii_in_provider_calls`; consent filter in `test_m44_s01_t010_audiences_db.py:69-74`. |
| AU-5 | PASS | `audience_sync_adapters.py:43-46`. TikTok is blocking at 1,000 (SAM `below_minimum_list_size_refused`); the other three show a warning. Note: the Google figure is marked UNVERIFIED. |
| AU-6 | PASS | SAM `poll_status`, `reconcile_after_failure`, `retry_after_failure`. |
| AU-7 | **FAIL** | No test compares hashes against **provider-documented example vectors**. `test_m44_s01_t010_audiences_db.py:26` only checks self-consistency. Phone normalisation also differs per provider (`"p"` E.164 vs `"pn"` digits, `adapters.py:117`) with no vector test. |
| G-W1 ×3 | PASS | SAM. |
| G-U1 ×3 | PASS | SAM desktop and mobile. |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-R2 | PASS | |
| G-E1 | PASS | |

### 6 Social automation, threshold 9.5 (actions SO-1..3; all criteria reviewed)
| ID | Result | Evidence / gap |
|---|---|---|
| SO-1 | PASS | SAM: 6 platforms, every Yes/Partial cell of the 7 rubric formats goes compose → approve → schedule → submit → poll_confirm. Note: LinkedIn **Document** and **Poll** are "Yes" in CAPABILITY_MATRIX §629-640 but are not built. That is outside the rubric's 7-format list, but it breaks the owner directive "all social formats permitted by public APIs" (see the HubSpot row for 16). |
| SO-2 | PASS | SAM `disabled_in_ui` rows quote the official reason. Exception: the LinkedIn Document row says "not requested for POVU", which is not an API limit. |
| SO-3 | **FAIL** | SAM TikTok `insights_refresh`: 4 cells BLOCKED. The CAPABILITY_MATRIX records no official source saying TikTok metrics are unavailable (it lists "TikTok comments/Display API" as UNVERIFIED), so the N/A rule is not met. |
| SO-4 | PASS | SAM `not_published_until_final_state`; `test_m48_s01_t005_social_publish_state`. |
| SO-5 | PASS | SAM `self_approval_refused`, restricted DENY. |
| SO-6 | **FAIL** | Quotas are read or enforced for Instagram (`social_flows.py:210-239`), Facebook Reels (`:165`) and YouTube (`:570`). No X or LinkedIn publish-quota handling was found, and TikTok relies on the owner guardrail. The criterion says "each provider". |
| SO-7 | PASS | `social_webhook_public.py:32,43`; TikTok webhook refuses stale and replayed deliveries. |
| SO-8 | **FAIL** | The per-provider state-machine tests do not cover delete or retry everywhere. Counts: `test_m49_s01_t008_linkedin` 0 delete; `test_m49_s01_t009_youtube_x_tiktok` 0 delete and 0 retry; `test_m49_s01_t007` 0 retry. |
| G-W1 / G-U1 | PASS for SO-1, SO-2; FAIL for SO-3 | |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-R2 | PASS | |
| G-E1 | PASS | |

### 7 Marketing / e-mail / analytics (actions MK-1..3)
| ID | Result | Evidence / gap |
|---|---|---|
| MK-1 | FAIL | Send, opens and bounce are tested separately. There is no chained send→open/click/bounce test and no assertion of the campaign metrics. The single-send UI was never clicked (walk M48:130). |
| MK-2 | FAIL | One-click POST and header are tested (`test_m36_outbound_consent_db.py:79-128`). "Honoured on every channel" (SMS, WhatsApp) is untested. |
| MK-3 | PASS | `test_m36_s05_t001_attribution_db.py:91-107`. |
| MK-4 | FAIL | Send-time re-check is tested only for unsubscribed. **Bounced and complained at send time are untested.** |
| MK-5 | PASS | `models/crm.py:526` unique `dedupe_key`. |
| G-W1 ×3 | FAIL | |
| G-U1 ×3 | FAIL | |
| G-C1 | FAIL | The CRM campaigns/segments 403 cells for `digital_marketing_manager` are recorded as "stale". The rerun left the 12 cells of that tab BLOCKED, so the UI/API match is still not proven. |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-R2 | FAIL | No evidence of a Mailpit/SMTP failure leading to a visible retry. |
| G-E1 | PASS | |

### 8 Service (actions SV-1..3)
| ID | Result | Evidence / gap |
|---|---|---|
| SV-1 | FAIL | SLA, breach and CSAT/CES on close are tested (`test_m45_s01_t019`). No test shows a portal reply **re-opening a resolved ticket**. NPS is not in the chain. |
| SV-2 | PASS | `test_m36_s04_t005_kb_db.py:60-91`. |
| SV-3 | PASS | `test_m36_s03_t005_live_chat_db`; walk M50:27-29. |
| SV-4 | PASS | `portal_self.py:544` `is_internal` filter; scan gate (`test_m36_s04_t004`); real ClamAV (`test_m38_clamav_scan_db`). |
| SV-5 | FAIL | No restart test, and "escalation fires once" is not asserted. |
| G-W1 | PASS for SV-3 (walk M50); FAIL for the others | |
| G-U1 ×3 | FAIL | |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | PASS | |
| G-R2 | N/A | |
| G-E1 | PASS | |

### 9 Data / integration (actions DI-1..4)
| ID | Result | Evidence / gap |
|---|---|---|
| DI-1 | FAIL | Submit, polling and MERGE are tested (`test_m48_s01_t007_snowflake`). **Partitioned results are never fetched**: the simulator returns `partitionInfo` (`provider_sim/warehouse_app.py:262`) and nothing reads it. |
| DI-2 | PASS | `test_m48_s01_t008_bigquery.py:82-128, 221-255`. |
| DI-3 | FAIL | No test of Parquet schema evolution. |
| DI-4 | PASS | `m51_gsc_service.py:49-50, 183-190` (startRow paging). Weak: the test pages over 48 rows, not past 25,000. |
| DI-5 | FAIL | Outbound webhook HMAC (`webhook_service.py:723-726`) is never asserted on a delivery. Delivery tests mock `_deliver_attempt`. |
| DI-6 | PASS | |
| G-W1 | PASS for DI-1 (walk M48:74-78); FAIL for the others | The BigQuery wizard was not clicked (walk M48:111). |
| G-U1 ×4 | FAIL | |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-R2 | PASS | |
| G-E1 | PASS | |

### 10 AI (actions AI-1, AI-2, AI-6)
| ID | Result | Evidence / gap |
|---|---|---|
| AI-1 | **FAIL** | The mock works (`ai_provider.py:339`). The Anthropic, OpenAI and Gemini adapters (`:96`, `:136`, `:176`) are SDK clients with no base_url, and **no LLM simulator exists** in `tests/provider_sim/`. |
| AI-2 | PASS | `test_m50_s01_t001_prospecting_agent.py:94-104`; `test_m48_s01_t006_brand_context.py:49`. |
| AI-3 | FAIL | `AI_SEND_CUSTOMER_NAMES_TO_LLM` and `AI_SEND_SUPPLIER_NAMES_TO_LLM` (`config.py:360-361`) are read by no code. |
| AI-4 | PASS | `ai_service.py:78-92`. |
| AI-5 | FAIL | `ai.py:571` turns any provider error into HTTP 500 "Chat failed", with no fallback notice. Retry exists only for agents, eval and AEO. |
| AI-6 | FAIL | OCR uses rapidocr (accepted as the documented substitute). **faster-whisper is not in `requirements.txt`**, and `test_m49_s01_t005_transcription.py:63` asserts NOT_AVAILABLE, so no local transcription ever ran on a fixture. |
| G-W1 | PASS for AI-1 (mock) and AI-2 (walk M50); FAIL for AI-6 | |
| G-U1 ×3 | FAIL | |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | PASS | `test_m50_s01_t008`. |
| G-R2 | FAIL | See AI-5. |
| G-E1 | PASS | |

### 11 CPQ / finance (actions FI-1..3)
| ID | Result | Evidence / gap |
|---|---|---|
| FI-1 | PASS | `test_m48_s01_t009_esign_providers` (DocuSign and Adobe, polling, webhooks); walk M48 covers Adobe. |
| FI-2 | **FAIL** | **No Flutterwave adapter or simulator exists** (no `flutterwave` anywhere in `backend/app`). **No M-Pesa refund or reversal.** Pesapal is complete (`test_m48_s01_t010_card_payments`). |
| FI-3 | FAIL | Order→invoice→receipt→GL is balanced (`test_m52_s01_t013`). The KES/USD separation is not tested in order-to-cash. |
| FI-4 | PASS | |
| FI-5 | PASS | |
| G-W1 | PASS for FI-1; FAIL for FI-2 (partial Pesapal walk only) and FI-3 | |
| G-U1 ×3 | FAIL | |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-R2 | PASS | |
| G-E1 | PASS | |

### 12 CMS / SEO / AEO (actions CMS-1, CMS-2)
| ID | Result | Evidence / gap |
|---|---|---|
| CMS-1 | PASS | `test_m46_s01_content_hub.py:119-269`. Canonical is in code only (`cms_public.py:104`). |
| CMS-2 | PASS | FAQPage JSON-LD; `test_m51_s01_t005_aeo`; `t003_gsc`. |
| CMS-3 | PASS | `cms_public.py:97`; `content_hub.py:142, 417`. |
| CMS-4 | **FAIL** | `/cms/media` (`cms.py:814-835`) checks size and magic bytes but **does not malware-scan**. The members-media UI uploads through it. |
| G-W1 ×2 | FAIL | |
| G-U1 ×2 | FAIL | |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | FAIL | No evidence. |
| G-R2 | PASS | GSC NOT_CONFIGURED reason shown (walk M51:17). |
| G-E1 | PASS | |

### 13 Manufacturing / MES (actions MF-1, MF-2)
| ID | Result | Evidence / gap |
|---|---|---|
| MF-1 | PASS | `test_m37_s04_barcode_material_flow_db:85` and `test_m52_s01_t013` (covered across tests). |
| MF-2 | **FAIL** | `procurement_suggestion_service.convert_group_to_pr` (`:615`) has **no test**. There is no tested MRP-shortfall→PR/PO path. |
| MF-3 | PASS | |
| MF-4 | PASS | |
| G-W1 ×2 | FAIL | The scan flow was not clicked (walk M48). |
| G-U1 ×2 | FAIL | Also the `/bom/[id]` defect, fixed in `695d8e2` but not re-verified. |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-E1 | PASS for MF-1; FAIL for MF-2 | |
| G-E2 | FAIL | The manual (2026-11-20) was not verified against the code. |

### 14 Stock / warehouse (actions WH-1, WH-2)
| ID | Result | Evidence / gap |
|---|---|---|
| WH-1 | **FAIL** | Outbound pick tasks are created with `fefo_enforced=False` and take the bin with the most stock (`sales_service.py:542-565`). **The scanned pick is not FEFO.** |
| WH-2 | PASS | |
| WH-3 | PASS | `test_m25_s03_t001_inventory_valuation`. |
| WH-4 | PASS | Row lock in code (`wms.py:1281, 1336`) and over-pick 422. |
| G-W1 ×2 | FAIL | |
| G-U1 ×2 | FAIL | |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-E1 | PASS | |

### 15 Quality (action QA-1)
| ID | Result | Evidence / gap |
|---|---|---|
| QA-1 | PASS | |
| QA-2 | **FAIL** | Release checks only the `quality.release` scope (`quality.py:78-83`, `quality_service.py:244-285`). There is **no inspector ≠ releaser check**, so a self-release is not refused. |
| QA-3 | PASS | |
| G-W1 | FAIL | |
| G-U1 | FAIL | |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | FAIL | No evidence. |
| G-E1 | PASS | |

### 16 Procurement (action PR-1)
| ID | Result | Evidence / gap |
|---|---|---|
| PR-1 | PASS | Covered across tests. |
| PR-2 | PASS | `test_m38_s05_supplier_portal_db:117-153`; `test_m38_clamav_scan_db`. |
| PR-3 | PASS | `models/supplier_portal.py:220` unique constraint. No replay test. |
| G-W1 | FAIL | |
| G-U1 | FAIL | |
| G-C1 | PASS | |
| G-C3 | PASS | |
| G-R1 | PASS | |
| G-E1 | PASS | |

### 17 Logistics / field / distribution (actions LG-1, LG-2)
| ID | Result | Evidence / gap |
|---|---|---|
| LG-1 | PASS | `field_app.py:624-664`; `test_m38_s02_field_app_db`; `test_m48_s01_t024`. |
| LG-2 | PASS | `portal_self.py:357`; `test_m38_s01_distributor_portal_db`; `test_m52_s01_t016_mpesa_so_db`. |
| LG-3 | FAIL | `collections.py:154` refuses self-confirmation, but no test covers a collector who holds `finance.approve` trying to confirm their own collection. |
| LG-4 | FAIL | Same stop delivered twice → duplicate/409 (PASS part). The offline outbox is keyed **per van** (`frontend/src/lib/van_sales.ts:71`), not per user. |
| G-W1 ×2 | FAIL | |
| G-U1 ×2 | FAIL | 114 BLOCKED "needs seeded stop/trip data and a submit". |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | PASS | |
| G-R2 | PASS | |
| G-E1 | PASS | |

### 18 HR / payroll (actions HR-1, HR-2)
| ID | Result | Evidence / gap |
|---|---|---|
| HR-1 | **FAIL** | **SHIF is not computed.** The deduction uses `_calc_nhif` with NHIF tiers and a fallback of 1700 (`payroll_ke_service.py:200, 270`). **NSSF is a flat 6% capped at 4,320** (`:78, :247`), with no Feb-2025 Tier I/II split. This is a confirmed correctness defect. |
| HR-2 | PASS | `ess_self.py:253-265`; `test_m38_s04_ess_self_db`. |
| HR-3 | PASS | |
| G-W1 ×2 | FAIL | |
| G-U1 ×2 | FAIL | |
| G-C1 | PASS | |
| G-C3 | FAIL | Statutory amounts are wrong (HR-1). |
| G-R1 | PASS | GL posted once (`test_m39_payroll_gl_db`). |
| G-E1 | PASS | |

### 19 Localization / mobile (actions LM-1, LM-3)
| ID | Result | Evidence / gap |
|---|---|---|
| LM-1 | **FAIL** | The frontend catalogue has 0 missing keys (`03_frontend.txt`). **Backend system text is not localized** (`I18N_REVIEW_NOTE.md`). Note: `03_frontend.txt` was produced on `23f8c00`, not the final candidate. |
| LM-2 | **FAIL** | No 390 px run; the persona phone viewport is 375. No horizontal-scroll or off-screen check exists in the driver. 16 px inputs are set at `globals.css:244`. |
| LM-3 | FAIL | Manifest, push and BarcodeDetector/zxing iOS fallback exist in code. There is no install flow (`beforeinstallprompt` is absent) and no click evidence of install, push receipt or camera use. |
| LM-4 | PASS | `frontend/public/sw.js:20-32`. |
| G-W1 ×2 | FAIL | |
| G-U1 ×2 | FAIL | |
| G-C1 | PASS | |
| G-C3 | N/A | |
| R | N/A | No R criterion applies. |
| G-E1 | PASS | |
| G-E2 | PASS | |

### 20 Security / reliability / performance (action SE-1)
| ID | Result | Evidence / gap |
|---|---|---|
| SE-1 | PASS | `test_m50_s01_t010_saml`, `test_m45_s01_t016_sso`; the persona real 2FA login; SAML public flow. |
| SE-2 | FAIL | `authz_review.md:24` (no unauthenticated non-public routes) is the PASS part. No evidence that all 137 public routes are rate-limited, and the Redis case of `test_m52_s01_t002_rate_limit` skips without `M52_REDIS_URL`; the gate log gives no per-file proof that it ran. |
| SE-3 | PASS | |
| SE-4 | FAIL | Empty→head works and the backup/restore drill passed (`dr/drill_result.json`, 0 failed). The populated downgrade stops at 0087 and never returns to the **previous head 0081**, and the log label reads "0087 -> 0087". |
| SE-5 | **FAIL** | `perf/RESULTS.md` §4: p95 budgets are NOT met at 25 users (1.1–1.4 s vs 0.5–0.8 s; dashboard 2.8–3.3 s vs 1.5 s), and the stress error budget is exceeded. |
| SE-6 | **FAIL** | npm audit shows 0 vulnerabilities. `sbom/osv-python-resolved.json` lists **graphql-core 3.2.6 with 2 HIGH advisories**. The pin was raised to 3.2.12 but no rescan artefact exists, and pip-audit never finished (`DEPENDENCIES_SBOM.md:16`). |
| G-W1 | PASS | |
| G-U1 | PASS | |
| G-U2 | PASS | Login and 2FA screens are localized. |
| G-U3 | FAIL | |
| G-C1 | PASS | |
| G-C3 | N/A | |
| G-R1 | PASS | |
| G-R2 | PASS | `docs/ERRORS_AND_RETRY.md` (dead letter). |
| G-E1 | PASS | |
| G-E2 | PASS | |

## 3. Hard gates (§5)

| # | Gate | State |
|---|---|---|
| 1 | All 60 recommendations and the selected originals accepted | **FAIL.** T014 and T047 are open, and 7 selected rows are red (§4). |
| 2 | No known confirmed defect | **FAIL.** Confirmed: HR-1 SHIF/NSSF calculation; QA-2 self-release; WH-1 pick not FEFO; CMS-4 unscanned media; AI-5 500 with no fallback; AD-3 missing API-supported creative formats; graphql-core HIGH not rescanned. The `/bom/[id]` defect is fixed in `695d8e2` but not re-verified. |
| 3 | No mandatory test failure, no unexplained skip | Combined 279/279 DB and no-DB 0 failed after rerun: holds. Open point: the Redis rate-limit skip needs a recorded reason in the gate log. |
| 4 | No unauthorised action | Holds (simulators only). |
| 5 | Exhaustive persona matrix passed | **FAIL.** See `13_matrix_closure.md`: 2,610 applicable cells have no result, 16 FAIL, 6,078 BLOCKED. |
| 6 | Reviewer sign-off on the exact candidate SHA | **FAIL.** Backend evidence is from `013f9d7`, personas from `beced5a`, code at `695d8e2`. There is no single frozen candidate. |

## 4. HubSpot comparison: owner-selected original rows (23)

Definitions (TASKS.md:3109): green means functional and locally accepted to the supported scope; blue means a native FMCG advantage with evidence; anything else blocks. Real-account items and APIs that do not exist are activation-only and are not counted against a row.

| Row | Mapping | Status | Justification |
|---|---|---|---|
| 03 | M49.T001 recurring meetings | green | COM-2 tests; walk M49 DST step. |
| 04 | M49.T002 calendar webhooks | green | COM-5 (`test_m49_s01_t002`). |
| 08 | M49.T004 VoIP / contact center | green | COM-3; walk M49 contact center panel. Live Twilio is activation-only. |
| 09 | M49.T005 transcription | **red** | faster-whisper is not installed (`requirements.txt`) and the local engine is NOT_AVAILABLE (`test_m49_s01_t005:63`). The owner directive puts media/transcription library installation in software scope. |
| 12 | M48.T001 + M49.T006 Meta Ads | **red** | Lifecycle is green (SAM). AD-3: only a single-image link ad; the API-supported carousel and video are absent. AD-7/AD-9: no review-rejection path. |
| 13 | M48.T002 Google Ads | **red** | Responsive search ads only; RDA and Demand Gen are absent (AD-3). |
| 14 | M48.T003 LinkedIn Ads | **red** | Only a creative from an existing post URN; CAROUSEL and SINGLE_VIDEO are absent (AD-3). |
| 15 | M48.T004 TikTok Ads | **red** | SINGLE_VIDEO with a pre-uploaded video_id only; no CAROUSEL_ADS, no async video upload, no rejection path (AD-3/AD-7). |
| 16 | M48.T005 + M49.T007–009 social publishing | **red** | The rubric formats PASS (SAM). Not met: LinkedIn Document and Poll are API-supported but not built (the owner directive requires all public-API formats); TikTok metrics are BLOCKED; there is no X/LinkedIn quota (SO-6); delete and retry state-machine tests are missing (SO-8). |
| 18 | M49.T010 listening and moderation | green | SAM `moderate_*` rows; disabled cells carry reasons. TikTok comment API is UNVERIFIED in the matrix; confirm the source. |
| 20 | M49.T011 audience sync | green | AU-1..AU-6 PASS. Fix AU-7 (vectors) before the 9.5 gate. |
| 22 | M48.T006 + M50.T001–002 prospecting | **red** | AI-2 PASS. AI-1: the real LLM adapter path has never run against a simulator, and AI-3 config flags are dead. |
| 23 | M50.T002 research adapters | green | Brave Search simulator (`prospecting_m50_app.py`); keys are activation-only. |
| 24 | M50.T003 enrichment | green | PDL simulator; licence and key are activation-only. |
| 28 | M50.T005–006 RAG service agent + QA | **red** | Grounding and refusal PASS (walk M50). The LLM path (AI-1) is unexercised, and AI-5 has no fallback notice. |
| 32 | M50.T009 no-code data sync | green | M50 tests; walk M50. |
| 33 | M50.T011 Gmail/Outlook add-ins | green | M50 review ACCEPT; N3 is a documented limit. |
| 35 | M48.T009–010 + M52.T013 e-sign / cards / CPQ | **red** | FI-2: **no Flutterwave**, no M-Pesa refund. FI-3: KES/USD not tested. |
| 36 | M51.T001–002 CMS editor and themes | green | M51 tests and walk. CMS-4 media scan is a category gap, not this row. |
| 37 | M51.T003–004 GSC + SEO crawler | green | `t003_gsc` and crawler tests. Live GSC is activation-only. |
| 38 | M51.T006–007 AI image / media / TTS | green | Image simulator; ffmpeg and espeak-ng present in the image (`05_docker_image.txt`). |
| 39 | M51.T009 visitor e-mail verification | green | Public flow PASS (60/60). |
| 40 | M51.T005 / T008 AEO + full localization | **red** | Backend system text is not localized (LM-1). AEO has no LLM simulator path (AI-1). |

Totals: **14 green, 0 blue, 9 red.** No row is marked blue: the FMCG-specific advantages are real but are not part of these 23 rows.

## 5. Categories below threshold

All 20:
- 9.0 threshold: 1 (3.1), 2 (5.5), 3 (3.3), 7 (2.9), 8 (5.2), 9 (4.8), 10 (4.6), 11 (4.8), 12 (4.9), 13 (4.2), 14 (4.5), 15 (4.3), 16 (5.5), 17 (4.9), 18 (3.9), 19 (3.3), 20 (8.0);
- 9.5 threshold: 4 (5.9), 5 (8.0), 6 (6.4).

## 6. Remediation to reach thresholds

Each item is concrete and testable. They are listed in the order that unblocks the most.

**R-A. Cross-cutting UI evidence: G-W1, G-U1, G-U2, G-U3, LM-2.**
1. Add an action-completion mode to `frontend/e2e/persona-matrix.mjs`. For each W action in every category, a scripted UI flow submits on the synthetic DB and asserts the backend row. Store a click log, before/after screenshots and the XHR list, at 1440 and 390 px.
   - Pass: one PASS cell per action × {desktop, phone} in a new `M52/gate/actions/` result set.
2. Make the driver record **every** non-2xx XHR (any origin path, including 404/400 and calls outside `/api/v1`) and every console error as FAIL unless the row whitelists an intended 4xx. Then re-run.
   - Pass: the BOM, planning, logs and chemical-treatment cells re-verified after `695d8e2`.
3. Install `@axe-core/playwright`. Run axe and a contrast check on the primary controls of every W action screen.
   - Pass: a 0-serious/critical violations report saved under `M52/gate/a11y/`.
4. Localize backend refusal and system text through `backend_messages.json` keys, so no English f-string reaches the UI.
   - Pass: an SW/TR UI test that triggers 10 representative 4xx refusals shows the localized text. `SOCIAL_ADS_MATRIX` rerun with sw.
5. Run the 390 px sweep over all dashboard pages: `scrollWidth <= innerWidth`, every button inside the viewport, computed input font-size ≥ 16 px.
   - Pass: 0 offending pages.
6. Write current user guides (`docs/user-manual/...`) for each category, matching M43–M52 behaviour.
   - Pass: the reviewer diffs the guides against the endpoints.

**R-B. Advertising (9.5).**
7. Build the API-supported creative formats, each with simulator request assertions:
   - Meta carousel (`child_attachments`) and video (`video_data`);
   - Google RDA and a Demand Gen carousel;
   - LinkedIn CAROUSEL and SINGLE_VIDEO;
   - TikTok CAROUSEL_ADS.

   Any format not built shows a disabled control with the official reason.
8. Add provider review states (Meta DISAPPROVED / WITH_ISSUES, TikTok rejected `secondary_status`) to `provider_sim/ads_app.py`. Poll them to a final state and show the reason in the UI.
   - Pass: contract tests for Meta and TikTok rejection (AD-7, AD-9).
9. Add TikTok/Meta async video upload with status polling (AD-7).
10. Show the `Retry-After` time in the ads UI on a 429 (AD-8).
    - Pass: SAM cell `rate_limit_retry_time_shown` on 4 providers × 4 cells.

**R-C. Audience (9.5).**
11. Write a hash test-vector file per provider, using each provider's documented normalisation examples for e-mail and phone (E.164 vs digits).
    - Pass: assertions in a new test (AU-7).

**R-D. Social (9.5).**
12. TikTok metrics: implement the documented video-metrics read for published posts, or record the official source and get reviewer sign-off for N/A. Then re-run the 4 BLOCKED cells (SO-3).
13. Enforce X and LinkedIn publish rate/quota limits, read from the documented headers or limits (SO-6).
14. Per-provider state-machine tests covering success, pending, fail, retry and delete for LinkedIn, YouTube, X, Facebook and Instagram (SO-8).
15. Build LinkedIn Document and Poll posts, which the owner directive requires.

**R-E. Functional defects (hard gate 2).**
16. Payroll: compute SHIF at 2.75% of gross with the documented minimum, and NSSF with the Feb-2025 Tier I/II limits.
    - Pass: tests with KRA/NSSF worked examples (HR-1, G-C3).
17. Quality: refuse release by the inspector or creator; require `quality.approve`; add a DB or service check.
    - Pass: tests (QA-2).
18. FEFO on scanned outbound picks (`sales_service.py:542-565`).
    - Pass: test where the earlier-expiry lot is forced (WH-1).
19. Route `/cms/media` uploads through the ClamAV scan.
    - Pass: an EICAR test (CMS-4).
20. Core `/ai` endpoints fall back with a visible notice on timeout or 429. Add an LLM HTTP simulator (Anthropic, OpenAI, Gemini) with base-URL configuration. Wire `AI_SEND_*_NAMES` into the masking.
    - Pass: tests (AI-1, AI-3, AI-5).
21. Install faster-whisper (licence review) and transcribe a fixture locally (AI-6).
22. Flutterwave adapter and simulator (success, pending, decline, late callback, refund), plus M-Pesa reversal and refund.
    - Pass: a reconciled-once test each (FI-2). Add a KES/USD order-to-cash test (FI-3).
23. Rescan Python dependencies (pip-audit or OSV) on the final pins.
    - Pass: an artefact with 0 high/critical (SE-6).

**R-F. Test-gap closures (no new feature).** One test each:
- CRM-2 custom-field filter and list view;
- CRM-3 activities and audit kept after a merge;
- CRM-4 team scope (add it) on list, detail and export;
- CRM-5 bulk edit (add it) atomic;
- COM-1 IMAP/SMTP simulator;
- SA-1 bounce stop;
- SA-3 unavailable owner skipped;
- SA-5 crash and resume;
- MK-1 chained metrics;
- MK-2 SMS/WhatsApp honour the unsubscribe;
- MK-4 bounced/complained at send time;
- SV-1 portal reply re-opens a ticket;
- SV-5 restart and single escalation;
- DI-1 partition fetch;
- DI-3 Parquet schema evolution;
- DI-5 outbound HMAC header;
- MF-2 MRP → PR/PO;
- LG-3 self-confirm with `finance.approve`;
- LG-4 per-user outbox;
- LM-3 install, push and camera walkthrough;
- SE-2 public-route rate-limit sweep with Redis;
- SE-4 populated downgrade to 0081 and upgrade back.

**R-G. Performance.**
24. Meet the `PERFORMANCE_BUDGETS.md` p95 budgets at 25 users on a dedicated host, or have the owner formally re-agree the thresholds. The rubric says "agreed thresholds", so a renegotiated budget has to be recorded before SE-5 can pass.

**R-H. Gate process.**
25. Freeze one candidate SHA after R-A..R-G. Rerun the DB, no-DB, frontend, persona, action and SAM suites on it. Then do the independent re-score.

## 7. Verdict

**M52.S01.T014: FAIL.**
- 0 of 20 categories reach their threshold.
- 9 of the 23 owner-selected rows are red.
- Hard gates 1, 2, 5 and 6 fail.

No score here is inflated: every PASS cites an artefact or file:line, and every gap is listed above. M52 must stay NOT DONE.
