# R23-12 LinkedIn and TikTok lookalike on the audience simulator

Date: 2026-12-10. Base commit when run: f22390e2 (+ the changes in this commit).

## What the current official docs say (checked 2026-12-10)
- LinkedIn: no "lookalike audience" API. The documented replacement is the Predictive Audiences API
  (https://learn.microsoft.com/en-us/linkedin/marketing/matched-audiences/predictive-audiences, view li-lms-2026-09/11):
  a parent DMP segment with sourcePlatform LINKEDIN_BUSINESS_OBJECTIVE_BASED_AUDIENCES, then
  POST /rest/dmpSegments/{parent}/businessObjectiveBasedAudiences {seeds:[urn:li:dmpSegment:{seed}], targetingFilter (geo required),
  desiredAudienceCount} -> 201 with id in x-linkedin-id; GET and DELETE on the same path. I did not find a 2024 retirement notice for
  predictive audiences; they are documented and changing in 2026. The adapter implements the predictive audience, not a fake lookalike.
  Not documented on the page: any status field, any minimum seed size (readiness comes from the parent segment's destinations[].status,
  size from recommendedAudienceCount; seed minimum 300 reuses the matched-audience minimum). Needs rw_dmp_segments.
- TikTok: POST /open_api/v1.3/dmp/custom_audience/lookalike/create/ exists
  (https://business-api.tiktok.com/portal/docs/create-a-lookalike-audience/v1.3; the page body is JS-rendered and unreadable here, so
  field names come from the official SDK https://github.com/tiktok/tiktok-business-api-sdk): advertiser_id, custom_audience_name (<=128),
  lookalike_spec {source_audience_id (>=100 members, not a lookalike), audience_size NARROW|BALANCED|BROAD, include_source, location_ids,
  mobile_os, placements}. Response data.custom_audience_id VERIFIED 2026-12-13 against the SDK's endpoint definition yml_files/dmp_custom_audience_lookalike_create.yml (repo commit f809c396, response_rule `custom_audience_id: $.rpc.output.custom_audience_id`): tiktok_sdk_lookalike_create_response_rule.txt.
- Nothing was sent to any real provider; simulator only.

## Changes
- backend/app/services/audience_sync_adapters.py: CAPS lookalike true for linkedin and tiktok; lookalike(provider, acct, name, origin_ext, spec);
  _li_predictive; LinkedIn status/delete understand "<parent>:<predictive>" ids; SEED_MIN; notes.
- backend/app/services/audience_sync_service.py, backend/app/api/v1/endpoints/audience_sync.py: per-provider lookalike spec
  (ratio | audience_size/include_source/locations | locations + desired_audience_count), per-provider seed minimum, reconcile does not
  guess a LinkedIn predictive id by name.
- backend/tests/provider_sim/audience_sync_app.py: TikTok lookalike/create/ and LinkedIn predictive create/get/delete, controls
  tiktok_lookalike_min, linkedin_seed_min, GET /_control/predictive.
- backend/tests/test_m49_s01_t011_audience_lifecycle.py: two new DB tests (test_r23_12_*) build, read back (seed id, size, status READY, spec)
  and delete a lookalike per platform; the old "refused on LinkedIn/TikTok" assertions now cover Google only.

## Commands and results
- DB: GATE_OUT_DIR=<this dir>/db_results python coordination/milestones/M48/gate/run_all_db_tests.py --template m62_tmpl --only test_m49_s01_t011
  -> PASS, 9 passed (db_results/, db_run_console.txt). First run had 2 failed: the simulator correctly refused the 4-member seed (seed minimums); fixed in the test setup.
- No-DB: pytest tests/test_m52_audience_hash_vectors.py tests/test_m49_s01_t013_review_fixes.py -> 38 passed, 13 skipped (nodb_adapters.txt).

## Open / not done
- Frontend not changed: the sync page's "Platform lookalike" button sends only ratio. TikTok works with defaults (BALANCED); LinkedIn answers 422
  until the UI sends locations (LinkedIn location URNs). The lookalike card label still reads "lookalike ratio" for non-Meta.
- Live LinkedIn/TikTok behaviour (status semantics, minimums, response ids) is simulator-checked only.

## Follow-up: frontend (audience sync page)
- frontend/src/app/dashboard/crm/audiences/sync/page.tsx: the lookalike control is now provider-specific. Meta: ratio (unchanged). TikTok: audience size
  (Narrow/Balanced/Broad), include seed members, optional location IDs, button "Platform lookalike", card label "lookalike size X". LinkedIn: target location
  URN input (default urn:li:geo:100710459 = Kenya, validated against urn:li:(geo|countryGroup|region):<id>, comma separated), desired audience count, button
  "Platform predictive audience", card label "predictive audience in <urn>, desired N". Google: button stays disabled with the reason.
- frontend/src/lib/i18n/messages/staff_ui.json: 12 new keys in en, sw, tr. tsc --noEmit clean, eslint on the page clean, i18n-report ok.
- Browser check (own build :3255, backend :8264 phase audience with simulator-sized seed minimums, own simulators :8775; marketer m52_marketing_manager,
  approver m52_cmo): ui/ui_check_log.txt + screenshots. LinkedIn: invalid "Kenya" blocked with a dialog; valid URN -> 201 draft -> approve -> Sync -> Poll READY,
  provider_size 50, id 5062:5063. TikTok: NARROW + include source + location 6252001 -> draft -> approve -> Sync -> Poll READY, provider_size 25, id 5074.
  (The first TikTok attempt timed out on a click in the driver script; the re-run passed. Both runs are in the log.)
- Note for e2e owners: the LinkedIn button is now named "Platform predictive audience", so the social-ads-matrix lookalike cell for LinkedIn must look for it.
