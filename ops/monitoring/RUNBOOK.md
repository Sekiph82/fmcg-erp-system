# Monitoring sidecar runbook (M56.S05.T001)

Uptime Kuma 2 (MIT, upstream image `louislam/uptime-kuma:2`, pinned by digest in `docker-compose.prod.yml`) watches the stack from
the outside. It only pulls: the ERP never calls it. `security_monitor` and `/metrics` stay; Kuma answers "is the stack reachable and
are the background jobs running".

## Start

1. In `.env` set `OPS_HEARTBEAT_TOKEN` (long random value) and `METRICS_TOKEN`. Restart `backend`.
2. `docker compose -f docker-compose.prod.yml --profile monitoring up -d uptime-kuma`
3. The UI listens on `127.0.0.1:3001` on the host only. Publish it through the host reverse proxy (TLS + basic auth or SSO at an
   admin path), or use `ssh -L 3001:127.0.0.1:3001 <host>`. Create the Kuma admin account on the first visit.
4. Seed the monitors: in an operator venv `pip install uptime-kuma-api`, export the values the list needs (`OPS_HEARTBEAT_TOKEN`,
   `METRICS_TOKEN`, `ERP_PUBLIC_URL`, the `KUMA_SMTP_*`/`KUMA_MATRIX_*` alert settings, optional `SIP_TRUNK_HOST`,
   `CONNECT_PUBLIC_URL`, `LIVEKIT_PUBLIC_URL`), check with `python ops/monitoring/seed_kuma.py --dry-run`, then run it with
   `KUMA_URL=http://127.0.0.1:3001 KUMA_USER=... KUMA_PASSWORD=...`. Re-running only adds missing monitors.

## What is watched

`ops/monitoring/monitors.json`: `/ready`, `/health` (keyword `"database":"connected"`), `/metrics` (bearer), the job heartbeats
(`GET /api/v1/ops/job-heartbeats`, JSON query `stale_count == 0`), the web app, Postgres and Redis (TCP), the PDF renderer when
the `documents` profile runs, the public TLS certificate expiry, and, once they exist, the SIP trunk (OPTIONS), the CONNECT homeserver
and LiveKit. Alerts: the CONNECT ops Matrix room, e-mail (SMTP) and optionally Web Push. Optional public status page `povu-status`
shows component names only.

## A job is stale

`GET /api/v1/ops/job-heartbeats` (with the bearer token) lists every job with its last success; `stale` names the jobs without a
success for 15 minutes. `crm.*` are the stages of the CRM loop (outbound mail = outbox, social posts, Slack, sequences, campaigns,
workflows), `hub.*` the hub_tick jobs (M-Pesa / e-sign reconcile, payment attempts, SLAs, exports, POS holds, comment-to-DM,
text-backs). Check the `worker` service logs for `CRM background stage <name> failed` / `hub job <name> failed`; a whole loop that
stopped makes every `crm.*` job stale at once: restart `worker`.

## Backup and restore of Kuma

Kuma keeps its configuration and history in SQLite under the `uptime_kuma_data` volume (`/app/data`).
Backup: `docker compose -f docker-compose.prod.yml --profile monitoring stop uptime-kuma`, then
`docker run --rm -v <project>_uptime_kuma_data:/data -v $PWD/backups:/out alpine tar czf /out/uptime-kuma-$(date +%F).tgz -C /data .`,
then start it again. Restore: stop, untar into the empty volume, start. The monitor list can always be rebuilt with `seed_kuma.py`.

## Upgrade

Read the upstream release notes, then replace the digest in `docker-compose.prod.yml` with the one from
`docker buildx imagetools inspect louislam/uptime-kuma:2` and run `docker compose --profile monitoring config --quiet`.
