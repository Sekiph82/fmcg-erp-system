# Disaster recovery runbook (M52.S01.T009)

Tool: `backend/scripts/dr/dr.py` (stdlib only). Evidence of the last local drill: `coordination/milestones/M52/dr/`.
Scope: PostgreSQL database, local document/media/object-storage roots, configuration files and the encryption/secret keys.
Everything here was exercised on a disposable local stack with **synthetic data only**; no owner database or file was read,
written or overwritten. A local drill proves the procedure and gives RPO/RTO for *this* hardware and data size; it is not a
production SLA (see "What this does not prove").

## 1. What is protected and how

| Asset | Backup | Restore | Integrity check |
|---|---|---|---|
| PostgreSQL (all tables) | `pg_dump -Fc --no-owner` (consistent snapshot, one transaction) | new empty DB + `pg_restore --no-owner --exit-on-error` | `db.dump` sha256, per-table row count, per-table order-independent content checksum (sum of md5 prefixes of every row) |
| Documents / media / object storage (`DOCUMENT_STORAGE_PATH`, `MEDIA_STORAGE_PATH`, `M51_STORAGE_*`, local backend) | file copy per named store | copy into an **empty** target directory | sha256 + size of every object |
| Config (`.env`-style files) | copy with every secret-looking value (`*KEY*`, `*SECRET*`, `*PASSWORD*`, `*TOKEN*`, `*DSN*`) replaced by `<REDACTED>` | restored as a template; owner fills secrets | sha256 of the redacted copy |
| Keys (`SECRET_KEY`, `WEBHOOK_SECRET_ENCRYPTION_KEY`, provider keys, TLS keys, OAuth/e-mail Fernet keys) | **never written to the backup**; the manifest holds only a 16-hex sha256 fingerprint | owner supplies the key file from the owner-held location (password manager / sealed envelope / HSM) | `verify --key-file NAME=PATH` must match the fingerprint recorded at backup time |

Why keys are separate: encrypted columns (webhook secrets, OAuth connections, mailbox passwords) are unreadable without the
same key. A backup that contained the key would make the dump a plaintext-equivalent. A restore with a *different* key
"succeeds" but every encrypted value is garbage, so the fingerprint check is part of verify.

## 2. Procedure

Backup (any time; read-only against the live DB):

```
python backend/scripts/dr/dr.py backup --db <db> --out <backup-dir> \
   --files documents=<DOCUMENT_STORAGE_PATH> --files media=<MEDIA_STORAGE_PATH> \
   --config <path>/app.env --key-file webhook=<owner-held key file>
```

Restore into an isolated stack (never over a running production database; `restore` refuses an existing target DB or a non-empty files dir):

```
python backend/scripts/dr/dr.py restore --backup <backup-dir> --target-db m52_dr_restore \
   --files-target <new dir> --key-file webhook=<owner-provided key file> --verify-out verify.json
```

Then point a backend at the restored DB and files with the owner-provided keys, sign in, and walk the checks in section 5.
`verify` can be re-run alone (`dr.py verify ...`) at any time, for example from a scheduled drill.

Local flags: `--pg-container NAME` (default: run `pg_dump/psql/pg_restore` inside that container) or `--pg-container ""` with
`--host/--port/--user` for locally installed client tools. Names outside `--allow-prefix` (default `m52_dr_`) are refused unless `--i-know`.

## 3. Point-in-time recovery (WAL) notes

`dr.py` takes **logical snapshots**, so recovery point = the last good snapshot. Continuous PITR needs a physical base backup plus
WAL archiving on the PostgreSQL server; it is a server configuration, not something the application can switch on:

1. `wal_level=replica` (default), `archive_mode=on`, `archive_command='test ! -f /archive/%f && cp %p /archive/%f'` (or pgBackRest/WAL-G to object storage), `archive_timeout=60`.
2. Base backup: `pg_basebackup -D /backup/base -Ft -z -X none` (or pgBackRest full/diff).
3. Recover: restore the base backup, set `restore_command='cp /archive/%f %p'`, `recovery_target_time='YYYY-MM-DD HH:MM:SS+00'` (just before the bad change), `recovery_target_action='promote'`, create `recovery.signal`, start the server.
4. `dr.py backup` records `wal_level`, `archive_mode`, `archive_command`, `pitr_capable_now` in the manifest so the drill report states honestly whether PITR was possible on the source.

Local status: the drill container runs `archive_mode=off`, so **PITR was not exercised**; only the logical snapshot path was measured.
Enabling PITR for production is an operations/hosting activation, recorded separately from this software task.

## 4. Rollback

- A restore only ever targets a **new** database and an **empty** directory; the previous state is untouched, so rollback is "stop using the restored stack and point the application back at the original DB".
- To switch production to a restored DB: stop writers, take a final `dr.py backup` of the old DB (that is the rollback point), swap `DATABASE_URL`, start, smoke-test. To roll back, swap `DATABASE_URL` back (data written to the restored DB since the switch must be exported separately).
- After the switch, bump the change-feed epoch (section 5, step 5) before FormuLab / PackLab / CONNECT sync again.
- Alembic: a restored dump carries its `alembic_version`; run `alembic upgrade head` only after verification, never as part of restore.

## 5. Acceptance checks after a restore (gate)

1. `dr.py restore` summary: `verify_ok=true`, 0 failed checks.
2. Backend starts against the restored DB (`/ready` OK) with the owner-provided keys.
3. Sign in; open an order, its invoice, a stock line, a document (download and compare hash), a CRM record with activities, and the AI agent settings page; values equal the source.
4. Encrypted value round-trip (for example a stored webhook secret) decrypts, proving the key is the right one.
5. **Bump the change-feed epoch (FormuLab / PackLab / CONNECT feed clients).** A restore rewinds the change-feed sequence, so a cursor a client got before the restore may point at history that no longer exists. Right after the backend is up on the restored database, and before any ecosystem app is allowed to sync again, run once per company (a staff user with `users.edit`; the company id is the `X-Company-Id` header):

   ```
   curl -sS -X POST "https://<erp-host>/api/v1/identity/sync-epoch/bump" -H "Authorization: Bearer <staff access token>" -H "X-Company-Id: <company id>"
   ```

   Expected answer: `{"epoch": "<new value>"}` (also written to the audit log as `SYNC_FEED_EPOCH_BUMPED`). From then on every cursor issued before the restore answers `cursor_expired` (HTTP 410); the client takes a snapshot and resumes from its `resume_cursor`, so no app trusts a position of the lost history. The endpoint is safe to repeat. The same step belongs after any switch of production to a restored database (section 4).

## 6. Measured RPO / RTO (local drill, 2026-11-27)

Drill: `backend/scripts/dr/drill.py` against a clone of the T001 perf database (1,009 MB, 1,017 tables, 2,694,245 rows, plus 60 synthetic document/media files = 32 MB),
a heartbeat writer inserting a row every 100 ms during the backup (live writes), PostgreSQL 16.14 in a local container, no PITR. Evidence: `coordination/milestones/M52/dr/`.

| Measure | Result |
|---|---|
| Backup duration (snapshot + dump + file copy + manifest/checksums of all 1,017 tables) | 23.1 s; dump 168.9 MB (custom format, compressed) |
| Restore: create DB + `pg_restore` | 34.5 s |
| Restore: files into an empty directory | 0.04 s |
| Verification (1,065 checks: dump sha256, 1,017 row counts, content checksums of every non-empty table, 2 file stores sha256, key fingerprint) | 5.0 s, **0 failed** |
| **RTO** (restore start to verified, wall clock) | **40.3 s** at this size; scales with data volume, mostly index/constraint rebuild |
| **RPO experienced** | **43.0 s** = snapshot taken at backup start, 23 s backup + 20 s of simulated later writes before the disaster (restored DB held 19 of the 202 heartbeat rows) |
| RPO rule | with snapshot-only backups the worst-case RPO = backup interval + backup duration. Choose the schedule from that (hourly backup = about 1 h RPO). Less than that needs WAL archiving/PITR (section 3), which was not enabled on the drill server |

Negative tests (`negative_tests.txt`): restore refuses an existing database, a database name outside `m52_dr_`, and a dump with one flipped byte (checksum, no database created);
`verify` fails on a tampered file and on a wrong key; the config copy contains no secret values (names matching KEY/SECRET/PASSWORD/TOKEN/DSN and `user:password@` inside URLs are redacted);
the backup directory holds no key material. After the restore a backend was started on the restored database and returned the synthetic order, invoice, stock, CRM record/activity and contact
(`restored_stack_smoke.txt`). The AI-settings screen/API was not walked in this drill (row count and content checksum of `ai_agents` match); the manual login/click-through is the milestone-gate step.

## 7. What this does not prove

- Production data sizes, network storage, cross-host restore, or object stores other than the local backend (S3 buckets need their own versioning/replication policy; `M51` storage backup copies READY objects with a sha256 manifest and remains the in-app option).
- PITR (not enabled on the drill server).
- Encryption of backup media at rest and off-site copies: the owner must store `<backup-dir>` on encrypted media and keep at least one copy off the host (3-2-1).
