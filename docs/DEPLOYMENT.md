# Deployment Guide

## Quick Reference

| Task | Command |
|------|---------|
| Dev start | `docker compose up` |
| Prod start | `docker compose -f docker-compose.prod.yml up -d` |
| Run migrations | `docker exec <backend_container> alembic upgrade head` |
| Health check | `curl http://localhost:8000/live` |
| DB readiness | `curl http://localhost:8000/ready` |
| ERP audit | `python scripts/erp-health-audit.py` |

---

## Environment Files

### Required files

| File | Purpose | How to create |
|------|---------|---------------|
| `.env.development` | Dev runtime config | Copy `.env.development.example` and fill |
| `.env.production` | Prod runtime config | Copy `.env.production.example` and fill ALL secrets |

### Required production secrets (non-negotiable)

```
SECRET_KEY=<64+ char random string>        # REQUIRED — app crashes if default
WEBHOOK_SECRET_ENCRYPTION_KEY=<64+ char random string> # REQUIRED; keep stable and backed up
INITIAL_ADMIN_PASSWORD=<strong password>   # REQUIRED if SEED_INITIAL_ADMIN=true
POSTGRES_USER=<db user>
POSTGRES_PASSWORD=<strong password>
POSTGRES_DB=fmcg_erp
```

### Production must-set flags

```
ENVIRONMENT=production
AUTH_COOKIE_SECURE=true
PASSWORD_REQUIRE_SPECIAL=true
SEED_DEMO_DATA=false
```

The application validates these at startup and **refuses to start** if production guards fail.
`WEBHOOK_SECRET_ENCRYPTION_KEY` must be distinct from `SECRET_KEY`. Rotating the JWT/application key does not affect webhook ciphertext. Do not rotate the webhook encryption key until an explicit re-encryption procedure is available; losing it makes stored webhook credentials unreadable.

---

## Development Startup

```bash
# 1. Copy env file
cp .env.development.example .env.development
# Edit .env.development — no secrets required for dev

# 2. Start all services
docker compose up

# 3. Services
#   backend: http://localhost:8000
#   frontend: http://localhost:3000
#   docs:     http://localhost:8000/docs
```

Migrations run automatically via `scripts/dev_migrate.py` on backend startup.

---

## Production Startup

### Config validation (no real secrets needed)

```bash
# Validate compose config using example env file (CI-safe, no secrets)
docker compose -f docker-compose.prod.yml --env-file .env.production.example config --quiet
```

Services use `env_file: path: .env.production, required: false` — file is optional
for validation but must exist with real secrets at actual runtime.

### First-time setup (fresh/empty database)

Migration `20260517_0000` (squashed baseline) is the chain root. `alembic upgrade head`
works on a completely empty database — `prod_bootstrap.py` is no longer needed for
first deploys.

```bash
# 1. Create production env file with real secrets
cp .env.production.example .env.production
# Fill in ALL secrets — see "Required production secrets" above

# 2. Build images
docker compose -f docker-compose.prod.yml build

# 3. Start only database and redis (do NOT start backend yet)
docker compose -f docker-compose.prod.yml up -d db redis

# 4. Wait for DB to be healthy
docker compose -f docker-compose.prod.yml ps  # check db is "healthy"

# 5. Run migrations on empty DB (creates all 650+ tables via squashed baseline)
docker compose -f docker-compose.prod.yml run --rm backend alembic upgrade head

# 6. Start all services
docker compose -f docker-compose.prod.yml up -d

# 7. Verify health
curl http://localhost:8000/live    # → {"status":"ok"}
curl http://localhost:8000/ready   # → {"status":"ok","database":"connected"}
```

### Subsequent deployments

```bash
# 1. Pull/build new image
docker compose -f docker-compose.prod.yml build backend frontend

# 2. Run migrations (safe — Alembic is idempotent)
docker compose -f docker-compose.prod.yml run --rm backend alembic upgrade head

# 3. Replace running containers (zero-downtime with a load balancer)
docker compose -f docker-compose.prod.yml up -d --no-deps backend frontend
```

---

## Database Migration Procedure

Migrations use Alembic. In production, never call `create_all` directly — the only
exception is `scripts/prod_bootstrap.py` which is explicitly guarded and runs only
on a completely empty database (see First-time setup above).

```bash
# Check current revision
alembic current

# Show pending migrations
alembic history --indicate-current

# Apply all pending migrations
alembic upgrade head

# Apply one step
alembic upgrade +1

# Downgrade one step (test before production use)
alembic downgrade -1
```

**Multi-replica:** `alembic/env.py` now acquires `pg_advisory_lock(20260517)` before
running online migrations and releases it in a `finally` block. This prevents race
conditions when 2+ containers start simultaneously and each calls `alembic upgrade head`.
The lock is PostgreSQL-only; SQLite/test dialects skip it. For mature Kubernetes
deployments a dedicated migration init container is still recommended to avoid holding
a worker slot during migration.

---

## Rollback Procedure

### Code rollback

```bash
# Tag before every production deploy
git tag release-$(date +%Y%m%d-%H%M)

# Roll back to previous tag
git checkout <previous-tag>
docker compose -f docker-compose.prod.yml build backend frontend
# If schema changed, run downgrade first:
docker compose -f docker-compose.prod.yml run --rm backend alembic downgrade -1
docker compose -f docker-compose.prod.yml up -d --no-deps backend frontend
```

### Database rollback

Each Alembic migration has a `downgrade()` function.

```bash
# Downgrade to a specific revision
alembic downgrade <revision_id>

# Show revision IDs
alembic history
```

**Destructive downgrades: take a backup first.** Some downgrades drop tables and columns that hold business
data; there is no way back except a restore.

- `20261125_0073_m43_s01_crm_sales` (M43) drops all CRM sales data added in M43. This includes:
  - teams, tags, saved views, contacts, pipelines and deal plans;
  - playbooks, splits, handoffs, routing and stage-approval rules;
  - quotas, booking pages and bookings;
  - voice dialer sessions, IVR menus and call-log provider/transcript columns;
  - e-mail tracking events.
- `20261125_0074_m44_marketing` (M44) drops:
  - e-mail designs, web analytics events, consents and identities;
  - audiences, ad accounts, ad reporting and drafts;
  - social channels, posts and listening items;
  - messaging channel messages, custom channels and Slack deliveries;
  - the A/B and approval columns on campaigns.

**Archived, not dropped (M48.S01.T023):** the downgrades of `20261119_0041` (consent register, outbox), `0042`
(sequences), `0043` (segment campaigns), `20261121_0051` (document links and views), `0052` (signed quote decisions) and
`0055` (live chat) rename each table to `<table>_archived_<revision>` (then `_2`, `_3`, ... if that name is taken),
rename its indexes and drop its outgoing foreign keys. A later `alembic upgrade` creates new, empty tables; the archived
evidence stays until someone exports or deletes it by hand after review. The forward DDL of those revisions is still
built from the current models (frozen DDL was not retrofitted), so replaying them on an old schema creates the current
column set.

Before `alembic downgrade` past either revision:
1. Take a backup (see Backup and Restore below).
2. Confirm that losing that data is intended.
3. Run it in a maintenance window. A code rollback without the downgrade is usually enough, because the new
   tables are simply unused by older code.

---

## Backup and Restore

### Backup

```bash
# Full DB dump
docker exec <db_container> pg_dump -U $POSTGRES_USER $POSTGRES_DB > backup_$(date +%Y%m%d).sql

# Compressed
docker exec <db_container> pg_dump -U $POSTGRES_USER $POSTGRES_DB | gzip > backup_$(date +%Y%m%d).sql.gz
```

### Restore

```bash
# Stop backend to prevent writes during restore
docker compose -f docker-compose.prod.yml stop backend

# Restore
cat backup.sql | docker exec -i <db_container> psql -U $POSTGRES_USER $POSTGRES_DB

# Start backend
docker compose -f docker-compose.prod.yml start backend
```

### What a complete backup contains (M47.S01.T003)

A database dump alone is not a full backup.

**What to back up, all from the same moment:**
- The PostgreSQL dump.
- The `documents_data` volume (`/var/lib/fmcg-erp/documents`): uploaded documents, PoD photos, contract PDFs.
- The `media_data` volume (`/var/lib/fmcg-erp/media`): CMS video/audio, narration, posters, video messages.
- The secrets, kept separately and offline:
  - `SECRET_KEY` and `WEBHOOK_SECRET_ENCRYPTION_KEY`. Without them, encrypted columns (webhook secrets, provider tokens) cannot be decrypted after a restore. Signed links and sessions also become invalid.
  - The `.env` used by the deployment.

**Volume snapshot:**

```bash
docker run --rm -v fmcg-erp-system_documents_data:/d -v fmcg-erp-system_media_data:/m -v "$PWD":/out alpine \
  tar czf /out/files_$(date +%Y%m%d).tgz -C / d m
```

**Restore safely:** stop on the first error, and restore into an empty database:

```bash
docker exec -i <db_container> psql -v ON_ERROR_STOP=1 -U $POSTGRES_USER $POSTGRES_DB < backup.sql
```

Use `pg_dump --clean --if-exists` when the dump is meant to replace an existing database.

**Schedule:** run a nightly dump plus a files snapshot, keep 7 daily and 4 weekly copies off the host, and do a restore rehearsal every quarter.
- The rehearsal script from M01 is the tested procedure.
- Record each rehearsal under M47.S02.T009.

### Private deployment, backup and restore (M57.S03.T010)

**Topology.** The ERP runs on the company LAN (primary). FormuLab and PackLab servers reach it at `ECOSYSTEM_PUBLIC_BASE_URL`
(a LAN name, set in `.env.production`); the cloud holds only encrypted backup copies (disaster recovery), never a live database.
Everything is configured through `.env.production` (URLs, secrets, `BACKUP_ENCRYPTION_KEY`); nothing is hard-coded to a host.

**Install and update without GitHub.** On a build machine with network access, `NEXT_PUBLIC_API_URL=<site API URL>
deploy/offline/make_bundle.sh <version>` builds the images and writes `bundle-<version>/` with `images.tar` (backend, frontend,
PostgreSQL, Redis, ClamAV), the compose file, the env template, `deploy/` scripts, a CycloneDX SBOM (`sbom.cdx.json`, from
`pip list` inside the backend image and `frontend/package-lock.json`) and `SHA256SUMS`. On the site, copy the bundle (USB or LAN
share) and run `deploy/offline/install.sh`: it verifies the checksums, `docker load`s the images and starts the stack with
`--pull never --no-build` (no registry, no GitHub). The `migrate` service applies schema changes. **Update:** back up, then run
`install.sh` from the new bundle. **Rollback:** run `install.sh` from the previous bundle and, if the new release migrated the
database, restore the backup taken before the update (schema downgrades are not a production rollback path).
**Artifact registry plan:** sites with several servers may load `images.tar` into a private LAN registry (`registry:2`/Harbor)
and pull from there; release images are tagged with the version (`fmcg-erp-backend:<version>`), the bundle's `SHA256SUMS` and
SBOM are kept with each release. No public registry or GitHub access is needed at install or update time.

**Backup (tested on a disposable stack, see `coordination/milestones/M57/evidence/S03_T010_tests.txt`).**
```bash
docker compose -f docker-compose.prod.yml --profile backup run --rm backup        # step 1: dump + storage archives + SHA256SUMS
docker compose -f docker-compose.prod.yml --profile backup run --rm backup-seal   # step 2: AES-256-GCM sealed copy in ./backups/sealed, plaintext removed
```
Step 1 (`deploy/backup/backup.sh`, postgres:16-alpine) writes a custom-format `pg_dump` of the database as the owner role (row
level security would hide rows from the application role), one archive per storage volume (documents, media, FormuLab/PackLab
engineering artifacts) and `SHA256SUMS`. Step 2 (`deploy/backup/seal.py`) refuses a set whose checksums differ, encrypts every file
in authenticated chunks (reordering, truncation or tampering is detected) and writes a sealed manifest. Copy `./backups/sealed/<stamp>`
to any off-site/cloud object store with the operator's own tool; the key never travels with it.

**Restore** (into a NEW, empty database and empty storage directories; never over a live installation):
```bash
python deploy/backup/seal.py open backups/sealed/<stamp> /restore/<stamp>     # BACKUP_ENCRYPTION_KEY set; verifies every file
# create the empty database, then in a postgres:16-alpine container with the restore set and storage directories mounted:
BACKUP_SET=/restore/<stamp> STORAGE_DIRS="/data/documents /data/media /data/ecosystem-artifacts" sh deploy/backup/restore.sh
docker compose -f docker-compose.prod.yml run --rm migrate   # re-grants the application role; upgrades an older backup
```
The secrets of the original installation (`SECRET_KEY`, `WEBHOOK_SECRET_ENCRYPTION_KEY`) are still needed to read encrypted
columns after a restore; keep them, and `BACKUP_ENCRYPTION_KEY`, outside the backups.

### Production hardening notes

- **`/metrics`:** answers only loopback callers unless `METRICS_TOKEN` is set; then it needs `Authorization: Bearer <token>`. Request labels are route templates, so link tokens never appear there.
- **JSON request bodies:** capped at 12 MB.
- **`/docs`, `/redoc`, `/openapi.json`:** still served in production. Block them at the reverse proxy if the API should not be self-describing to the internet.
- **`FORWARDED_ALLOW_IPS`:** set it to the reverse proxy address. Otherwise every visitor shares one IP and the per-IP limits apply to everyone together. Several of these limits are per-worker memory windows, so with N workers the effective limit is N times higher.
  - In production the API logs a startup warning (`app.core.deploy_warnings`) when it is unset or `*`. Unset: behind a proxy container all visitors share the proxy address (the Dockerfiles default to 127.0.0.1). `*`: any client can forge `X-Forwarded-For` and bypass the per-IP limits.
  - Per-worker windows: the public lead-form `known` lookup (`crm_lead_forms_public._known_limit`) and similar in-process limiters count per gunicorn worker, so the effective limit is `WEB_CONCURRENCY` times the configured one. Lead submissions themselves are limited in the database. Moving the in-process windows to a shared store (Redis) is not done yet; until then, also rate-limit `/api/v1/public/*` at the reverse proxy.

---

## Health Endpoints

| Endpoint | Purpose | Touches DB |
|----------|---------|-----------|
| `GET /live` | Kubernetes liveness probe — is process alive | No |
| `GET /ready` | Kubernetes readiness probe — is DB connected | Yes (cached 8s) |
| `GET /health` | Legacy health endpoint | Yes (cached 8s) |
| `GET /metrics` | In-memory request metrics | No |

Healthcheck in Docker Compose uses `/live` to avoid DB dependency for liveness.

---

## Network / Port Exposure

### Development (`docker-compose.yml`)

| Port | Service | Exposed |
|------|---------|---------|
| 5432 | PostgreSQL | Yes (dev host only) |
| 6379 | Redis | Yes (dev host only) |
| 8000 | Backend | Yes |
| 3000 | Frontend | Yes |

### Production (`docker-compose.prod.yml`)

| Port | Service | Exposed |
|------|---------|---------|
| 5432 | PostgreSQL | **No** — internal network only |
| 6379 | Redis | **No** — internal network only |
| 8000 | Backend | Yes (put behind reverse proxy in prod) |
| 3000 | Frontend | Yes |

---

## Resource Limits

Both compose files specify `deploy.resources.limits`. Docker Compose V2 respects
these on Linux with cgroup v2. On Windows/macOS Docker Desktop they may be
informational only — verify with `docker stats` after startup.

Production limits (from `docker-compose.prod.yml`):

| Service | CPU | Memory |
|---------|-----|--------|
| db | 2 vCPU | 1 GB |
| redis | 0.5 vCPU | 256 MB |
| backend | 2 vCPU | 1 GB |
| frontend | 1 vCPU | 512 MB |

Adjust per actual server specs.

---

## Running the ERP Health Audit

```bash
python scripts/erp-health-audit.py

# Custom paths
python scripts/erp-health-audit.py --root /path/to/project --output /tmp/audit.md
```

### Interpreting findings

| Severity | Meaning | Action |
|----------|---------|--------|
| HIGH | Real risk in production path | Fix before deploying |
| MEDIUM | Service-layer unbounded query or low-risk pattern | Review and add limit |
| LOW | Minor issue | Address in next sprint |
| INFO | Missing env file | Copy example and fill |

After this hardening pass: **0 HIGH, ~500 MEDIUM** (mostly service-layer computations).

---

## Management User Seed via Environment Variables

Top-level management accounts can be created on first deployment using env vars.
This is optional — disabled by default (`ERP_SEED_MANAGEMENT_USERS=false`).

**Supported roles:**

| Env prefix | Role assigned | Notes |
|------------|--------------|-------|
| `ERP_ADMIN_*` | `admin` | Full user/role management |
| `ERP_CEO_*` | `ceo` | Full executive access |
| `ERP_CTO_*` | `cto` | Technical / IT management — also the technical manager role |
| `ERP_CMO_*` | `cmo` | Marketing management |
| `ERP_COO_*` | `coo` | Operations management |
| `ERP_CFO_*` | `cfo` | Finance management |

**Per-role variables (repeat pattern for each prefix):**

```
ERP_CEO_EMAIL=ceo@yourdomain.com
ERP_CEO_PASSWORD=<strong unique password>
ERP_CEO_FULL_NAME=Chief Executive Officer
```

**Toggle variables:**

```
ERP_SEED_MANAGEMENT_USERS=true          # enable seed (default: false)
ERP_FORCE_PASSWORD_CHANGE_ON_FIRST_LOGIN=true  # force reset on first login
```

**Rules:**

- Roles with blank `EMAIL` or `PASSWORD` are silently skipped.
- Seed is idempotent — existing users (matched by email) are never overwritten.
- Set `ERP_SEED_MANAGEMENT_USERS=false` after first successful deployment.
- Production startup rejects `CHANGE_ME` passwords when seeding is enabled.
- Never commit real passwords. Store in `.env.production` (gitignored) or a secret manager.
- No `technical_manager` role exists — use `ERP_CTO_*` for the technical management user.

---

## Known Limitations

1. **Multi-replica migration race**: The prod Dockerfile runs `alembic upgrade head`
   inside CMD. With multiple replicas, the first one to win applies the migration;
   others should succeed idempotently but may collide on schema changes. Mitigation:
   use a Kubernetes init container or a separate migration job for multi-replica setups.

2. **Single-worker Redis fallback**: If Redis is unavailable, token blocklist and rate
   limiting fall back to in-memory dicts. This is safe for single-worker but does not
   share state across workers. Use Redis in all production deployments.

3. **Request timeout**: Default is 120s (dev) / 60s (production recommended). Streaming
   endpoints (if added) must set `REQUEST_TIMEOUT_SECONDS=0` or be excluded from the
   `_NO_TIMEOUT_PATHS` set in `backend/app/main.py`.

4. **Docker resource limits on non-Swarm**: `deploy.resources` is part of the Compose
   spec V3 and is applied by Docker Compose V2 on Linux cgroup v2. On Windows/macOS
   Desktop the limits render in `config` output but enforcement may vary.
