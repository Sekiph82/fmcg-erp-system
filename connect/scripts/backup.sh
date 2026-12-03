#!/usr/bin/env bash
# Backup of the POVU CONNECT homeserver: database dump + signing key, secrets and media. Restore: README "Backup and restore".
# The signing key and secrets are credentials: keep the archive as private as the server itself.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=${1:-.local/backups}
TS=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$OUT"
C="docker compose -f docker-compose.connect.yml --env-file .local/.env"
$C exec -T connect-db pg_dump -U synapse -Fc synapse > "$OUT/synapse-db-$TS.dump"
tar -czf "$OUT/synapse-data-$TS.tar.gz" -C .local synapse
echo "backup written: $OUT/*-$TS.*"
