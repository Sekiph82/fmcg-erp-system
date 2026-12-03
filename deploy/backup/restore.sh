#!/bin/sh
# M57.S03.T010 restore (runs in postgres:16-alpine) from an opened (decrypted) backup set: verifies SHA256SUMS, restores the
# database into an EMPTY target database (create it first; never restore over a live installation) and unpacks each storage archive
# into its directory (must be empty). After the restore run the `migrate` service once (alembic upgrade head) if the backup is
# older than the installed release.
#
# env: PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE (target, owner role), BACKUP_SET (directory with erp.dump, storage-*.tar.gz,
#      SHA256SUMS), STORAGE_DIRS (same names as at backup time).
set -eu
SET=${BACKUP_SET:?set BACKUP_SET}
(cd "$SET" && sha256sum -c SHA256SUMS)

if [ "$(psql -tAc "select count(*) from pg_tables where schemaname = 'public'" "$PGDATABASE")" != "0" ]; then
  echo "target database $PGDATABASE is not empty; restore only into a new database" >&2
  exit 3
fi
pg_restore --no-owner --no-privileges --exit-on-error --dbname="$PGDATABASE" "$SET/erp.dump"

for dir in ${STORAGE_DIRS:-}; do
  name=$(basename "$dir")
  mkdir -p "$dir"
  if [ -n "$(ls -A "$dir")" ]; then
    echo "storage directory $dir is not empty" >&2
    exit 4
  fi
  tar -C "$dir" -xzf "$SET/storage-$name.tar.gz"
done
echo "restored $SET"
