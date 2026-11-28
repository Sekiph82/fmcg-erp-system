# POVU ERP: reuse plan for 12 open-source archives

Method: read-only. I read the zips with Python `zipfile` and grepped the repo (`backend/app/...`, `frontend/src/...`, `TASKS.md` M53–M55, `docs/MULTI_COMPANY.md`). Nothing was extracted, run or modified. Paths inside zips are relative to each zip's top folder.

## 0. Verdict table

| # | Project | Lang / licence | Verdict |
|---|---|---|---|
| 1 | pdfme | TS, MIT | **Reuse (npm deps, pinned) + Node render sidecar.** The ERP has NO PDF or template engine today. Biggest real gap. |
| 2 | instagram-comment-to-dm (CampaignCue) | TS, MIT | **Port the engine to Python** (keyword matcher, private reply, dedupe, rate limit, tracked links). Don't deploy the product. |
| 3 | opensourcepos | PHP CI4, MIT **plus a footer-retention clause** | **Ideas and flows only, clean-room.** Do not copy code, views or language files. |
| 4 | PaddleOCR | Py, Apache-2.0 | **Optional upgrade.** RapidOCR (PP-OCR via ONNX) is already in the ERP. Add an invoice/table tier only. |
| 5 | LiveKit Agents | Py, Apache-2.0 + MODEL_LICENSE | **Sidecar worker** for realtime AI voice. Attaches to the M55 LiveKit SFU. |
| 6 | uptime-kuma | Node, MIT | **Run as a sidecar container, pull-only.** Take no code. |
| 7 | ai-native-callcenter | Go, Apache-2.0 | **Do NOT deploy.** Take designs: flow DSL, outbound-campaign rules, simulator harness, seed flows. |
| 8 | missed-call-textback | TS, **no LICENSE file** | **Idea only** (about 40 lines in Python). |
| 9 | auto-reply-calls | Kotlin Android, MIT | **Idea only** (status presets, 5-min dedupe). |
| 10 | freeswitch-master | C, MPL-1.1 | **No vendoring.** Run only as a separate container if a SIP-trunk route is chosen. |
| 11 | freeswitch-container-master | Dockerfile, no LICENSE | **Do NOT use.** FreeSWITCH 1.6.6, 2016-era. |
| 12 | instagramautomation | TS, "MIT" (175-byte truncated file) | **Do NOT use.** Weaker duplicate of #2 by the same author. |

## 1. What the ERP already has (so nothing is duplicated)

- **OCR.**
  - `backend/app/services/card_ocr_service.py` (M50.S01.T010) uses rapidocr 3.10.0, onnxruntime 1.20.1 and opencv-headless, pinned in `backend/requirements.txt`. It is a review-first draft with consent and a 7-day TTL.
  - `backend/app/api/v1/endpoints/receipt_ocr.py` is an explicit **stub** ("simulates OCR").
  - `invoice_match.py` / `invoice_match_service.py` do 3-way match but have no OCR ingestion.
- **Contact centre / voice.**
  - `contact_center_service.py` (queues, presence, callbacks, transfers, consent, retention), `voice_service.py` and `voice_carrier.py` (Twilio plus an Africa's Talking capability matrix).
  - Endpoints: `endpoints/voice_cc.py`.
  - Models: `models/m49_voice.py`, `models/voip.py`.
  - Missed or overflowed calls already create at most one `VoiceCallback` per phone number.
  - `transcription_service.py` and `transcription_pipeline_service.py` (faster-whisper or HTTP).
  - `tts_adapter.py` (piper/espeak, EN/SW/TR).
  - `conversation_intel_service.py`.
  - `service_agent.py`: a grounded, citation-based chat agent with confirm-before-write tools, injection scan, safety escalation and EN/SW/TR.
  - There is **no realtime streaming voice loop** (STT→LLM→TTS over a phone leg) and no outbound AI campaign or DNC list.
- **SMS.** `sms_sender.py` is OTP-only (Twilio, dev console mode). There is no generic SMS or text-back sender.
- **Social.**
  - `social_service.py` has `ingest_meta` (FB feed comments, IG comments and mentions) and `_store` with opt-out and retention.
  - `endpoints/social_m49.py` has the inbox, two-person reply approval (`/inbox/{iid}/reply/{action}`) and moderate hide/delete.
  - There is **no keyword automation and no private-reply (DM) path**.
  - `marketing_send_guard.py` and `endpoints/whatsapp.py` (consents, templates) exist.
- **PDF / documents.** There is no reportlab, weasyprint or pdf library (`requirements*.txt`, `frontend/package.json`). Printing is `window.print()` on a few pages (payslips, gs1, employee cards, dispensing, traceability). `document_storage_service.py` only validates uploads. `label_printer_service.py` does ZPL/TSPL over TCP with a private-IP pin. `etims_connector.py` has `build_etims_payload` for invoices.
- **Monitoring.** `main.py` has `/live`, `/ready`, `/health`, `/metrics` (METRICS_TOKEN or loopback). Also `core/observability.py` and `endpoints/security_monitor.py`. No status page, no external probes, no SIP or Postgres probes.
- **POS.**
  - Backend: `endpoints/pos.py` (sessions, sales, void, dashboard; GL posting rule `pos/POS_SALE` and reversal), `models/pos.py`.
  - Frontend: `frontend/src/app/dashboard/pos/{page,sales,sessions}`.
  - Payment methods: CASH, MPESA, CARD, SPLIT.
  - **Missing:** returns/refunds, hold/resume, receipt print, barcode-scan flow, fixed-amount line discounts, a payment-type cash-up report, shortcut keys, eTIMS on POS sales.
- **Cross-cutting rules every item must follow.**
  - `core/provider_http.provider_client` is the only outbound client. In live mode **it requires public IPs and pins DNS**; in local mode it allows only loopback, `*.localhost`, `*.test`.
  - Simulators: `backend/tests/provider_sim/*_app.py`.
  - `core/module_registry.py` (`EndpointRouteDefinition`, permission actions, `ai_modes`).
  - Frontend `tx()` in `frontend/src/lib/i18n/core.ts` for EN/SW/TR.
  - Multi-company: a `company_id` column plus RLS on every tenant table (`db/tenancy.py`, `core/tenant_context.py`, `for_each_company`; migration pattern `20261202_0088_m52_tenancy.py`).
  - Memory rules: POVU SKUs only in seeds, no mango/cola/sugar.
  - Tests run only at the milestone gate. Clean up all temp artifacts.
- **M53–M55 (TASKS.md lines ~3969–4004).**
  - M53 adopts Element Web, Synapse and matrix-js-sdk.
  - M54.S01.T003 is the 24/7 AI customer rep as a Matrix bot, reusing `service_agent` and M50 RAG.
  - M55.S01.T001 enables Element Call / MatrixRTC with a **self-hosted LiveKit SFU**, the lk-jwt authorization service and TURN. "Not new calling code."
  - M49.S01.T004 left "at least one additional documented carrier or SIP adapter when feasible" open.
- **Gap that matters (design decision for all sidecars).** `provider_client` blocks private docker hostnames in live mode, so the ERP must not call Kuma, the PDF renderer or an OCR sidecar through it. Either:
  - add a tiny `internal_client()` beside `provider_client` with an explicit `INTERNAL_SERVICE_HOSTS` allow-list, private IPs only and pinned resolution (copy the pattern in `label_printer_service.py`), or
  - keep sidecars **pull or inbound only** (sidecar calls the ERP with a service token).
  - I recommend the `internal_client()`. It is task P0 below.

---

## 2. Per-project plans

### 2.1 pdfme (`pdfme-main.zip`)

**1. What it is.** TypeScript monorepo, MIT, © HandDot, with MIT also in `packages/pdf-lib`. Package versions in the repo are `0.0.0`, so pin **published npm releases** (`@pdfme/common`, `/schemas`, `/generator`, `/ui`, optionally `/cli`, `/converter`, `/manipulator`) instead of vendoring source. Fully embeddable in a proprietary ERP. Keep the MIT notice in `THIRD_PARTY`/SBOM (`docs/DEPENDENCIES_SBOM.md`).

**2. Valuable parts.**
- Template JSON: `packages/common/src/schema.ts` (`Template`, `Schema`, `BasePdf`, `Font`, `GenerateProps`). A template is `{basePdf, schemas:[[{name,type,content,position,width,height,...}]]}`.
- Generator: `packages/generator/src/generate.ts` (`generate({template, inputs, plugins, options:{font}})` returns a PDF as `Uint8Array`). Runs in Node and browser.
- Schema plugins, `packages/schemas/src/`: `text`, `multiVariableText` (`{{customer}}` placeholders), `tables` (dynamic row count with page breaks, `dynamicTemplate.ts`), `barcodes` (qrcode, code128, ean13, upca, **gs1datamatrix**, pdf417), `image`, `svg`, `shapes`, `lists`, `select`, `date`, `checkbox`. By default only `Text` is built in (`builtins.ts`), so each plugin must be passed in explicitly.
- Designer/Form/Viewer: `packages/ui/src` (React, antd, react-moveable). Used as the template designer page.
- CLI: `packages/cli/src/commands/{validate,doctor,generate}.ts`. Useful for CI template validation and golden-PDF checks.
- `packages/jsx` and the md2pdf playground. Skip.

**3. Adaptation.**
- **New module `document_templates`** (register in `module_registry.py`; permission actions view/create/edit/approve).
  - Table `document_templates`: `company_id` + RLS, `doc_type` (SALES_INVOICE, DELIVERY_NOTE, PO, GRN, PAYSLIP, POS_RECEIPT, LOT_LABEL, QUOTE ...), `locale`, `version`, `status` (DRAFT/APPROVED, two-person approve like social replies), `template_json`, `sample_inputs`. Migration follows the tenancy pattern.
  - The backend **maps ERP records to `inputs`** (flat dict plus 2D arrays for tables). The template author never writes SQL. Mappers go in `services/document_render_service.py`.
- **Rendering must be server-side** (emailed invoices, eTIMS QR, stored PDFs, POS receipts). Run a tiny **Node sidecar `pdf-render`** (`@pdfme/generator`, `@pdfme/schemas`, fonts) with `POST /render {template, inputs}` returning `application/pdf`. Bind it to an internal network, require a service token, and call it via `internal_client()`. Optionally also render in-browser for the designer preview.
- **Designer:** page `/dashboard/settings/document-templates` with `@pdfme/ui` loaded `dynamic(..., {ssr:false})`. The ERP frontend is **React 18**, and the repo's `@pdfme/ui` main pulls React 19.3, antd 6 and form-render. Pin a published `@pdfme/ui` whose peers support React 18, or isolate the designer in an iframe route with its own bundle. Verify at pin time, because this is the one real integration risk. Bundle weight is large, so the designer route only.
- **Fonts:** ship Noto Sans or Roboto (OFL), which cover Turkish ğ ş İ ı, Swahili and KES. Fonts are passed as `options.font`.
- **Kenya:** KES formatting and KRA PIN fields, an eTIMS QR (`qrcode` schema) on invoices, 80 mm receipt templates (custom `basePdf` width), GS1 DataMatrix and code128 for lot labels (complements `label_printer_service.py` ZPL).
- **i18n:** a template per locale, or `multiVariableText` with the label strings passed in `inputs` from the backend using the existing locale catalogues.
- **Tenancy/RBAC:** template CRUD and render require `require_permission` on `document_templates`. Rendering a record checks the caller's access to that record. Logos come from the company Brand Vault, never from user URLs (SSRF). Images are inlined server-side from storage, not fetched by the sidecar.
- **Seed data:** POVU SKUs only.
- **Migration path:** keep `window.print()` pages as the fallback. Convert one doc type at a time. Phase 1: invoice, delivery note, POS receipt.

**4. Effort and risks.** Sidecar plus render API: M. Designer page: M. Each doc type: S. The mapper layer is the real work. Risks: React 18 compatibility and antd bundle weight; PDF/A or eTIMS legal format (the QR content comes from `etims_connector`, not pdfme); font licensing. Activation: none (all local).

**5. Acceptance tests (gate).**
- Golden render: a fixed invoice with 60 lines produces a PDF (checks: `%PDF` header, page count, SHA of extracted text per page) with a table that page-breaks and a QR that decodes.
- EN/SW/TR templates render ğ/ş/İ.
- A DRAFT template cannot be used for a real document (403/409); approval needs a second user.
- Company A cannot read or render company B's template (RLS) or record.
- The sidecar rejects calls without a service token and is unreachable from the public network.
- `pdfme validate` runs over all stored templates in CI.
- Designer smoke (Playwright): open, drag a field, save, preview.

---

### 2.2 instagram-comment-to-dm / CampaignCue (`instagram-comment-to-dm-main.zip`)

**1. What it is.** Next.js 14 + Prisma + BullMQ + Redis, MIT (© 2026), self-hostable "comment `LINK`, get a DM" engine. TypeScript, so it cannot be embedded in the Python ERP. **Port the logic; do not run the product** (it brings its own auth, billing, Stripe, Resend, Postgres schema and multi-workspace model, which duplicate the ERP). Keep the MIT notice with any ported text.

**2. Valuable parts.**
- `lib/utils/keyword-matcher.ts`: `stripSpecialCharacters` (removes emoji ranges and punctuation) and `matchKeywords(text, keywords, wholeWord)`. About 60 lines. Port directly (add Unicode-aware handling for Turkish dotless i; the TS version uses `\w`, which breaks on non-ASCII letters).
- `lib/meta/client.ts`: **`sendPrivateReply`**. `POST https://graph.instagram.com/{ver}/{ig-id}/messages` with body `{recipient:{comment_id}, message:{text}}`. Typed error mapping: code 190 token expired, 4/17/368 rate limit, 10/100/200 permission. `subscribeInstagramAccountToWebhooks` subscribes to `comments` and `messages`; `refreshLongLivedToken` (60-day tokens).
- `lib/queue/dm-worker.ts`: the state machine that matters. For every matching automation: dedupe via `DmLog` unique `(automation_id, comment_id)`; statuses PENDING, SENT, FAILED, SKIPPED_PLAN_LIMIT, SKIPPED_RATE_LIMIT; reserve the usage slot, then the rate slot, release the reservation on failure; requeue with 30-minute delay up to 3 times; backoff 5/15/45 min.
- `lib/utils/rate-limiter.ts`: Redis atomic reserve (Lua INCR with TTL); cap 190/hour/account. This is the author's conservative number, so make it configurable per company.
- `lib/tracking/message.ts` plus `lib/tracking/analytics.ts`: `{username}` and `{link}` merge tags and tracked redirect links (`/r/{slug}`) with click and CTR.
- `lib/meta/webhook.ts`: `verifyWebhookSignature` (HMAC-SHA256 `sha256=`) and `parseCommentEvents`. The ERP already has `social_service.verify_meta` and `ingest_meta`; extend, don't duplicate.
- `lib/templates/campaign-templates.ts`: keyword campaign presets. Use only as inspiration with POVU wording.
- `META_APP_REVIEW.md`: permissions `instagram_business_basic`, `instagram_business_manage_comments`, `instagram_business_manage_messages` and the review demo script. Reuse for the owner's activation checklist.
- `__tests__/keyword-matcher.test.ts`, `rate-limiter.test.ts`, `dm-worker.test.ts`, `webhook.test.ts`: test cases to port as pytest.
- Not needed: billing, magic-link auth, agency workspaces, SEO pages.

**3. Adaptation.**
- **New `backend/app/services/social_automation_service.py`**, hooked from `social_service._store` or `ingest_meta` after the item is stored.
- Tables (company_id + RLS): `social_automations` (channel_id, `post_id` nullable for all posts, `keywords[]`, `whole_word`, `dm_template`, `tracked_url`, `is_active`, `window`), `social_dm_log` (unique `(automation_id, comment_external_id)`, status, attempts, error, `sent_at`).
- Sending: through `provider_client` to `graph.facebook.com` / `graph.instagram.com`. The ERP tokens for `SocialChannel` already exist; reuse them. Add a **provider_sim** route to `tests/provider_sim/social_m49_app.py` (`POST /{id}/messages`).
- Queue: no BullMQ. Use the ERP's existing job loop (`hub_tick` stage plus `for_each_company`) and Redis, which is already a dependency, for the hourly counter.
- Guardrails that are ERP-specific:
  - `marketing_send_guard`.
  - `social_listening.is_opted_out` (an opted-out author is never DM'd).
  - Draft→approve (two-person) before an automation can go active, like the reply flow.
  - Brand-claim checks.
  - Audit rows.
  - A kill switch and per-day cap.
  - No sending when `listen_enabled` is false.
- **Meta policy, verify at activation.**
  - A private reply is allowed **only to a comment on the business's own post, once per comment, within 7 days** of the comment.
  - It needs Advanced Access via App Review for `manage_messages`.
  - After the user replies, the normal 24-hour messaging window applies.
  - Never DM people who didn't comment. No scraping.
  - The DM may carry a `wa.me` link to move the lead to WhatsApp only with consent, and then ERP `whatsapp` consent rules apply.
- **UI:** an "Automations" tab in the existing social dashboard (list, create with keyword chips, log with filter, tracked-link stats), all `tx()`, EN/SW/TR.
- **Lead hand-off:** the commenter is created or updated as a CRM lead/contact via `crm_lead_capture_service` with source "IG comment". Leads count toward attribution (`crm_attribution_service`).

**4. Effort and risks.** M (about 8 files). Risks: Meta policy and App Review (activation-only, needs a real IG Business account, a Facebook Page and a Meta app); token refresh job; an "instant DM spam" reputation risk, which is mitigated by the caps above. Activation prerequisites: Meta developer app with live review, IG Business/Creator account linked to a Page, `META_APP_SECRET`, webhook callback URL on a real domain.

**5. Acceptance tests.**
- Keyword matcher parity cases, including Turkish (İstanbul/ı), Swahili, emoji-only, `LINK!!!`, partial vs whole word.
- Replayed webhook creates exactly one DM log row and one send (idempotent).
- Rate cap: the 191st reservation is requeued, and after 3 requeues is SKIPPED_RATE_LIMIT.
- Token-expired (190) marks the channel needs-reauth without losing the job.
- A comment older than 7 days is SKIPPED (no call made).
- An opted-out author is never DM'd.
- An unapproved automation never sends.
- Cross-company: company A's webhook never triggers company B's automation (RLS).
- All sends go through `provider_client` against the sim.

---

### 2.3 opensourcepos (`opensourcepos-master.zip`)

**1. What it is.** PHP CodeIgniter 4, a full POS (sales, receivings, cash-ups, giftcards, item kits, taxes, reports, 40+ languages incl. `sw-KE`, `sw-TZ`, `tr`). **MIT with extra clauses:** "you cannot claim copyright or ownership", and the **footer signature (version, hash, link to opensourcepos.org) MUST be retained and visible on every page**. That is incompatible with a white-labelled POVU UI if any OSPOS code, view or language string is copied into the product. PHP also cannot be embedded. **Decision: use it as a behavioural reference only, written clean-room** (no copied code, templates or translation strings; read, then re-specify in your own words and Swahili review). If anyone wants to copy a file, get a legal review first. Running OSPOS itself as a separate sidecar app is not recommended (duplicate inventory/customer master).

**2. Behaviours worth re-implementing (with the reference path).**
- Register modes (`Libraries/Sale_lib.php::get_register_mode_options`): sale, quote, work order, invoice, **return**. Return = negative quantities with the original lines (`return_entire_sale`, `is_return_mode`). POVU: add `POSSale.sale_type` (SALE/RETURN) with `original_sale_id`, stock re-entry and GL reversal reusing `_reverse_pos_sale_in_gl`.
- **Suspend/hold** (`Controllers/Sales.php::postSuspend`, `getSuspended`, `postUnsuspend`, `getDiscardSuspendedSale`): a HELD status on `pos_sales`, resumable by any cashier at the same register, with an expiry job.
- Multi-tender payments (`addPayment`, `get_payments_total`, `get_amount_due`, change due), payment types incl. gift card and reward points. POVU already has CASH/MPESA/CARD/SPLIT; add a `pos_payments` child table so SPLIT is real (cash plus M-Pesa ref plus card ref).
- Line discounts of two kinds, percent or fixed (`get_item_discount`, `Sale_lib.php`); `bcmath` decimal arithmetic. POVU uses `Decimal` already; add fixed discounts and a manager-override permission for discounts above a threshold.
- **Cash-up** (`Controllers/Cashups.php`, `Models/Cashup.php`; columns `open_amount_cash`, `transfer_amount_cash`, `closed_amount_cash/card/check/due`, `closed_amount_total`). `_calculate_total` is recomputed server-side, and `tests/Controllers/CashupControllerTest.php` asserts that a tampered client total is ignored. POVU `close_session` only compares cash. Extend to per-tender expected vs counted (cash, M-Pesa, card), cash drops/paid-outs, a blind count, an X report (mid-shift) and a Z report (end of day), with variance approval.
- **Receipts** (`Views/sales/receipt_default.php`, `receipt_short.php`, `Views/partial/print_receipt`): configurable header (logo, address, phone), per-line discount lines, tax breakdown, payments and change, barcode, "print after sale" setting, e-mail receipt. POVU renders these via pdfme (2.1) 80 mm templates plus an ESC/POS or browser print path, with the eTIMS QR.
- Keyboard shortcuts (`KEY_SHORTCUT_DEFAULTS`: ESC cancel, ALT+1..9 for items, customers, suspend, suspended, amount, payment, complete, finish, help). Adopt the idea with POVU's own bindings and a help dialog.
- Barcode-first register: the search field is autofocused and an exact barcode match adds the line. `frontend` already ships `barcode-detector` 3.2.3 (camera scan). Add a USB-scanner wedge path (keystroke burst plus Enter) and GS1 barcode parsing via `gs1_service.py`.
- Stock warning on out-of-stock (`out_of_stock`, `get_quantity_already_added`), item kits/bundles (POVU: reuse BOM/promotions), customer discount and reward points (POVU already has loyalty, so integrate, don't copy).
- Other flows worth a later look, not now: receivings (the ERP has procurement/GRN), expenses (exists), Giftcards (new, small).
- **Swahili/Turkish glossary:** `app/Language/sw-KE/Sales.php`, `Cashups.php`, `Receivings.php` etc. are a vocabulary check for POS terms (e.g. "Chenji" for change, "Fedha Taslimu" for cash). Use only as a reference for a native-speaker review; do not copy files.

**3. Adaptation.** Extend `models/pos.py`, `endpoints/pos.py` (keep `get_current_user` and add `require_permission` for pos, `pos.void`, `pos.discount_override`, `pos.cashup_approve`), and `frontend/src/app/dashboard/pos/*`. Add `pos_payments`, `pos_cash_movements`, `pos_session_reports`, all with `company_id` RLS. Return and void paths post GL reversals via the existing rule pipeline (`posting_rules_catalog`). eTIMS: POS sales that need a KRA receipt go through `etims_connector.build_etims_payload` (today invoice-based; verify the OSCU/VSCU vs eTIMS Lite requirement for retail receipts at activation). Stock moves go through `inventory_service`. M-Pesa tender: use the existing STK push (`mpesa_daraja_service`, `payment_link_service`) rather than a manual ref. All strings `tx()`. POVU SKUs in seeds.

**4. Effort and risks.** Returns plus hold plus cash-up report: M each. Receipt print: S after pdfme. Licence risk (footer clause) is entirely avoided by not copying. Hardware (activation-only): receipt printer, cash drawer (ESC/POS kick pulse), barcode scanner, real Daraja credentials, KRA eTIMS device/credentials.

**5. Acceptance tests.**
- Return of a completed sale restores stock, reverses the GL once, and is refused twice.
- Hold and resume keep totals and prices; an expired hold is released.
- Split payment 60% cash plus 40% M-Pesa sums exactly and change is only paid on cash.
- A tampered cash-up total sent by the client is recomputed; the variance above the limit needs a second approver.
- X/Z report totals equal the sum of the sales per tender.
- Discount above the threshold needs the override permission.
- Barcode and GS1 scan adds the right line; unknown code shows an error.
- Receipt PDF contains the eTIMS QR and the KES breakdown in EN/SW/TR.
- Company isolation on every POS table.

---

### 2.4 PaddleOCR (`PaddleOCR-main.zip`)

**1. What it is.** Python, **Apache-2.0** (package, PaddleX dependency and models). Compatible. Note `pyproject.toml`: `paddlex[ocr-core]>=3.7,<3.8`; optional extras `doc-parser` (PP-StructureV3/VL), `ie` (PP-ChatOCRv4), `trans`.

**2. Valuable parts.**
- `paddleocr/_pipelines/ocr.py` (`PaddleOCR`): text detection plus recognition. PP-OCRv6 is the default (tiny/small/medium, 50 languages incl. Latin script; `docs/version3.x/algorithm/PP-OCRv6/PP-OCRv6.en.md`); PP-OCRv5 multi-language list includes **Swahili (sw) and Turkish (tr)**, with `latin_PP-OCRv5_mobile_rec` (`docs/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.en.md`).
- **`engine` option** (PaddleOCR 3.5+; `docs/version3.x/inference_deployment/local_inference/inference_engine.en.md`): `paddle`, `transformers`, **`onnxruntime`**. Example in `deploy/ios_demo/scripts/ocr_reference_run.py` (`engine="onnxruntime"`). That would let it run on the **onnxruntime the ERP already ships**, without PaddlePaddle. ONNX model export: `docs/version3.x/inference_deployment/others/obtaining_onnx_models.en.md` (`paddlex --install paddle2onnx`).
- `paddleocr/_pipelines/pp_structurev3.py` (PP-StructureV3: layout, tables to HTML/Markdown, formulas, seals) and `table_recognition_v2.py`. This is what turns a supplier invoice or delivery note into line-item tables. `paddleocr_vl.py` (PaddleOCR-VL-1.6, 0.9B VLM) is the highest-accuracy document parser; it needs a GPU (CC ≥ 7/8 per `pipeline_usage/PaddleOCR-VL.en.md`) and a vLLM/FastDeploy server.
- `pp_chatocrv4_doc.py` (KIE with an LLM): built around Baidu ERNIE. **Don't use**; do KIE with the ERP's own `ai_provider`/Claude over the OCR output with grounded quote-checking (same rules as `conversation_intel_service`).
- Service deployment (basic serving HTTP API): `docs/version3.x/pipeline_usage/OCR.en.md` ("Service Deployment" ≈ line 1895) and `PP-StructureV3.en.md`. `deploy/docker/hubserving` is legacy; don't use.
- `api_sdk/*` (Go/TS clients for the hosted Baidu API): skip. `benchmark/`, `configs/`, android/ios demos: skip.

**3. Adaptation.**
- **Tier 0 (keep):** RapidOCR in `card_ocr_service.py` for business cards. No change.
- **Tier 1 (small):** make the OCR engine pluggable in a new `services/ocr_engine.py` (`status()`, `read(image) → [(box, text, score)]`), selected by `OCR_ENGINE=rapidocr|paddle_onnx|http`. `paddle_onnx` = `PaddleOCR(engine="onnxruntime", lang="latin"/default)` with PP-OCRv6 small ONNX models staged offline in an image layer (no runtime download). Use it for receipts and supplier docs where RapidOCR's older model is weak.
- **Tier 2 (sidecar, activation-heavy):** a `paddleocr-docparser` container (PP-StructureV3 CPU, or PaddleOCR-VL on GPU) behind `internal_client()`, only for invoice and delivery-note parsing.
- **Replace the `receipt_ocr.py` stub** with the real engine. Workflow: upload → OCR → LLM field extraction constrained to the OCR text → **DRAFT only** with confidence and source boxes → human review → `invoice_match`/`expenses` draft. Reuse the card-OCR pattern (consent, size/pixel limits `MAX_IMAGE_BYTES`, `MAX_PIXELS`, in-memory image thrown away, 7-day draft TTL). Kenyan specifics to extract: KRA PIN, eTIMS control unit/QR number, KES VAT 16%, M-Pesa transaction codes.
- Heavy work runs in a worker thread or the job loop (not the request loop), with a per-company concurrency cap. RBAC `require_permission`, `company_id` on drafts.

**4. Effort and risks.** Tier 1: S–M. Tier 2: L (sidecar, GPU, table-to-lines mapper). Risks: PaddlePaddle is 200 MB+ and conflicts with other inference engines ("install only one engine per environment" per the doc), so prefer the ONNX route; model size (VL 0.9B needs GPU); CPU latency of structure parsing (seconds per page). Activation: GPU host (only for VL), model files mirrored offline.

**5. Acceptance tests.** A synthetic POVU supplier invoice PNG/PDF (generated with pdfme, no real data) yields the expected 5 lines, totals and PIN, with the draft status not posted. An image over the byte/pixel limit is rejected. A blank or hostile image returns "no text", never an invented value. The ERP never claims OCR text the engine did not return (extractor quotes must exist in OCR text). EN/SW/TR sample receipts; cross-company draft isolation; cleanup of temp files.

---

### 2.5 LiveKit Agents (`agents-main.zip`)

**1. What it is.** Python realtime voice/video agent framework, **Apache-2.0**. `MODEL_LICENSE` governs LiveKit's turn-detector models: usable free but **only with the LiveKit Agents framework** (fine for POVU, but it binds). Requires Python 3.10–3.14. Dependencies in `livekit-agents/pyproject.toml` (httpx2, openai>=3.19, opentelemetry 1.45.x, aiohttp, `livekit==1.1.21`) **conflict with the ERP's pins** (`httpx==0.27.0`, `openai>=1.35`). **Run it as its own process/container with its own venv**, never inside the ERP backend.

**2. Valuable parts.**
- Core: `livekit-agents/livekit/agents/voice/agent.py` (`Agent`, `AgentTask`), `agent_session.py` (`AgentSession`: STT→LLM→TTS, interruptions, preemptive generation), `worker.py` (`AgentServer`, `@server.rtc_session()` entrypoint, job dispatch), `llm/tool_context.py` (`function_tool`, `RunContext`, `ToolError`), `llm/mcp.py`, `evals/` and `simulation.py` (scenario simulation), `metrics/`.
- Telephony pieces under `voice/`: `amd/` (answering-machine detection, for outbound), `ivr/`, `recorder_io/` (call recording), and `beta/workflows/`: `warm_transfer.py` (`WarmTransferTask`, uses LiveKit SIP outbound), `phone_number.py`, `email_address.py`, `name.py`, `dtmf_inputs.py` (`GetDtmfTask`), `beta/tools/end_call.py`, `send_dtmf.py`.
- Plugins: `livekit-plugins-silero` (VAD, local), `-google` (STT language list includes **sw / sw-KE**), `-openai`, `-deepgram`, `-azure`, `-anthropic`, `-elevenlabs`, `-cartesia`. The ERP's existing piper TTS (sw/tr/en) and faster-whisper are not LiveKit plugins; write thin custom `stt.STT`/`tts.TTS` adapters (an `HTTP` adapter to the ERP's `transcription_service` contract is possible but streaming matters; start with a hosted STT).
- Examples to copy patterns from: `examples/frontdesk/` (booking agent with tools plus `test_agent.py` using `sess.run(user_input=...)` and `scenarios.yaml`), `examples/drive_thru/` (**order-taking by voice** with menu injection, order state `order.py`, tools built dynamically; `database.py`), `examples/telephony/basic_dtmf_agent.py`, `examples/telephony/bank-ivr/` (IVR navigation), `examples/healthcare/`, `examples/voice_agents/basic_agent.py` and `llamaindex-rag/` (RAG tool).
- Caveat: most examples use `inference.STT/LLM/TTS(...)`, which is **LiveKit Cloud's paid inference gateway**. Replace with direct provider plugins using the ERP's own keys, or the scripted fakes for tests.
- Not needed: avatar plugins (`tavus`, `did`, `anam` ...), 60+ unused vendor plugins, `livekit-blockguard`, `livekit-durable`.

**3. Adaptation.**
- **Attach to M53–M55, don't duplicate.** M55.S01.T001 already stands up a self-hosted LiveKit SFU (+ TURN). The agent worker registers to the same server with a different API key/namespace. Element Call rooms (lk-jwt-service) stay separate from PSTN/agent rooms. PSTN needs the separate **LiveKit SIP** service (not in this zip; Apache-2.0) with a Kenyan SIP trunk (Safaricom/Airtel business SIP, Africa's Talking SIP, or Twilio Elastic SIP).
- New sidecar `voice-agent/` (own `pyproject`, pinned `livekit-agents`, one plugin set). The agent is a **thin voice shell over existing ERP logic**: each user turn calls an ERP internal endpoint that wraps `service_agent.respond(...)` (grounded, citation-checked, confirm-before-write, safety escalation) and then speaks the answer. The LLM never chooses ERP tools directly, same rule as `service_agent`. This keeps price, stock and refund guard rails in one place. Voice-specific tools: `lookup_order_status`, `lookup_invoice_balance`, `create_callback`, `transfer_to_human` (warm transfer into the ERP queue, which is already modelled in `contact_center_service`), `end_call`.
- ERP side: a new `voice_ai` module with an internal-API router (service-token auth, company resolved from the dialled DID), `VoiceAiSession` records (transcript, outcome, disposition) written into the existing `CallLog`/`m49_voice` models, so supervisors, retention, consent and transcript coaching are shared. Recording needs spoken consent, as in `contact_center_service.record_consent`; the consent prompt is part of the agent's greeting. Recordings are purged by the existing retention job.
- **Outbound AI campaigns:** see 2.7 for the DNC / calling-hours rules to port. Use `voice/amd` to hang up on voicemail.
- Languages: EN/SW/TR. Pick STT per language (Google sw-KE). Verify TTS quality per language before promising Swahili voice. The ERP's `tts_adapter` reports UNSUPPORTED rather than speaking the wrong language; keep that honesty.
- Tests without paid calls: scripted fake `llm.LLM`, `stt.STT`, `tts.TTS` plus `AgentSession.run(user_input=...)` (text mode).

**4. Effort and risks.** M for a text-testable agent shell plus ERP endpoints; L including SIP trunk and recording; the custom STT/TTS adapters add M. Risks: dependency isolation; latency and cost of hosted STT/LLM/TTS; Swahili recognition quality; telecom regulation (Kenya Data Protection Act consent, Communications Authority rules for outbound marketing calls, Safaricom DND); the licence on turn-detector models. Activation prerequisites (real accounts/hardware): LiveKit server plus SIP service on a public host with TLS/UDP ports, a SIP trunk and DID from a Kenyan carrier or provider, STT/LLM/TTS provider keys.

**5. Acceptance tests.** Scripted-fake session: an "order status" turn returns a grounded answer through the `service_agent` wrapper and writes a `CallLog` with transcript; a refund request is refused and handed to a human; a safety complaint ("rash", "swallowed") escalates and creates the lot-linked complaint; the consent prompt "press 1 / say yes" gates recording; no consent means no recording URL stored; the agent never reveals another customer's order (company and customer isolation); transfer creates a queue entry; the worker restarts mid-call without orphaning the `CallLog`; DTMF phone-number capture validates E.164.

---

### 2.6 uptime-kuma (`uptime-kuma-master.zip`)

**1. What it is.** Node.js (v2 images, `louislam/uptime-kuma:2`), Vue 3, SQLite by default, **MIT** (one bundled module under `server/modules/prometheus-api-metrics` is Apache-2.0). Compatible only as an **independent sidecar**. Do not merge its code into the ERP.

**2. Valuable parts.**
- Monitor types (`server/monitor-types/`): `postgres.js`, `redis.js`, `tcp.js`, `ping.js`, `dns.js`, `mqtt.js` (the ERP has an MQTT bridge), `smtp.js`, **`sip-options.js`** (uses `sipsak` for SIP OPTIONS, i.e. trunk/FreeSWITCH/LiveKit-SIP health), `websocket-upgrade.js` (Synapse/LiveKit), `real-browser-monitor-type.js`, `group.js`, plus built-in HTTP/keyword/JSON-query and **Push** monitors (`server/routers/api-router.js`, `GET/POST /api/push/:pushToken?status=up&msg=`, line ~377).
- Notifications (`server/notification-providers/`): `matrix.js` (CONNECT room alerts), `webpush`, `twilio`, `waha` (WhatsApp), `telegram`, `webhook`, `smtp`, 90+ more.
- Status pages and the API-key-protected `api-router` (`/api/info`, `/api/monitors`). `compose.yaml` is a ready sidecar (port 3001, `./data` volume).

**3. Adaptation.**
- Add an **optional compose profile `monitoring`** to `docker-compose.prod.yml` / `staging`: `louislam/uptime-kuma:2` pinned by digest, a data volume, bound to the internal network, reached through the reverse proxy with SSO or basic auth at an admin path. No code vendored; provisioning is a documented `monitors.json` list plus a seed script (Kuma's socket API) kept under `ops/`.
- **Pull-only from the ERP's side (avoids the `provider_client` problem).**
  - HTTP monitors for `/ready` (200 and keyword "ok"), `/health`, and `/metrics` (Bearer `METRICS_TOKEN`) as JSON-query monitors.
  - Add one ERP endpoint, `GET /api/v1/ops/job-heartbeats` (service-token), that returns per-job last-success timestamps (hub_tick stages, outbox, social poll, M-Pesa reconcile). Kuma's JSON-query monitor flags a stale job. No outbound push from the ERP is needed.
  - TCP/Postgres/Redis monitors for the data plane; SIP OPTIONS for the carrier trunk; WebSocket for Synapse/LiveKit once M53/M55 exist; certificate-expiry on public hosts.
- Alerting: Matrix room in CONNECT, Web Push, plus email/SMS to the owner via the existing providers. A **public status page** is optional (customers/distributors) and shows only component names, never internals.
- The existing `security_monitor` and `observability` stay; Kuma is the external view (is the whole stack reachable), not a replacement.
- Tenancy: monitoring is infrastructure-level and single instance; per-company views are out of scope.

**4. Effort and risks.** S–M (compose profile, seed list, heartbeat endpoint, runbook). Risks: another stateful container to back up (SQLite file) and patch; admin UI must not be exposed publicly; `sipsak` is needed in the image for SIP monitors (use the stock image or note the limitation). Activation: none except real hosts to point at.

**5. Acceptance tests.** `GET /api/v1/ops/job-heartbeats` is denied without the token and returns only job names and timestamps; a stopped job turns stale; the compose profile renders (`docker compose config`) with the pinned digest; the seed list covers every route listed in `/ready` and the heartbeat; the `/metrics` URL in the seed uses a token placeholder, never a literal secret.

---

### 2.7 ai-native-callcenter (`ai-native-callcenter-main.zip`)

**1. What it is.** Go single binary (REST, SSE, web UI) plus PostgreSQL plus FreeSWITCH 1.11.3 with `mod_callcenter` and Lua. **Apache-2.0** (NOTICE: © 2026 Rason Yang). The AI leg is a speech-to-speech session via OpenAI-Realtime-style providers (openai, grok, qwen, doubao, or a gateway). English and Chinese only. Go cannot be embedded in Python, and the product overlaps the ERP's own contact centre and the M53–M55 plan. **Do not deploy it.** The FreeSWITCH image recipe uses a fork of `mod_audio_stream` pinned at an MIT commit; **upstream relicensed that module to AGPLv3 on 2026-10-03**, so never bump that pin.

**2. What to take (designs and tests, not code).**
- **Flow DSL idea** (`docs/flow-authoring.md`, `internal/flow/spec.go`, `predicate.go`): the model owns the dialogue, the flow owns the phase (instruction, allowed tools, transitions on tool results), and the backend owns facts and rules ("thick tools, thin flow"). Closed operator set for conditions, `alwaysAllowedTools` (always a way to reach a person), `maxTurns`, `closingTarget`, `maxDurationSec`, `announce` lines said verbatim. Re-express as an ERP JSON "voice flow" validated at load (reject unknown fields, as `flow.Load` does) and executed by the LiveKit worker.
- **Seed flows to adapt to POVU** (`internal/seed/flows/`): `early_collections.json` (friendly overdue reminder, owner verification by last 4 digits, no threats, dispute leads to human; maps directly to `dunning_service`), `lead_qualification.json` (maps to CRM leads), `field_service_appointment.json` (maps to field visits), `campaign_lead_followup.json`, `plan_change.json` and `mobile_support.json` (worked "thick tool" examples). Rewrite in POVU terms and EN/SW/TR.
- **Outbound campaign design** (`docs/design/10-campaigns.md`; code `internal/campaign`, `internal/dialer`, `internal/dayrange`): contact/attempt state machines, **DNC list** (`dnc_numbers`), calling-hours windows, "write ahead, then dial", customer-first then bot-on-answer (an unanswered call costs no bot), no transfer inside campaign calls, leads captured per contact, capacity admission by expected answers. These are the correctness rules the ERP's existing `DialerSession` (in `voice_service.py`) lacks.
- **Simulation harness** (`internal/flowsim`, `scenario.go`, `coverage.go`): scenario files with expected outcomes; port the concept to pytest scenarios against the LiveKit fake-LLM session.
- **Post-call wrap-up drafts** (`internal/wrapupdraft`, `internal/postcall`) and webhooks (`docs/design/09-webhooks.md`): the AI drafts a wrap-up that the agent confirms; fits CRM activity notes.
- **Telephony reference** (only if the FreeSWITCH route is chosen): `freeswitch/Dockerfile` (pinned FS v1.11.3 build from source, sha256-checked sounds, env-driven entrypoint; solves the "no free apt packages without a SignalWire token" problem), `freeswitch/scripts/aicc_inbound.lua`, `aicc_queue.lua`, `aicc_outbound.lua`, `deploy/carrier.md` (gateway file plus dial string `sofia/gateway/<name>/%s`), `deploy/e2e` (calleesim). Apache-2.0, so Dockerfile and Lua may be vendored with attribution if needed.
- Agent softphone: the web SIP phone is a separate repository, not in this zip. For ERP agents, use browser WebRTC (LiveKit SIP or FreeSWITCH WSS 7443); out of scope here.

**3. Adaptation.** Fold the above into the `voice_ai` module and the LiveKit worker (2.5): new tables `voice_ai_flows` (JSON, versioned, approved), `voice_campaigns`, `voice_campaign_contacts`, `voice_campaign_attempts`, `voice_dnc` (all `company_id` + RLS). Collections flows read `dunning` cases; outbound calls require recorded consent basis and DNC check. Calling hours default to Kenya time (EAT, UTC+3) and exclude Sundays/holidays unless allowed. Every outbound call and all content comes from approved flows only. Staff gets the existing `voice_cc` board for AI-vs-human visibility.

**4. Effort and risks.** Designs and flows: S–M (mostly specification and seed data). Campaign engine: M–L (state machines, idempotent attempt ledger). Risks: legal (Kenya DPA 2019 consent for automated calls, CA marketing-call rules, carrier terms on automated dialling); AI hand-off in campaign calls "has not worked well" per the project's own note, so keep human follow-up async via the existing callbacks. Activation: SIP trunk and outbound DID, provider keys.

**5. Acceptance tests.** Flow loader rejects unknown fields with a helpful error; a scripted collections scenario never reveals bill details when the answerer is not the owner and ends politely; a dispute creates a callback/human task instead of arguing; DNC numbers are never dialled; a call outside the calling-hours window is deferred, not placed; replay of the same attempt id does not double-dial; unanswered call consumes no agent slot; campaign pause/resume is idempotent.

---

### 2.8 missed-call-textback (`missed-call-textback-main.zip`)

**1. What it is.** 4 Vercel serverless TS functions plus Twilio. **No LICENSE file**, so default all-rights-reserved: treat as **idea only**. Not embeddable anyway.

**2. The idea.** `api/voice.ts` dials the owner for 20 s with `action=/api/voice-status`; `api/voice-status.ts` checks `DialCallStatus !== "completed"`, sends an SMS to the caller (`src/lib/missedCall.ts`: "Sorry we missed your call! This is {business}. Book a callback here: {url}") and speaks a goodbye; `api/voice-fallback.ts` sends the text even if the primary webhook fails; `api/sms.ts` auto-replies to inbound SMS and forwards the content to the owner (`forwardText.ts`); every webhook verifies the Twilio signature (`verifyTwilio.ts`). ERP equivalents already exist: signature check (`voice_carrier.twilio_signature_ok`), missed-call detection and a callback row (`contact_center_service`, `NO_ANSWER` branches around lines 224–293).

**3. Adaptation (about 40 lines).** In `contact_center_service`, after a missed or overflowed inbound call creates or bumps its `VoiceCallback`, enqueue **one text-back** per caller per window (the same dedupe idea as auto-reply-calls, 2.9), unless the caller opted out or is on a no-contact list. Add `services/sms_sender.py::send_text(to, body)` (today it is OTP-only) with providers Twilio and **Africa's Talking** (Kenya sender IDs, DND awareness), through `provider_client`, with a sim in `tests/provider_sim`. Template per queue and per language (EN/SW/TR via `tx()` on the backend message catalogue), including the callback-booking link (`/public/book/{slug}` exists). Inbound SMS auto-reply plus forward to the assigned agent belongs with the CRM inbox (`crm_inbox_service`) instead of a bare forward. Record the SMS in the call's timeline (`customer_timeline_service`) and cost accounting. No marketing content in the text-back (transactional only).

**4. Effort and risks.** S. Risks: SMS cost loops (a customer calling repeatedly), spam complaints, sender-ID registration. Activation: SMS provider account and approved sender ID.

**5. Acceptance tests.** A missed call sends exactly one SMS inside the dedupe window (second miss in the window increments `missed_count` only); an answered call sends none; an opted-out number gets none; provider failure leaves the callback intact and retries with backoff; SMS content localises per queue language; the message uses `provider_client` and the sim receives it; company isolation of templates.

---

### 2.9 auto-reply-calls (`auto-reply-calls-main.zip`)

**1. What it is.** Android Kotlin app, MIT (small, 5 source files). Runs on a phone, listens to the telephony state (`CallReceiver.kt`: RINGING→IDLE without OFFHOOK = missed) and sends an SMS by status (`StatusType.kt`: LUNCH, MEETING, DRIVING, BUSY, CUSTOM), with a 5-minute per-number dedupe (`PreferencesManager.kt`). Needs `READ_PHONE_STATE`, `READ_CALL_LOG`, `SEND_SMS`, which Google Play restricts. It cannot sit inside the ERP or the PWA field app.

**2. What is worth taking.** Only the product idea: **status presets** and the **per-number dedupe**. Do not build or ship the Android app.

**3. Adaptation.** Fold into 2.8: a staff **availability status** (AVAILABLE, IN_MEETING, DRIVING, AT_LUNCH, CUSTOM) that already maps to `VoicePresence` (AVAILABLE/BUSY/AWAY/OFFLINE) and selects the text-back wording ("Our rep is driving and will call you back"). Use it for field-sales reps' mobile numbers when calls are routed through the ERP. Per-number dedupe window configurable (default 5 min).

**4. Effort and risks.** S, folded into 2.8. No extra activation.

**5. Acceptance tests.** Changing a rep's status changes the text-back template; two misses within the window send one text.

---

### 2.10 freeswitch-master (`freeswitch-master.zip`)

**1. What it is.** The full FreeSWITCH source tree (C, 6,099 files, version `1.11.4-dev`), **MPL-1.1** (file-level copyleft; `LICENSE` is a Debian copyright file listing MPL-1.1 and many bundled third-party licences). Running it as an unmodified separate process is fine. Do not vendor, link or fork it. Bundled libs add other licences, so any redistribution of a built image needs a licence audit.

**2. Valuable parts (reference only).** `conf/vanilla`, `conf/minimal`, `conf/sbc` sample configs; `src/mod/applications/mod_callcenter` (queues, `callcenter.conf.xml`); `src/mod/xml_int/mod_xml_curl` (**dynamic directory/dialplan fetched from an HTTP service, i.e. the ERP**); `src/mod/event_handlers/mod_event_socket` (ESL), `mod_json_cdr`/`mod_xml_cdr` (post CDRs to the ERP), `src/mod/endpoints/mod_verto` (WebRTC), `mod_sofia` (SIP), `mod_conference`, `mod_voicemail`, `mod_avmd` (voicemail detection), `mod_blacklist`/`mod_limit`.

**3. Adaptation.** Only if the SIP-trunk path is chosen **instead of** LiveKit SIP. Then run it as a container built with the `ai-native-callcenter/freeswitch/Dockerfile` recipe (pinned v1.11.3), dialplan/directory from the ERP over `mod_xml_curl` (or generated files), CDRs posted to an ERP webhook, and a small **ESL bridge** service for control. Recommendation: **prefer LiveKit SIP** (the SFU already exists from M55; one telephony plane, one set of ports). Revisit FreeSWITCH only if a Kenyan carrier requires features LiveKit SIP lacks (for example IP-PBX registration, fax or very specific codecs).

**4. Effort and risks.** L if adopted (config, ESL bridge, HA, NAT/RTP port ranges, fail2ban, security hardening; FreeSWITCH is a frequent attack target). Activation: public IP, SIP trunk.

**5. Acceptance tests (only if adopted).** `fs_cli` health; SIP OPTIONS monitor (Kuma `sip-options`); an inbound simulated call reaches the ERP webhook and creates a `CallLog`; the ESL password and event-socket port are not reachable from outside.

---

### 2.11 freeswitch-container-master (`freeswitch-container-master.zip`)

An 19-file Dockerfile from 2016 that builds **FreeSWITCH 1.6.x** (README: 1.6.6) from `bettervoice`, with fail2ban, `sysv` init scripts and `conf/freeswitch.conf`. There is **no LICENSE file** in the zip. It is unmaintained, insecure by today's standards (end-of-life version, `--privileged` for fail2ban, exposes 5060/5080/8021), and superseded by the recipe in 2.7. **Do not use it** (not even as a reference beyond "ports to publish" and "ESL on 8021"; those are in the aicc README and Dockerfile with modern settings).

---

### 2.12 instagramautomation (`instagramautomation-main.zip`)

A weaker earlier version of 2.2 by the same author: Next.js 14, Prisma, BullMQ, one keyword automation and a DM worker. Its `LICENSE` is a **175-byte stub** ("MIT License, Copyright (c) 2026 Anish Raj, Permission is hereby granted ...") that omits the actual text, so it is not a reliable licence grant. `lib/utils/keyword-matcher.ts` is byte-identical in size (2,492 bytes) to the CampaignCue file, `rate-limiter.ts` and `dm-worker.ts` are simpler. **Use only 2.2 (MIT, full text, tests, billing/usage and tracking, a Meta review doc). Do not use this one.**

---

## 3. Cross-cutting rules for the implementation agent

1. **P0 plumbing first:** `core/provider_http.internal_client()` with `INTERNAL_SERVICE_HOSTS` allow-list, private-IP pinning, service-token header; settings and tests mirroring `provider_client` behaviour (modes live/local/off). Sidecars then use docker hostnames safely.
2. Every new table: `company_id uuid NOT NULL DEFAULT app_default_company_id()`, index, FORCE RLS policy, entry in `db/tenancy.py` classification (migration style `20261202_0088_m52_tenancy.py`); jobs wrapped in `for_each_company`.
3. Every endpoint: `require_permission` with actions registered in `module_registry.py` (view/create/edit/approve etc.); inbound webhooks use the signature helpers and are listed in the public-route allow-list.
4. Outbound HTTP to real providers only through `provider_client`; add a simulator app to `backend/tests/provider_sim/` for each new provider (Meta private reply, SMS, OCR/PDF sidecars if they speak HTTP).
5. UI strings via `tx()`; backend messages localised (EN/SW/TR); Swahili strings reviewed by a native speaker. Use OSPOS sw-KE only as a glossary, never copied.
6. Seeds and fixtures: POVU SKUs only; synthetic phone numbers and PINs; no real accounts.
7. Vendoring policy: only pdfme and LiveKit Agents come as pinned packages (pip/npm, hash-pinned lockfiles) with entries in `docs/DEPENDENCIES_SBOM.md` and `THIRD_PARTY` notices; the Go, PHP, Kotlin and FreeSWITCH projects are never copied. Any ported text from MIT/Apache projects keeps its licence header and attribution.
8. Disk hygiene: tests and sidecars delete containers (`-v`), images, temp PDFs/images when done. Tests run only at the milestone gate.
9. Activation-only items (real accounts/hardware), to list in the commissioning register: Meta App Review, SMS sender ID and provider keys, SIP trunk and DID, public host for LiveKit/SIP, GPU for PaddleOCR-VL, receipt printer/cash drawer/scanner, Daraja and KRA eTIMS credentials.

---

## 4. Proposed task breakdown: new milestone **M56 — Open-source reuse batch** (does not touch M53–M55 tasks; the voice tasks depend on M55.S01.T001 for the shared LiveKit server, but can be built and tested against a local `livekit-server --dev` and fake providers beforehand)

| ID | Title | Scope | Depends on |
|---|---|---|---|
| M56.S00.T001 | Internal service client + sidecar conventions | `internal_client()` (allow-list, private-IP pin, service token), settings, tests, docs; SBOM/NOTICE entries for all adopted packages | none |
| M56.S01.T001 | Document templates + pdfme render sidecar | `document_templates` table/RLS/RBAC, two-person approval, Node `pdf-render` container with `@pdfme/generator` + Noto fonts, `document_render_service` mappers for SALES_INVOICE, DELIVERY_NOTE, POS_RECEIPT; EN/SW/TR; eTIMS QR input | S00.T001 |
| M56.S01.T002 | Template designer UI + remaining doc types | `/dashboard/settings/document-templates` with `@pdfme/ui` (React 18 compatibility check / isolated route), preview, PO, GRN, payslip, GS1 lot label templates; fallback to existing print pages | S01.T001 |
| M56.S02.T001 | POS completion (returns, hold/resume, split tender, discounts) | clean-room features from OSPOS behaviours: `sale_type`/`original_sale_id`, HELD status, `pos_payments`, fixed discounts + override permission, M-Pesa STK tender, GL reversal reuse, barcode/GS1 scan path, shortcut keys; `tx()` | S01.T001 (receipt) optional |
| M56.S02.T002 | POS cash-up, X/Z reports, receipt printing and eTIMS | per-tender expected vs counted, cash drops/paid-outs, variance approval, server-side recompute, 80 mm receipt via pdfme, ESC/POS/browser print, eTIMS receipt hook | S02.T001, S01.T001 |
| M56.S03.T001 | OCR engine abstraction + real receipt/invoice OCR | `ocr_engine.py` (rapidocr / paddle onnxruntime PP-OCRv6 / http), replace `receipt_ocr.py` stub, LLM field extraction grounded on OCR text, draft-only review flow into `invoice_match`/expenses; optional PP-StructureV3 sidecar profile | S00.T001 |
| M56.S04.T001 | Instagram/Facebook comment-to-DM automation | `social_automation_service` (keyword engine port, private reply via `provider_client`, dedupe, 7-day rule, hourly cap, token refresh hook), tables, approvals, UI tab, provider_sim route, tracked links, CRM lead capture | none |
| M56.S04.T002 | Missed-call text-back + availability status | generic `sms_sender.send_text` (Twilio + Africa's Talking), text-back in `contact_center_service`, status presets, dedupe window, opt-out, timeline entry, sims | none |
| M56.S05.T001 | Monitoring sidecar | compose profile with pinned Uptime Kuma 2, seed monitor list (ready/health/metrics/job-heartbeats/Postgres/Redis/SIP OPTIONS/Synapse/LiveKit when present), `GET /api/v1/ops/job-heartbeats`, alert routes (Matrix/Web Push/email), runbook | S00.T001 (optional) |
| M56.S06.T001 | Voice AI agent worker (LiveKit Agents sidecar) | isolated `voice-agent/` project, thin shell over `service_agent.respond`, internal endpoints, `CallLog`/consent/retention integration, warm transfer to existing queue, scripted fake provider tests, STT/TTS adapter interfaces | S00.T001; M55.S01.T001 for the real SFU/SIP (fakes before) |
| M56.S06.T002 | Voice flows + outbound AI campaigns | JSON voice-flow schema/loader (strict fields), POVU seed flows (collections, lead qualification, field-visit booking), campaign/attempt/DNC tables and dialer rules (calling hours EAT, write-ahead, idempotent attempts), AMD handling, scenario simulator | S06.T001 |
| M56.S07.T001 | Consolidated M56 gate | one frozen full DB run, Playwright click-through of designer, POS (sale, return, cash-up, receipt), OCR review, comment-to-DM sim, text-back sim, Kuma compose lint, voice-agent fake session, licence/SBOM review, independent review, exact SHA, `TASKS.md` update | all above |

Notes for sequencing and honesty: S01, S02, S03, S04 and S05 are independent and can run in parallel after S00. S06 is the only milestone-coupled work. Label every simulator-only result as such in `TASKS.md`; no claim of live Meta, carrier, KRA or M-Pesa operation without real accounts.

## 5. Explicit "do not reuse" summary

- **freeswitch-container-master**: obsolete, unlicensed.
- **instagramautomation**: superseded duplicate, truncated licence.
- **ai-native-callcenter (as a product)**: overlaps the ERP contact centre and M53–M55; EN/ZH only; Go. Designs and seed flows only.
- **opensourcepos code, views and language files**: licence footer clause and PHP; clean-room behaviours only.
- **missed-call-textback**: no licence; idea only.
- **auto-reply-calls**: Android on-device SMS; idea only.
- **freeswitch-master**: no vendoring; optional container only if LiveKit SIP is rejected.
- **PaddleOCR PP-ChatOCRv4 and the hosted-API SDKs**: ERNIE-bound or Baidu-cloud; use the ERP's own LLM instead.