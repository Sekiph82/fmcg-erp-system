# samples m52_perf activity every 0.5 s: statements running > 1.5 s, with wait events and the blocking pids (read-only)
OUT=${1:?out}; END=$(( $(date +%s) + ${2:-1200} ))
while [ $(date +%s) -lt $END ]; do
  docker exec m49-gate-pg psql -U postgres -d m52_perf -AtF '|' -c "select now()::time(1), pid, usename, state, wait_event_type, wait_event, pg_blocking_pids(pid), round(extract(epoch from now()-query_start)::numeric,1), left(regexp_replace(query,'\s+',' ','g'),300) from pg_stat_activity where datname='m52_perf' and state<>'idle' and now()-query_start > interval '1.5 s' and pid<>pg_backend_pid()" >> "$OUT" 2>/dev/null
  sleep 0.5
done
