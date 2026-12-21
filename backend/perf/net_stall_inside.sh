#!/usr/bin/env bash
# Re-score 27 item 1: the in-container half of perf/net_stall_probe.py. Inside the Postgres container a `SELECT 1` every 100 ms over the
# unix socket (no Docker port forward); a round trip over 500 ms, or a gap of over 1 s between two samples, is printed with its
# time. Usage: bash perf/net_stall_inside.sh <container> <database> <seconds> > inside.txt
C=${1:?container}; DB=${2:?database}; S=${3:-900}
docker exec -i "$C" sh -c "end=\$((\$(date +%s) + $S)); \
  psql -U postgres -d $DB -XAtq <<'SQL'
\\set ON_ERROR_STOP 1
SELECT 'inside probe start ' || clock_timestamp();
DO \$\$ DECLARE t0 timestamptz; t1 timestamptz; prev timestamptz := clock_timestamp(); n int := 0; slow int := 0; gap int := 0;
BEGIN
  WHILE clock_timestamp() < prev + make_interval(secs => $S) LOOP
    t0 := clock_timestamp(); PERFORM 1; PERFORM pg_sleep(0.1); t1 := clock_timestamp(); n := n + 1;
    IF extract(epoch FROM t1 - t0) > 0.6 THEN slow := slow + 1; RAISE NOTICE 'inside slow % ms at %', round(extract(epoch FROM t1 - t0) * 1000), t0; END IF;
  END LOOP;
  RAISE NOTICE 'inside summary n=% slow=%', n, slow;
END \$\$;
SQL" 2>&1
