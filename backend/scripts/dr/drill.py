"""M52.S01.T009 disaster-recovery drill: measure RPO and RTO of dr.py on a disposable copy of the seeded perf DB.

python scripts/dr/drill.py --template-db m52_perf --files-src <dir with documents/ and media/> --config <app.env> --key-file webhook=<file> \
       --work <empty work dir> --out <evidence json>

Sequence: copy template -> m52_dr_src, start a heartbeat writer (one row every 100 ms, simulating live business writes), take a backup
while it runs (consistent exported snapshot), keep writing for --tail seconds (the window a snapshot-only strategy loses), declare the
disaster (stop writer, drop the source DB and delete the source files), restore into m52_dr_restore + a new files dir, verify, and
compute RPO (last committed heartbeat on the source minus last heartbeat in the restore) and RTO (restore start -> verify OK).
Needs: asyncpg, docker with the postgres container. Only touches databases named m52_dr_*.
"""
import argparse, asyncio, json, shutil, subprocess, sys, time
from pathlib import Path

import asyncpg

HERE = Path(__file__).parent


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        raise SystemExit(f"command failed: {' '.join(cmd)[:160]}\n{r.stdout[-500:]}\n{r.stderr[-500:]}")
    return r


def psql(c, db, sql):
    return run(["docker", "exec", "-i", c, "psql", "-U", "postgres", "-d", db, "-At", "-c", sql]).stdout.strip()


async def heartbeat(dsn, stop: asyncio.Event, stats: dict):
    con = await asyncpg.connect(dsn)
    n = 0
    while not stop.is_set():
        await con.execute("insert into m52_dr_heartbeat default values"); n += 1
        await asyncio.sleep(0.1)
    stats["rows"] = n
    stats["last_ts"] = await con.fetchval("select max(ts)::text from m52_dr_heartbeat")
    await con.close()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", default="m49-gate-pg"); ap.add_argument("--port", type=int, default=25432)
    ap.add_argument("--template-db", required=True); ap.add_argument("--files-src", required=True)
    ap.add_argument("--config", required=True); ap.add_argument("--key-file", required=True, help="NAME=PATH (owner-held key stand-in)")
    ap.add_argument("--work", required=True); ap.add_argument("--out", required=True); ap.add_argument("--tail", type=float, default=20.0)
    a = ap.parse_args()
    c, work = a.container, Path(a.work); work.mkdir(parents=True, exist_ok=True)
    src_db, dst_db = "m52_dr_src", "m52_dr_restore"
    dsn = f"postgresql://postgres@127.0.0.1:{a.port}/{src_db}"
    ev = {"template": a.template_db, "tail_seconds": a.tail}
    for d in (src_db, dst_db):
        psql(c, "postgres", f'drop database if exists "{d}" with (force)')
    t = time.time(); psql(c, "postgres", f'create database "{src_db}" template "{a.template_db}"'); ev["clone_seconds"] = round(time.time() - t, 1)
    psql(c, src_db, "create table m52_dr_heartbeat (id bigserial primary key, ts timestamptz not null default clock_timestamp())")
    live = work / "files_live"; shutil.copytree(a.files_src, live)
    stop, hb = asyncio.Event(), {}
    task = asyncio.create_task(heartbeat(dsn, stop, hb)); await asyncio.sleep(2)

    backup_dir = work / "backup"
    t = time.time()
    r = run([sys.executable, str(HERE / "dr.py"), "backup", "--db", src_db, "--out", str(backup_dir), "--files", f"documents={live / 'documents'}",
             "--files", f"media={live / 'media'}", "--config", a.config, "--key-file", a.key_file], )
    ev["backup_seconds"] = round(time.time() - t, 2); ev["backup_cli"] = json.loads(r.stdout.strip().splitlines()[-1])
    man = json.loads((backup_dir / "manifest.json").read_text())
    ev["snapshot_clock_utc"] = man["snapshot_clock_utc"]; ev["dump_bytes"] = man["dump"]["bytes"]; ev["wal"] = man["wal"]
    ev["tables"] = len(man["tables"]); ev["rows_total"] = sum(e["rows"] for e in man["tables"].values())
    ev["files_objects"] = {k: len(v["objects"]) for k, v in man["files"].items()}
    await asyncio.sleep(a.tail)                       # live writes after the backup: lost by a snapshot-only strategy

    stop.set(); await task                            # DISASTER
    ev["source_last_heartbeat"] = hb["last_ts"]; ev["source_heartbeat_rows"] = hb["rows"]
    psql(c, "postgres", f'drop database "{src_db}" with (force)'); shutil.rmtree(live)

    t = time.time()
    r = run([sys.executable, str(HERE / "dr.py"), "restore", "--backup", str(backup_dir), "--target-db", dst_db, "--files-target", str(work / "files_restored"),
             "--key-file", a.key_file, "--verify-out", str(work / "verify.json")])
    ev["restore_cli"] = json.loads(r.stdout); ev["rto_seconds_wall"] = round(time.time() - t, 2)
    ev["restored_last_heartbeat"] = psql(c, dst_db, "select max(ts)::text from m52_dr_heartbeat")
    ev["restored_heartbeat_rows"] = int(psql(c, dst_db, "select count(*) from m52_dr_heartbeat"))
    ev["rpo_seconds_experienced"] = float(psql(c, "postgres", f"select extract(epoch from ('{ev['source_last_heartbeat']}'::timestamptz - '{ev['restored_last_heartbeat']}'::timestamptz))"))
    ev["rpo_note"] = ("data-loss window of this drill = time between the exported snapshot and the disaster; with a snapshot-only strategy the worst case is "
                      "backup interval + backup duration, so RPO equals the schedule you choose (measured backup duration above)")
    ev["verify"] = json.loads((work / "verify.json").read_text())
    Path(a.out).write_text(json.dumps(ev, indent=1))
    print(json.dumps({k: ev[k] for k in ("backup_seconds", "dump_bytes", "rto_seconds_wall", "rpo_seconds_experienced", "rows_total", "tables")}, indent=1))
    print("verify ok:", ev["verify"]["ok"], "checks:", len(ev["verify"]["checks"]))


asyncio.run(main())
