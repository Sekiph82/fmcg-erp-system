#!/usr/bin/env bash
# M57.S03.T010: build an offline release bundle on a build machine WITH network access, to install/update a site WITHOUT GitHub
# (or any internet) access. Output: bundle-<version>/ with images.tar (all images the stack runs), the compose file, the env
# template, deploy/ scripts, SBOM (CycloneDX) and SHA256SUMS. Copy the directory (USB, LAN share or the site's private registry)
# and run install.sh there.
#
# usage: deploy/offline/make_bundle.sh <version> [out_dir]
set -euo pipefail
VERSION=${1:?release version, e.g. 2026.12.1}
OUT=${2:-bundle-$VERSION}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
mkdir -p "$OUT"
export NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL:?set NEXT_PUBLIC_API_URL (the site URL of the API, baked into the frontend)}

docker compose -f docker-compose.prod.yml --profile optimizer build
for base in postgres:16-alpine redis:7-alpine clamav/clamav:stable; do docker pull "$base"; done
docker tag fmcg-erp-backend:prod "fmcg-erp-backend:$VERSION"
FRONT_IMG=$(docker compose -f docker-compose.prod.yml config --images | grep -i frontend | head -1)
docker tag "$FRONT_IMG" "fmcg-erp-frontend:$VERSION"
docker save -o "$OUT/images.tar" "fmcg-erp-backend:$VERSION" fmcg-erp-backend:prod "fmcg-erp-frontend:$VERSION" "$FRONT_IMG" \
  fmcg-erp-load-optimizer:prod postgres:16-alpine redis:7-alpine clamav/clamav:stable

cp docker-compose.prod.yml .env.production.example "$OUT/"
mkdir -p "$OUT/deploy" && cp -r deploy/backup deploy/offline "$OUT/deploy/"
docker run --rm "fmcg-erp-backend:$VERSION" python -m pip list --format=json > "$OUT/pip-list.json"
python3 deploy/sbom/make_sbom.py --pip "$OUT/pip-list.json" --npm frontend/package-lock.json --version "$VERSION" > "$OUT/sbom.cdx.json"
echo "$VERSION" > "$OUT/VERSION"
(cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "bundle: $OUT (images $(du -h "$OUT/images.tar" | cut -f1))"
