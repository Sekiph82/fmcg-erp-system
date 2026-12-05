# Dependencies, SBOM and licensing

Status: M52.S01.T010, reviewed 2026-11-27. Machine-readable outputs are in `coordination/milestones/M52/sbom/`. Static review only: no image was built and no database was touched.

## Outputs

| File | What it is | How it was made |
|---|---|---|
| `frontend.cdx.json` | CycloneDX SBOM of the 72 production npm packages | `npm sbom --sbom-format cyclonedx --omit=dev` (npm 11) in `frontend/` |
| `backend.cdx.json` | CycloneDX SBOM of the 116 resolved Python packages | `cyclonedx-py requirements` (cyclonedx-bom in a throwaway venv, deleted) over `python-resolved-pins.txt` |
| `python-resolved-pins.txt` | Exact versions `pip` resolves from `backend/requirements.txt` today | `pip install --dry-run --ignore-installed --report` (nothing installed) |
| `python-resolved-licenses.json`, `node-licenses.json` | Licence per package | pip report metadata; SBOM plus `node_modules/*/package.json` |
| `osv-python-resolved.json` | Python vulnerability result | OSV batch API (`api.osv.dev`) on the resolved set |
| `npm-audit.json` | `npm audit --omit=dev` | npm registry advisory service |

`pip-audit` (present in the local venv) never finished here (it hung on the network step for more than 20 minutes), so OSV, the same database pip-audit uses, was queried directly.

## Inventory

**Python** (`backend/requirements.txt`, Python 3.12). 38 direct requirements, 116 resolved packages. All are lower-bound ranges (`>=`) except the exact pins `httpx==0.27.0`, `graphql-core`, `paho-mqtt==2.1.0` and the M50 set (`python3-saml`, `xmlsec`, `lxml`, `isodate`, `pyarrow`, `rapidocr`, `onnxruntime`, `opencv-python-headless`). Builds are therefore **not reproducible**: there is no lock file or constraints file. `python-resolved-pins.txt` is a snapshot to start one from. New in M50: SAML (`python3-saml`, `xmlsec`, `lxml`), Parquet (`pyarrow`), OCR (`rapidocr`, `onnxruntime`, `opencv-python-headless`); M51 optional `piper-tts` (`requirements-media.txt`, not installed by default). AI provider SDKs: `anthropic`, `openai`, `google-generativeai`.

**Node** (`frontend/package.json` + `package-lock.json`, lockfile committed). Runtime: `next` 16.4.6, `react` 18, `@tanstack/react-query`, `axios`, `recharts`, `barcode-detector`, `clsx`, `tailwind-merge`. Dev: eslint 9, typescript 5, tailwind 3, playwright, marked. `overrides` pin `follow-redirects` and `minimatch`.

**Docker / system**

| Item | Where | Note |
|---|---|---|
| `python:3.12-slim` | `backend/Dockerfile*` | floating tag, no digest |
| `node:20-alpine` | `frontend/Dockerfile*` | floating tag; **Node 20 reached end of life in April 2026**: move to an active LTS (22 or 24) after a build and e2e check |
| `postgres:16-alpine`, `redis:7-alpine`, `caddy:2.8-alpine` (LAN overlay), `clamav/clamav:stable` (prod only) | compose files | floating tags |
| apt: `gcc`, `libpq-dev` | backend Dockerfiles | the only system packages installed |
| `ffmpeg`, `espeak-ng` | **not installed** | `m51_media_tools.py` and `tts_adapter.py` expect them (or `M51_FFMPEG_PATH`, `imageio_ffmpeg`). The comment in `requirements-media.txt` claiming the image provides them was wrong and has been corrected. |
| `pip>=26.2` | `Dockerfile.prod` | prod image upgrades pip; dev images do not |

## Vulnerabilities

- **npm, production and dev:** `npm audit` reports 0 vulnerabilities.
- **Python, fresh install of `requirements.txt` (what a Docker build gets):** 116 packages, one with advisories: `graphql-core==3.2.6`, two HIGH denial-of-service advisories (GHSA-r77w-qph3-7vf8 parser `max_tokens` bypass, GHSA-vj8h-fx38-h3vc quadratic validation). **Fixed:** pin bumped to `graphql-core==3.2.12`. `tests/test_graphql_api.py` passes (4 passed) with 3.2.12 loaded; the DB-backed `test_m17_s02_t005_graphql_db.py` was not run (needs a disposable database, gate task).
- **Local developer venv (`backend/venv`) is stale and vulnerable.** It holds `fastapi 0.111.0`, `starlette 0.37.2`, `python-multipart 0.0.9`, `cryptography 46.0.7`, `pillow 12.2.0`, `python-jose 3.3.0` (not in `requirements.txt` any more), `urllib3 2.6.3` and others, with dozens of OSV advisories (for example python-jose and Pillow CRITICAL). This does not affect the Docker image, but local test runs use these versions. Recreate the venv from `requirements.txt` (for example `python -m venv venv && pip install -r requirements.txt`) before the milestone gate; the coordinator owns that step.
- Not scanned: OS packages and base images (no image build, no Trivy/Grype available), and transitive npm packages that `npm audit` does not know.

## Licences

Python (116 packages): MIT, BSD, Apache-2.0, ISC, PSF and similar permissive licences dominate. No GPL, AGPL or SSPL in the resolved runtime set. Notes:

| Package | Licence | Note |
|---|---|---|
| `certifi`, `tqdm` | MPL-2.0 | file-level copyleft, used unmodified, acceptable |
| `paho-mqtt` | EPL-2.0 / EDL-1.0 (metadata only says "OSI Approved") | permissive for our use |
| `qrcode` | BSD (metadata shows "Other/Proprietary") | metadata quirk |
| `pillow` | MIT-CMU | fine |

Node (72 production packages): MIT 53, ISC 11, Apache-2.0 3, plus BSD-3-Clause, 0BSD, CC0 and MIT combinations. `@img/sharp-win32-x64` (Apache-2.0 AND LGPL-3.0-or-later, bundles libvips) is an optional prebuilt image binary of `next`; it is dynamically loaded, unmodified and platform specific. Acceptable under LGPL, keep it as a separate binary and do not patch it.

**Copyleft outside the Python/Node trees (runtime-process only, never linked into the app):**

- `piper-tts` 1.3.0 (`requirements-media.txt`): GPL-3.0-or-later. Optional, not installed by default, run through `PIPER_PYTHON` as a separate process; the app only calls it over a pipe. Voice models carry their own licences (check each card before commercial use).
- `espeak-ng`: GPL-3.0, system binary, called as a separate process, currently not in the image.
- `ffmpeg`: LGPL/GPL depending on the build, called as a separate process, currently not in the image.
- Adding any of these to the image means shipping GPL binaries: an owner licensing decision, not done here.

No paid or unauthorised licence was found in the dependency set. AI providers (Anthropic, OpenAI, Google) are services with keys held by the owner; none is activated.

## M56 open-source reuse register (NOTICE)

Packages and images adopted by M56 (plan: `coordination/milestones/M56/REUSE_PLAN.md`). Each row is installed only by its own task, which pins the
exact version, adds it to the SBOM outputs above and keeps the upstream licence text and attribution next to the service that uses it.

| Component | Licence | Used by | How it is taken | Status |
|---|---|---|---|---|
| `@pdfme/common`, `@pdfme/schemas`, `@pdfme/generator` (pdfme) | MIT | M56.S01.T001 `pdf-render` sidecar | published npm packages 6.2.8, exact pins + `services/pdf-render/package-lock.json`; no source vendored | installed (sidecar only) |
| `@pdfme/ui` (pdfme) | MIT | M56.S01.T002 template designer | published npm package 6.2.8, exact pin in `frontend/package.json` + lock | installed (frontend) |
| LiveKit Agents (`livekit-agents`) | Apache-2.0 | M56.S06.T001 voice agent worker | `livekit-agents==1.8.10`, `livekit-plugins-silero==1.8.10`, `livekit-plugins-google==1.8.10` pinned in `voice-agent/pyproject.toml` (own venv, never in backend); `voice-agent/povu_voice/erp_llm.py` ports the stream structure of `tests/fake_llm.py` with the Apache header kept, see `voice-agent/NOTICE` | separate project; tests run in its own venv, no LiveKit server deployed |
| AI Native Call Center (ai-native-callcenter-main.zip, Copyright 2026 Rason Yang) | Apache-2.0 | M56.S06.T002 voice flows and outbound AI campaigns | designs only, no code copied: flow DSL (`docs/flow-authoring.md`, `internal/flow/spec.go`, `predicate.go`), seed flows (`internal/seed/flows/`), campaign/dialer/dayrange rules and flowsim re-expressed in Python in `backend/app/services/voice_flow.py`, `voice_campaign_service.py` and `app/voice_flows/*.json`; attribution headers in those files | Go product, FreeSWITCH recipe and `mod_audio_stream` not used or deployed |
| PaddleOCR models (ONNX exports) | Apache-2.0 | M56.S03.T001 OCR engine `paddle_onnx` (`services/ocr_engine.py`) | `paddleocr` package + PP-OCR ONNX models staged offline at `OCR_PADDLE_MODEL_DIR` with their licence and model card | activation-only, not installed; default engine is `rapidocr` (Apache-2.0, pinned in requirements.txt) |
| Uptime Kuma 2 image (`louislam/uptime-kuma`) | MIT | M56.S05.T001 monitoring sidecar | upstream image `louislam/uptime-kuma:2@sha256:d4cc60d8…279e` pinned by digest, no code copied; seed client `uptime-kuma-api` (MIT) operator venv only | compose profile `monitoring` (prod), not started in CI |
| Noto Sans fonts (`@expo-google-fonts/noto-sans` 0.4.2, Regular + Bold TTF) | OFL-1.1 (package MIT AND OFL-1.1) | M56.S01.T001 PDF glyphs (Turkish/Swahili) | npm package, pinned | installed (sidecar only) |
| `pdfjs-dist` 4.10.38, `@napi-rs/canvas` 0.1.80, `jsqr` 1.4.0 | Apache-2.0, MIT, Apache-2.0 | M56.S01.T001 sidecar tests only (read PDF text, decode the QR) | devDependencies, not in the image (`npm ci --omit=dev`) | installed (dev) |
| CampaignCue (instagram-comment-to-dm, Copyright (c) 2026 Anish Raj) | MIT | M56.S04.T001 comment-to-DM (`services/social_automation_service.py`, `tests/test_m56_social_dm_matcher.py`) | keyword matcher, private-reply error map, DM worker state machine, Lua rate limiter and merge tags ported to Python; MIT notice kept in the module docstring; no package installed | ported |

Sidecars are called only through `core/provider_http.internal_client()` (allow-list, service token, private-IP pinning; see
`docs/INTEGRATION_HARNESS.md`). opensourcepos, missed-call-textback and auto-reply-calls contribute behaviours/ideas only (clean-room); no code or
licence obligation is taken from them.

## Reproducible builds and update procedure

1. Python: generate a constraints file from a clean resolve (`pip install -r requirements.txt && pip freeze > requirements.lock`) in the Linux image and install with `pip install -c requirements.lock -r requirements.txt`; commit it. Not done here because the resolve must happen on Linux/Python 3.12 for marker-only packages.
2. Node: `npm ci` from the committed `package-lock.json`.
3. Quarterly: rerun `npm audit`, `npm sbom`, the OSV query (`osv-python-resolved.json` shows the script's output shape) and review base-image tags; pin images by digest at release time.
4. Bump one dependency group at a time with `npx tsc --noEmit`, `npm run test:i18n` and the backend test files for that area.

## Changes made

- `backend/requirements.txt`: `graphql-core` 3.2.6 -> 3.2.12.
- `backend/requirements-media.txt`: corrected the header comment about ffmpeg and espeak-ng.
- Nothing else was installed or upgraded; throwaway virtualenvs and downloads were deleted.
