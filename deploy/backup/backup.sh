#!/bin/sh
# M57.S03.T010 backup, step 1 of 2 (runs in postgres:16-alpine: pg_dump 16, tar, gzip, sha256sum; no network beyond the database).
# Writes a consistent custom-format dump of the ERP database and one tar.gz per storage directory into $BACKUP_WORK/<stamp>/,
# with SHA256SUMS. Step 2 (seal.py, backend image) encrypts the set for off-site copies and deletes the plaintext.
#
# env: PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE (owner role: the dump must see every company's rows; row level security is not
#      bypassed by the application role), BACKUP_WORK (default /backup/work), STORAGE_DIRS (space separated, e.g.
#      "/data/documents /data/media /data/ecosystem-artifacts"; each is archived under its base name).
set -eu
WORK=${BACKUP_WORK:-/backup/work}
STAMP=${BACKUP_STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}
OUT="$WORK/$STAMP"
mkdir -p "$OUT"
umask 077

pg_dump --format=custom --no-owner --no-privileges --file="$OUT/erp.dump" "${PGDATABASE:?set PGDATABASE}"
pg_restore --list "$OUT/erp.dump" > /dev/null   # the archive is readable

for dir in ${STORAGE_DIRS:-}; do
  name=$(basename "$dir")
  if [ -d "$dir" ]; then
    tar -C "$dir" -czf "$OUT/storage-$name.tar.gz" .
  else
    echo "storage directory $dir not found" >&2
    exit 2
  fi
done

(cd "$OUT" && sha256sum erp.dump storage-*.tar.gz 2>/dev/null > SHA256SUMS || sha256sum erp.dump > SHA256SUMS)
echo "$OUT"
