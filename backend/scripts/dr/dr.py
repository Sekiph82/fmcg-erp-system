"""M52.S01.T009 local disaster-recovery tool: backup | restore | verify (PostgreSQL + file stores + config manifest).

Stdlib only (subprocess, hashlib, json, shutil). Runs PostgreSQL client tools either inside a container
(--pg-container NAME, default; no client install needed, server-matched versions) or from local binaries (--pg-container "").

  backup : pg_dump -Fc of --db + copy of every --files NAME=DIR (documents, media/object storage) + selected --config files
           + manifest.json (sha256 of every artefact, per-table row count and order-independent content checksum,
           server version, WAL/PITR settings, key FINGERPRINTS only).
  restore: refuses unless the target database does not exist, verifies the dump checksum, creates the DB, pg_restore --no-owner,
           copies files into --files-target (must be empty/non-existent), then runs verify.
  verify : compares restored row counts + checksums and file hashes with the manifest; optional key check
           (--key-file NAME=PATH: sha256 fingerprint must equal the one recorded at backup time).

Key material (SECRET_KEY, WEBHOOK_SECRET_ENCRYPTION_KEY, provider keys, TLS keys) is NEVER copied into a backup: the manifest keeps
only a sha256 fingerprint prefix, and the owner restores the key from the owner-provided location (password manager / sealed
envelope / HSM). Config files listed with --config are copied after redacting every value whose name looks secret.

Safety: restore/verify only touch databases whose name starts with --allow-prefix (default m52_dr_) unless --i-know is given.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

URL_CRED = re.compile(r"(://[^:/@\s]*:)[^@\s]+@")
SECRET_NAME = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|PASSKEY|DSN|CREDENTIAL)", re.I)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class PG:
    def __init__(self, a):
        self.c, self.host, self.port, self.user = a.pg_container, a.host, a.port, a.user

    def _base(self, tool, extra=()):
        pre = ["docker", "exec", "-i", self.c] if self.c else []
        conn = ["-U", self.user] if self.c else ["-h", self.host, "-p", str(self.port), "-U", self.user]
        return pre + [tool, *conn, *extra]

    def sql(self, db, q):
        r = subprocess.run(self._base("psql", ["-d", db, "-At", "-v", "ON_ERROR_STOP=1", "-c", q]), capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"psql failed: {r.stderr.strip()[:400]}")
        return r.stdout.strip()

    def dump(self, db, out: Path, snapshot=None):
        with open(out, "wb") as f:
            r = subprocess.run(self._base("pg_dump", ["-Fc", "--no-owner", *([f"--snapshot={snapshot}"] if snapshot else []), db]),
                               stdout=f, stderr=subprocess.PIPE)
        if r.returncode:
            raise SystemExit(f"pg_dump failed: {r.stderr.decode()[:400]}")

    def restore(self, db, dump: Path):
        with open(dump, "rb") as f:
            r = subprocess.run(self._base("pg_restore", ["--no-owner", "--exit-on-error", "-d", db]), stdin=f, capture_output=True)
        if r.returncode:
            raise SystemExit(f"pg_restore failed: {r.stderr.decode()[:600]}")


class Snap:
    """One long-lived psql session in a REPEATABLE READ transaction that exports its snapshot: pg_dump --snapshot and the row
    count/checksum queries then see exactly the same data even while the application keeps writing (consistent manifest)."""

    def __init__(self, pg: PG, db: str):
        self.p = subprocess.Popen(pg._base("psql", ["-d", db, "-At", "-q", "-v", "ON_ERROR_STOP=1"]), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.q("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        self.id = self.q("select pg_export_snapshot()")

    def q(self, sql: str) -> str:
        self.p.stdin.write(sql.rstrip().rstrip(";") + ";\n\\echo @@END@@\n"); self.p.stdin.flush()
        out = []
        for ln in self.p.stdout:
            if ln.strip() == "@@END@@":
                break
            out.append(ln.rstrip("\n"))
        text = "\n".join(out).strip()
        if text.startswith("ERROR") or "\nERROR" in text:
            raise SystemExit(f"snapshot session failed: {text[:300]}")
        return text

    def close(self):
        try:
            self.p.stdin.write("ROLLBACK;\n\\q\n"); self.p.stdin.flush()
        except Exception:
            pass
        self.p.wait(timeout=30)


def table_stats(run, max_checksum_rows: int):
    """One psql round-trip for all counts and one for all checksums (query_to_xml evaluates a per-table query server-side)."""
    q = ("select tablename||'|'||(xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I', tablename), false, true, '')))[1]::text "
         "from pg_tables where schemaname='public' order by 1")
    out = {}
    for ln in run(q).splitlines():
        t, n = ln.rsplit("|", 1); out[t] = {"rows": int(n)}
    names = [t for t, e in out.items() if 0 < e["rows"] <= max_checksum_rows]
    if names:   # order-independent content checksum: sum of the first 60 bits of md5 of each row's text form
        lst = ",".join("'" + t + "'" for t in names)
        q = ("select tablename||'|'||(xpath('/row/c/text()', query_to_xml(format('select coalesce(sum((''x''||substr(md5(x::text),1,15))::bit(60)::bigint::numeric),0) as c from %I x', tablename), false, true, '')))[1]::text "
             f"from pg_tables where schemaname='public' and tablename in ({lst}) order by 1")
        for ln in run(q).splitlines():
            t, c = ln.rsplit("|", 1); out[t]["checksum"] = c
    return out


def fingerprint(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes().strip()).hexdigest()[:16]


def redact_copy(src: Path, dst: Path):
    lines = []
    for ln in src.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^(\s*(?:export\s+)?)([A-Za-z0-9_.-]+)(\s*[=:]\s*)(.*)$", ln)
        lines.append(f"{m.group(1)}{m.group(2)}{m.group(3)}<REDACTED>" if m and SECRET_NAME.search(m.group(2)) and m.group(4).strip()
                     else URL_CRED.sub(r"\1<REDACTED>@", ln))   # also scrub user:password@ inside any URL value (DATABASE_URL, REDIS_URL...)
    dst.write_text("\n".join(lines) + "\n", encoding="utf-8")


def tree_hashes(root: Path):
    return {str(p.relative_to(root)).replace("\\", "/"): {"sha256": sha256_file(p), "bytes": p.stat().st_size}
            for p in sorted(root.rglob("*")) if p.is_file()}


def cmd_backup(a):
    t0 = time.time(); pg = PG(a); out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc)
    man = {"format": 1, "created_utc": started.isoformat(), "database": a.db, "tool": "backend/scripts/dr/dr.py"}
    man["server_version"] = pg.sql(a.db, "show server_version")
    man["wal"] = {k: pg.sql(a.db, f"show {k}") for k in ("wal_level", "archive_mode", "archive_command", "max_wal_senders")}
    man["wal"]["pitr_capable_now"] = man["wal"]["wal_level"] in ("replica", "logical") and man["wal"]["archive_mode"] in ("on", "always")
    snap = Snap(pg, a.db)    # dump and manifest statistics come from one exported snapshot, so a live writer cannot make them disagree
    man["snapshot_lsn"] = snap.q("select pg_current_wal_lsn()")
    man["snapshot_clock_utc"] = snap.q("select to_char(clock_timestamp() at time zone 'utc','YYYY-MM-DD\"T\"HH24:MI:SS.US')")
    t = time.time(); dump = out / "db.dump"; pg.dump(a.db, dump, snapshot=snap.id)
    man["dump"] = {"file": "db.dump", "bytes": dump.stat().st_size, "sha256": sha256_file(dump), "seconds": round(time.time() - t, 2)}
    man["tables"] = table_stats(snap.q, a.max_checksum_rows)
    snap.close()
    man["files"] = {}
    for spec in a.files:
        name, src = spec.split("=", 1); dst = out / "files" / name
        if Path(src).is_dir():
            shutil.copytree(src, dst)
        else:
            dst.mkdir(parents=True)
        man["files"][name] = {"source": src, "objects": tree_hashes(dst)}
    man["config"] = {}
    for spec in a.config:
        src = Path(spec); dst = out / "config" / src.name; dst.parent.mkdir(exist_ok=True); redact_copy(src, dst)
        man["config"][src.name] = {"sha256_redacted_copy": sha256_file(dst), "note": "secret-looking values replaced by <REDACTED>"}
    man["keys"] = {}
    for spec in a.key_file:
        name, path = spec.split("=", 1)
        man["keys"][name] = {"fingerprint_sha256_16": fingerprint(path), "stored_in_backup": False,
                             "restore_from": "owner-provided secure location (never from this backup or git)"}
    man["backup_seconds"] = round(time.time() - t0, 2)
    (out / "manifest.json").write_text(json.dumps(man, indent=1))
    print(json.dumps({"backup": str(out), "dump_bytes": man["dump"]["bytes"], "tables": len(man["tables"]), "seconds": man["backup_seconds"]}))


def check_name(a, db):
    if not db.startswith(a.allow_prefix) and not a.i_know:
        raise SystemExit(f"refusing: database '{db}' does not start with '{a.allow_prefix}' (use --i-know to override)")


def cmd_verify(a, quiet=False):
    pg = PG(a); b = Path(a.backup); man = json.loads((b / "manifest.json").read_text()); res = {"checks": [], "ok": True}

    def rec(name, ok, detail=""):
        res["checks"].append({"check": name, "ok": bool(ok), "detail": detail}); res["ok"] &= bool(ok)

    rec("dump sha256 matches manifest", sha256_file(b / "db.dump") == man["dump"]["sha256"])
    got = table_stats(lambda q: pg.sql(a.target_db, q), a.max_checksum_rows)
    for t, e in man["tables"].items():
        g = got.get(t)
        rec(f"rows {t}", g is not None and g["rows"] == e["rows"], f"backup={e['rows']} restored={g and g['rows']}")
        if "checksum" in e:
            rec(f"checksum {t}", g is not None and g.get("checksum") == e["checksum"])
    rec("no extra tables in restore", set(got) <= set(man["tables"]), str(sorted(set(got) - set(man["tables"]))[:5]))
    if a.files_target:
        for name, f in man["files"].items():
            root = Path(a.files_target) / name
            now = tree_hashes(root) if root.is_dir() else {}
            rec(f"files {name} ({len(f['objects'])} objects) identical", now == f["objects"],
                f"missing={len(set(f['objects']) - set(now))} changed={sum(1 for k in now if k in f['objects'] and now[k] != f['objects'][k])}")
    for spec in a.key_file:
        name, path = spec.split("=", 1)
        want = man["keys"].get(name, {}).get("fingerprint_sha256_16")
        rec(f"key '{name}' from owner location matches backup-time fingerprint", want is not None and fingerprint(path) == want)
    res["rows_total"] = sum(e["rows"] for e in man["tables"].values())
    if not quiet:
        bad = [c for c in res["checks"] if not c["ok"]]
        print(json.dumps({"verify_ok": res["ok"], "checks": len(res["checks"]), "failed": bad, "rows_total": res["rows_total"]}, indent=1))
    if a.verify_out:
        Path(a.verify_out).write_text(json.dumps(res, indent=1))
    return res


def cmd_restore(a):
    t0 = time.time(); pg = PG(a); b = Path(a.backup); man = json.loads((b / "manifest.json").read_text())
    check_name(a, a.target_db)
    if sha256_file(b / "db.dump") != man["dump"]["sha256"]:
        raise SystemExit("dump checksum mismatch: backup is corrupt, refusing to restore")
    if pg.sql("postgres", f"select count(*) from pg_database where datname='{a.target_db}'") != "0":
        raise SystemExit(f"target database {a.target_db} already exists: refusing to overwrite (drop it yourself if it is disposable)")
    pg.sql("postgres", f'create database "{a.target_db}"')
    t = time.time(); pg.restore(a.target_db, b / "db.dump"); db_s = round(time.time() - t, 2)
    t = time.time()
    if a.files_target:
        ft = Path(a.files_target)
        if ft.exists() and any(ft.iterdir()):
            raise SystemExit("files target is not empty: refusing to overwrite")
        shutil.copytree(b / "files", ft, dirs_exist_ok=True)
    files_s = round(time.time() - t, 2)
    t = time.time(); res = cmd_verify(a, quiet=True); ver_s = round(time.time() - t, 2)
    summary = {"restored_db": a.target_db, "restore_db_seconds": db_s, "restore_files_seconds": files_s, "verify_seconds": ver_s,
               "total_rto_seconds": round(time.time() - t0, 2), "verify_ok": res["ok"], "checks": len(res["checks"]),
               "failed": [c for c in res["checks"] if not c["ok"]]}
    print(json.dumps(summary, indent=1))
    if not res["ok"]:
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pg-container", default="m49-gate-pg"); ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5432); ap.add_argument("--user", default="postgres")
    ap.add_argument("--max-checksum-rows", type=int, default=2_000_000, help="tables above this row count get row counts only")
    ap.add_argument("--allow-prefix", default="m52_dr_"); ap.add_argument("--i-know", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup"); b.add_argument("--db", required=True); b.add_argument("--out", required=True)
    b.add_argument("--files", action="append", default=[], metavar="NAME=DIR"); b.add_argument("--config", action="append", default=[])
    b.add_argument("--key-file", action="append", default=[], metavar="NAME=PATH")
    for n in ("restore", "verify"):
        r = sub.add_parser(n); r.add_argument("--backup", required=True); r.add_argument("--target-db", required=True)
        r.add_argument("--files-target"); r.add_argument("--key-file", action="append", default=[], metavar="NAME=PATH")
        r.add_argument("--verify-out")
    a = ap.parse_args()
    {"backup": cmd_backup, "restore": cmd_restore, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
