# Running the persona matrix against a local stack (M52.S02.T002)

Everything below is local and disposable. Never point it at localhost:5432 (dev DB) or the dev Redis (6379).
Ports used in the proof run: backend **8262** (8252 was already taken by another agent's uvicorn; any free port works), frontend **3252**, Redis **46380**, Postgres container `m49-gate-pg` on 25432.

## 1. Database (one-off; the proof DB `m52_walk` was left in place)

```bash
docker exec m49-gate-pg createdb -U postgres -T m51_tmpl m52_walk
cd backend
export DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:25432/m52_walk"
alembic upgrade head                      # m51_tmpl is at 0081; head had 0086 on 2026-11-27
export M52_PERSONA_PASSWORD='<choose a 10+ char synthetic password>'   # same value in every shell below
export M52_PERSONA_TOTP_SEED='<base32 secret, at least 112 bits, e.g. 32 base32 chars>'  # used by owner, admin and finance roles
cd .. && cd backend && python scripts/seed_personas.py && cd ..   # idempotent; RUN IT FROM backend/: the seed signs the media URL with SECRET_KEY, and the repo-root .env (read only when cwd is the root) holds a different key than the server started in backend/
```

Re-seed whenever you change the password or TOTP seed (it re-applies both). Re-generate the matrix after any permission,
nav or tab change: `PYTHONIOENCODING=utf-8 python backend/scripts/persona_matrix.py` (this also rewrites
`frontend/src/lib/routeGuards.generated.ts` and resets the cell statuses in `matrix.json`; the per-cell results live in `results/`).

## 2. Services

```bash
docker run -d --name m52walk-redis -p 127.0.0.1:46380:6379 redis:7-alpine

cd backend
export REDIS_URL="redis://127.0.0.1:46380/0" PROVIDER_EGRESS=local \
       BACKEND_CORS_ORIGINS='["http://localhost:3252","http://127.0.0.1:3252"]'
TRUSTED_PROXIES=127.0.0.1/32 python -m uvicorn app.main:app --port 8262 --host 127.0.0.1 &   # TRUSTED_PROXIES lets the public flows use one fake client address each (per-IP limits)

cd ../frontend
NEXT_DIST_DIR=.next-m52walk NEXT_PUBLIC_API_URL=http://localhost:8262 npx next dev --port 3252 &
```

Notes
- `BACKEND_CORS_ORIGINS` must contain the frontend origin or every login is refused ("Cross-site state-changing request blocked").
- On Windows two processes can bind the same port without an error; check `netstat -ano | grep :8262` shows one listener.
- `next dev` compiles each page on first visit (10-30 s). The first pass over a persona is slow; later passes are fast. A production build
  (`NEXT_DIST_DIR=.next-m52walk npx next build && npx next start --port 3252`) is much faster for a full run.
- `next dev` edits `frontend/tsconfig.json` (adds the dist dir to `include`): revert it with `git checkout -p frontend/tsconfig.json` or edit the two lines out.

## 3. Driver

```bash
cd frontend
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262
node e2e/persona-matrix.mjs --persona sales_manager,portal_customer_buyer --locale en,sw --viewport desktop,mobile --workers 3
```

| Flag | Meaning |
|---|---|
| `--persona` | `all`, staff role names (`sales_manager`), persona ids (`S.sales_manager`, `M52.S02.T045.P19`) or external keys (`portal_customer_buyer`) |
| `--locale`, `--viewport` | subsets of `en,sw,tr` and `desktop,mobile` (desktop 1280x800, phone 390x844 touch; emulation only, no physical device) |
| `--workers N` | parallel (persona x locale x viewport) jobs, one browser context each |
| `--screen text` | only rows whose id contains the text; `--limit N` caps rows per job (smoke runs) |
| `--retry` / `--force` | redo FAIL/BLOCKED cells / redo everything. Default: resume, skipping every cell already recorded |
| `--no-sweep`, `--no-shots` | skip the safe button sweep / the JPEG screenshots |
| `--merge-matrix` | copy the statuses into `matrix.json` cells (otherwise `results/` is the only record) |

Output: `results/<persona>.json` (every cell: status, reason, ms, screenshot path, sweep log), `results/shots/<persona>/<locale>-<viewport>/<screen>.jpg`
(JPEG quality 50, 1280 px wide at most), `results/_last_run.json`.

What is automated (statuses: PASS, FAIL, BLOCKED, ACTION_VISIBLE_ONLY):
- **Routes and tabs**: ALLOW rows open the route/tab (no error boundary, no 401/403/5xx from the API, no uncaught page error, non-empty main), then a button sweep in which every non-GET API call is aborted. DENY rows must redirect, show access-denied, or lack the tab button.
- **Dynamic `[id]` routes**: the id is taken from the parent list (links, or the first `id` in the list's API response) and cached in `results/_ids.json`; DENY rows use a fixed fake id (the guard refuses before any fetch). A route whose parent list is empty is BLOCKED with that reason (seed a record to cover it).
- **Action rows**: the guard's label (English key) is translated with `staff_ui.json` for the cell's locale. ALLOW: the control must be visible and enabled; it is clicked unless its label is destructive/external, and PASS means a dialog/form opened (closed with Cancel/Escape, never submitted). Visible but no dialog, or a destructive label = `ACTION_VISIBLE_ONLY`. DENY: must be hidden/disabled, and only counts when an ALLOW run already saw the same label (`results/_actions_seen.json`), otherwise BLOCKED. Rows with no label in source, or a runtime permission expression, are BLOCKED.
- **Global rows**: login, 2FA challenge, home, menu (the real sidebar against the matrix), locale-switch persistence (switch, reload, storage and html lang), sign-out (back to login, protected route refused, back button shows no data), offline/reconnect for field personas (`context.setOffline`; the app has no client-side action queue on the field page, so the behaviour is recorded: page keeps rendering, banner present or not, page recovers online).
- **Partner portals**: tabs by position, cross-realm denial, foreign-record API probes. Order/claim action rows are not automated.
- **Public/token personas**: anonymous contexts. Static routes load clean; `<bad token>` probes must give a not-found/invalid state without 5xx or page errors; token routes use `results/_tokens.json`, written by `seed_personas.py` (`/kb/[slug]`, `/nps/[token]`; the NPS link is single-use, so re-run the seed before each full run). Booking, lead form, CMS site, signed media, chat message and Mailpit e-mail verification are not seeded: BLOCKED with the reason.
- **Token personas**: `api_client_pat` mints an `mcp.read` PAT through the API, calls `/api/v1/mcp`, and checks the general API refuses it; `addin_user` mints `crm.addin` and calls `/crm-addin/whoami`. SSO, impersonation and company-member rows need a second user or an IdP simulator: BLOCKED.
- **Field/ESS shell**: tab count/order by capability, stop modes open and, for ALLOW rows, SUBMIT: check in (GPS), order, collect, M-Pesa STK, trip start, proof of delivery (drawn signature), collection record, each read back through the field API (the context is granted a geolocation). Van stock stays BLOCKED (its flow is on /dashboard/van-sales). Older text: (need data and a submit).
Not automated: locale text correctness and visual clipping (look at the JPEGs).

## 3b. Fixtures, flows, full gate run

`seed_personas.py` now also creates (idempotent; ids/tokens written to `results/_ids.json` and `results/_tokens.json`, which the driver prefers over list discovery): an AdvancedBOM, a document, an NPD project, a draft payroll run, a campaign, promotion, segment, influencer, trade/brand spend, visit, social activity, ad record and a recipe, plus the public fixtures: a published KB article, an NPS link, 8 single-use CSAT survey links, a lead form (with consent text), a booking page, a published CMS site and page, and an approved CLEAN media object with a signed URL. Persona e-mails are `<key>@povu-demo.example.com`: `@povu-demo.test` is a reserved name that pydantic's `EmailStr` refuses in API responses, so the users and suppliers lists answered 500.

```bash
cd frontend
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 M52_PERSONA_PASSWORD=... M52_PERSONA_TOTP_SEED=... DATABASE_URL=postgresql://postgres:***@127.0.0.1:25432/m52_walk
(cd ../backend && python scripts/seed_personas.py)            # fresh survey/NPS links
node e2e/persona-matrix.mjs --flows --locale en,sw,tr --viewport desktop,mobile      # public flows -> results/_flows.json
node e2e/persona-matrix.mjs --persona owner,admin,ceo,coo,cto,data_manager --locale en,sw,tr --viewport desktop,mobile --workers 4 --merge-matrix
node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --merge-matrix     # resumable; add --retry after fixes
```

`--flows` runs, per locale x viewport and with real pages and endpoints: the public CMS page, lead-form submit, booking (slot, confirm, then its manage link), survey answer (single use: a second answer is refused), public chat (session + message), signed media URL (tampered token 404), visitor e-mail verification (request, code read from the local `m51_visitor_mail_outbox` through `backend/scripts/m52_outbox_code.py`, wrong code, right code, replay), and SAML (BLOCKED: the fixture IdPs in `tests/provider_sim` are in-process ASGI simulators that only work through `provider_http.set_test_transport`). Run the owner first so DENY action rows have an ALLOW sighting (`results/_actions_seen.json`).

Timing, measured here (sales_manager, 100 `nav:` rows, tr, desktop, 1 worker, warm servers, backend and Postgres local): `next dev` 298 s, `next build` + `next start` 274 s (258 s with the idle wait capped at 2.5 s). `next build` itself took 101 s. So production mode is only about 10% faster per row: the time is in the driver (route load, 6-button sweep, screenshot, login), not in compiling. About 2.6 s per row per worker; with 4 workers sharing one machine it degraded to about 4.7 s per row per worker on dev. The full matrix is about 60,000 cells: at 2.6 s and 6 workers that is **about 7 hours if workers scale linearly, 10-12 hours if they contend as they did on dev**. To cut it: run `--no-sweep` for sw and tr (the sweep is the largest cost and is language independent), keep the sweep for en, and shard personas across two machines.

## 3c. SAML, company members, link fixtures

- **SAML**: no test routes were added to the app. Start the M50 simulator IdP on its own port before seeding: `cd backend && python -m uvicorn tests.provider_sim.saml_idp_m50_app:app --port 9440`. It makes a new key at every start, so re-run `seed_personas.py` after restarting it (the seed copies its entity id and certificate into the SAML config). The backend needs `PUBLIC_API_URL=http://localhost:8262 PUBLIC_APP_URL=http://localhost:3252` (SP entity id and ACS URL derive from them; run the seed with the same variables). The SP never calls the IdP: the browser is redirected to the IdP, which posts a signed assertion to `/api/v1/sso/saml/acs`. The simulator holds one global "who to sign in" state, so run SSO flows one at a time.
- **SSO rows**: `sso_user` (CRM manager, non-privileged) signs in; a finance e-mail is refused ("Privileged accounts sign in with password and authenticator app"), leaves no session, and the same account signs in with password + TOTP. Not covered: enforced SSO (`deny:password_when_enforced`), because turning enforcement on would lock out every password persona.
- **Company members**: three personas hold identical rights (`company.view/edit/manage`), differ only in membership role (ADMIN, USER, VIEWER) of company POVU-KE; company POVU-TZ has no members. `company.py` now checks the membership role (it used to store it and never look at it): VIEWER reads only, USER writes, only ADMIN manages access.
- **Link fixtures** created by the seed: quote link (`/d`, `/docs`), shared deal plan (`/plan`), invoice with payment link (`/pay`), landing page (`/lp`), business card (`/kartvizit`), pack QR anchor (`/verify`). `/v/[token]` is the one-to-one video message link (a `sales_video_messages` row is seeded; the media file itself is not needed to load the page); `--flows` drives `/d` (e-mail code + accept), `/docs`, `/pay` (M-Pesa simulator) and `/v`.
- **Test ids**: 22 `data-testid="m52-<permission>"` attributes were added to controls that gate on a permission flag (inventory, CRM, quality, HR and others). The matrix uses them as action hints. The guards that remain unlabeled in MATRIX.md are data-fetch gates (`enabled:`), permission-hook properties, or flags that gate several elements.

## 4. Tear down

```bash
docker rm -f m52walk-redis
# stop uvicorn and next dev/start; rm -rf frontend/.next-m52walk frontend/.next-m52prod
# the DB: docker exec m49-gate-pg dropdb -U postgres m52_walk   (kept after the proof run so the gate can reuse it)
```

## Social, advertising and audience acceptance (M52.S02.T046)

Matrix: `SOCIAL_ADS_MATRIX.md/.json` (built by `backend/scripts/m52_social_ads_matrix.py`; `--merge` copies `results/social_ads/*.json` in, a targeted re-run of one network replaces broad runs). Driver: `frontend/e2e/social-ads-matrix.mjs`
(`--domain social|ads|audience|studio|ads-tier`, `--network a,b`, `--format x,y`, `--locale en,tr,sw` (default), `--viewport desktop|mobile`, `--no-ops`, `--ops-only`, `--caps-only`, `--no-reset`).
Simulators and a backend wired to them: `backend/scripts/m52_walk_sims.py` (`sims` on 8765, `https-media` on 8766 TLS, `backend social|ads|audience`; the backend needs `SSL_CERT_FILE=<%TEMP%/m52_sim_cert/cert.pem>` and, for LinkedIn Development tier, `M52_LINKEDIN_TIER=development`).
Run serially per combination (the ads and social simulators have shared one-shot fault queues). Persona users need a `user_company_access` row once two companies exist (deps.py now refuses otherwise).
Also: `--domain audience|studio|ads-tier|dmm`, `--mod-only` (comment moderation on comments seeded through the simulator control endpoint), `--caps-only`.
`--domain audience` builds its people through the real endpoints (CRM contact + SUBSCRIBED consent + a retail customer with the same e-mail, because audiences are built from customers) and needs backend phase `audience`.
`--domain ads-tier` needs the backend started with `M52_LINKEDIN_TIER=development`.
Schema: the tenancy migration (alembic 20261202_0088, M52.S01.T017) must be applied to the walk database (`alembic upgrade head` with DATABASE_URL pointing at it); without it every CRM write answers 500 ("column company_id does not exist"). T046 ran it on a throw-away clone `m52_walk2` so `m52_walk` stays as it was.
The one remaining BLOCKED cell group is TikTok metrics on private posts, by design (a SELF_ONLY TikTok post has no public id, so the UI offers no metrics read).

## 5. T047 closure: the exact full gate (one frozen SHA, one disposable stack)

Everything below is local and uses the simulators. Use a **production build** for the gate (`next dev` logs React warnings with console.error, which the strict driver counts as FAIL). Never point it at the dev DB/Redis.

```bash
# 0. regenerate the matrix after the testid / DATA_GATES / FEATURE_MANUAL_MAP changes (rewrites matrix.json, MATRIX.md, routeGuards.generated.ts; results/ is untouched)
PYTHONIOENCODING=utf-8 python backend/scripts/persona_matrix.py
# 1. install the pinned axe dependency (frontend/package.json: @axe-core/playwright 4.10.2) and refresh the lockfile
cd frontend && npm install && npx playwright install chromium
# 2. stack (section 1-2 above) on the frozen SHA; build once
NEXT_DIST_DIR=.next-m52prod NEXT_PUBLIC_API_URL=http://localhost:8262 npx next build && NEXT_DIST_DIR=.next-m52prod npx next start --port 3252 &
# 3. seed (fresh survey/NPS/quote/payment/video links every run; also trips with a stop, partner invoices/POs, POVU products, mcp_client login)
(cd ../backend && python scripts/seed_personas.py)
export E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 M52_PERSONA_PASSWORD=... M52_PERSONA_TOTP_SEED=... DATABASE_URL=postgresql://postgres:***@127.0.0.1:25432/m52_walk M52_REDIS_CONTAINER=m52walk-redis
# 4. public/token flows first (cms, lead form, booking, survey, chat, media, visitor e-mail, SAML, /d sign, /docs, /pay M-Pesa, /v video)
node e2e/persona-matrix.mjs --flows --locale en,sw,tr --viewport desktop,mobile
# 5. the persona matrix, owner first, ALL three locales WITH the action sweep (no --no-sweep), 390 px phone; strict: any non-2xx XHR or console error is FAIL
node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --merge-matrix
node e2e/persona-matrix.mjs --persona all --locale en,sw,tr --viewport desktop,mobile --workers 6 --retry --merge-matrix   # after fixes: redoes FAIL/BLOCKED only
# 6. coverage join: applicable cells without a result must be 0, orphaned keys must be 0 (writes gate/actions/COVERAGE_AUDIT.json)
node e2e/persona-matrix.mjs --audit --prune
node e2e/persona-matrix.mjs --audit
# 7. every W action of every rubric category, submitted through the UI and read back through the API (desktop 1440x900 + phone 390x844, en/sw/tr)
node e2e/persona-matrix.mjs --actions --locale en,sw,tr --viewport desktop,mobile --workers 3      # -> gate/actions/<category>.json, ACTIONS_SUMMARY.json, shots/ (git-ignored)
node e2e/persona-matrix.mjs --actions --flow CRM-1,SV-1 --locale en --viewport desktop            # a subset while fixing
# 8. accessibility: axe (WCAG 2 A/AA, serious+critical) + a contrast check on the primary screen of each action, desktop and phone
node e2e/persona-matrix.mjs --a11y --locale en --viewport desktop,mobile --workers 3              # -> gate/a11y/a11y_<category>.json, A11Y_SUMMARY.json  (pass = 0 serious/critical)
# 9. 390 px layout sweep over every dashboard page (scrollWidth <= innerWidth, every button inside the viewport, inputs >= 16 px)
node e2e/persona-matrix.mjs --layout                                                              # -> gate/layout/LAYOUT_390.json  (pass = offending_pages 0)
# 10. provider-simulator domains (backend restarted per phase, see the section above; sw is now in the default locales)
node e2e/social-ads-matrix.mjs --domain social   --viewport desktop,mobile      # backend phase: social
node e2e/social-ads-matrix.mjs --domain ads      --viewport desktop,mobile      # backend phase: ads
node e2e/social-ads-matrix.mjs --domain ads-formats --viewport desktop,mobile
node e2e/social-ads-matrix.mjs --domain audience --viewport desktop,mobile      # backend phase: audience
node e2e/social-ads-matrix.mjs --domain studio --viewport desktop,mobile
node e2e/social-ads-matrix.mjs --domain ads-tier --viewport desktop,mobile      # M52_LINKEDIN_TIER=development
node e2e/persona-matrix.mjs --actions --flow AD,AU,SO --viewport desktop         # re-reads results/social_ads into ACTIONS_SUMMARY.delegated_results
```

How the new modes decide:
- **Strict failure** (all modes): every response >= 400 from the app or API origin (404 and non-`/api/v1` paths included), every failed request except navigation cancels, every uncaught error and every `console.error` is FAIL. Exceptions: (a) a row whitelists an intended 4xx in `personas/allow4xx.json` (`{ "<row id regex>": ["^404 GET /path"] }`) or in the flow's `allow` list; whitelisted lines are copied into the cell as `whitelisted_4xx`; (b) `401 GET /api/v1/auth/me|refresh` (the token-refresh handshake, and the staff-session probe on partner pages) is recorded as `tolerated`, not failed.
- **DENY by testid**: a `testid:m52-<permission>` hint passes when the screen rendered and the element is absent; the id exists in source on a control gated by exactly that permission (`persona_matrix.py` only emits it when the attribute is in the file). Label hints still need an ALLOW sighting (owner runs first). Guards that gate only a data fetch carry `controls[].probe`: the driver GETs the endpoint (2xx with the right, 401/403 without). Rows whose flag ORs several rights (`GATE_GROUPS`) are NOT_APPLICABLE for a persona that holds a sibling right.
- **Label not found**: the driver opens the first list row, the first collapsed panel and each tab (reads only) before it records BLOCKED; the seed adds the records those screens need.
- **`--actions`**: a flow is a list of steps in `frontend/e2e/m52-actions.mjs` (`FLOWS`). It opens the screen, fills the form with synthetic POVU data, clicks the real submit, waits for the write, then reads the state back by GET (`readback`) or an explicit `api` step. A cell holds the click log, the write requests, the whitelisted 4xx, before/after JPEGs and the readback. Statuses: PASS, FAIL, BLOCKED (with the reason), NOT_SCRIPTED (no flow, with the reason), DELEGATED (driven by `social-ads-matrix.mjs`).
- **Unrun by design**: the flows were written against the page sources without a live run (the stack was not started when they were written); the first full run is expected to fail some steps on labels, and each such FAIL is a driver fix or a finding, never a PASS. Items that cannot be scripted are listed in `ACTIONS_SUMMARY.json` (`flows_not_scripted`): COM-1, MK-2, DI-1..DI-4, FI-2 card/Flutterwave, LM-3 install/push/camera (headless Chromium cannot install a PWA or receive push).
