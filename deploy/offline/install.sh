#!/usr/bin/env bash
# M57.S03.T010: install or update the ERP on a site from an offline bundle (no GitHub / internet needed).
#   first install:  cp .env.production.example .env.production  (fill every secret), then  ./deploy/offline/install.sh
#   update:         back up first (docker-compose.prod.yml profile "backup"), then run install.sh from the NEW bundle
#   rollback:       run install.sh from the PREVIOUS bundle; if the new release had migrated the database, restore the backup
#                   taken before the update (deploy/backup/restore.sh) - schema downgrades are not used for production rollback.
set -euo pipefail
cd "$(dirname "$0")/../.."
sha256sum -c SHA256SUMS
test -f .env.production || { echo "create .env.production from .env.production.example first" >&2; exit 2; }
docker load -i images.tar
# --pull never: nothing is fetched from a registry; the images come from the bundle
docker compose -f docker-compose.prod.yml --env-file .env.production --profile optimizer up -d --pull never --no-build
docker compose -f docker-compose.prod.yml --env-file .env.production ps
echo "installed $(cat VERSION)"
