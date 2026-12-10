# M52 R23-11 - ads and social browser matrix, clean consolidated run (2026-12-10)

Driver: `frontend/e2e/social-ads-matrix.mjs` (real UI, Playwright, local provider simulators on :8765 / TLS media :8766, synthetic POVU data only).
Stack: own backend :8263 (phase ads / social / audience, `backend/scripts/m52_walk_sims.py backend <phase>`), own Next build `.next-m52ads` on :3253,
Postgres `m52_walk`, Redis `m52walk-redis`. Base SHA 81225b73 plus the working-tree driver/app fixes listed below (code commit 3a718f82; later driver
fixes are uncommitted at the coordinator's request).

Result files (`coordination/milestones/M52/personas/results/social_ads/`), every locale (en, tr, sw) x viewport (desktop, mobile):

| file | cells | PASS | FAIL | BLOCKED | SKIP |
|---|---|---|---|---|---|
| social-entrsw-desktopmobile.json | 2094 | 2094 | 0 | 0 | 0 |
| ads-entrsw-desktopmobile.json | 462 | 462 | 0 | 0 | 0 |
| ads-formats-entrsw-desktopmobile.json | 300 | 300 | 0 | 0 | 0 |
| studio-entrsw-desktopmobile.json | 42 | 42 | 0 | 0 | 0 |
| ads-tier-entrsw-desktopmobile.json | 6 | 6 | 0 | 0 | 0 |
| audience-entrsw-desktopmobile.json | 366 | 366 | 0 | 0 | 0 |

All 545 rows of `SOCIAL_ADS_MATRIX.json` have a result. All older partial files in that folder were superseded and deleted.
Each full run first produced a few FAIL cells; every one was a driver or app-string cause (below), fixed, and the failing cells were re-run
(logs `fix*.log`, `r_*.log`) and merged into the consolidated file. Raw logs of the full runs: `logs/socall.log`, `m_ads.log`, `m_fmt.log`,
`m_studio.log`, `m_tier.log`, `m_aud.log`.

## Root causes fixed
- App: campaign builder status messages "Paused.", "Validated.", "Submitted." were not translated (tx) - added to staff_ui.json (en/tr/sw).
- Driver: statuses/regexes matched English or Turkish only (Swahili reconcile/resume/pause/validate/hide/delete/reply/brief/creator options/conversion
  upload/Would add/Development tier note) -> now compared with the catalog string `T(...)`.
- Driver: reporting "Sync 7 days" waited on `[role=alert]` (Next route announcer, always present) so it read the status too early.
- Driver: all locales in one process shared one card name (`tagBase`), so a later locale operated on the previous locale's card; names are per locale now.
- Driver: approver pages read the campaign list before it loaded; selectAccount now waits for the card the flow created; create-draft retries from a fresh page.
- Driver: TikTok inbox posts end in EXPORTED ("delivered as a draft"), accepted as the final state; moderation cells (reply/hide/delete) now run inside the
  normal run instead of being BLOCKED; parallel runs share the simulator (`simReset`), so social runs sequentially.
- Audience: lookalike cells updated for the new UI (LinkedIn "Platform predictive audience", TikTok size/seed controls); walk audience phase lowers the
  seed minimums (simulator only, `m52_walk_sims.py`); audience fixtures use a unique `M52_AUD_RUN` per run so no earlier sync state leaks into previews.
- Format objects: `ads-formats` create cells now read the stored draft back from `GET /api/v1/ads/campaigns` and assert `spec.format` plus the
  format-specific fields; the submit cells assert the object the provider simulator received (Meta carousel child_attachments, video_data, Collection
  canvas link + product_set_id; Google RDA / Demand Gen carousel / Demand Gen video / PMax asset group; LinkedIn carousel / single video / Message ad
  SPONSORED_INMAILS + conversation reference; TikTok CAROUSEL_ADS image_ids + music_id, Spark AUTH_CODE post).

## Commands (secrets from the env file, not recorded)
    backend: M52_BACKEND_PORT=8263 M52_FRONTEND_ORIGIN=http://localhost:3253 python backend/scripts/m52_walk_sims.py backend <ads|social|audience>
             (ads-tier: M52_LINKEDIN_TIER=development)
    matrix:  E2E_BASE_URL=http://localhost:3253 E2E_API_URL=http://localhost:8263 node e2e/social-ads-matrix.mjs --domain <social|ads|ads-formats|studio|ads-tier|audience> --locale en,tr,sw --viewport desktop,mobile
