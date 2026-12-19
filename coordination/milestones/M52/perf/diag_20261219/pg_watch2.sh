OUT=$1; END=$(( $(date +%s) + $2 ))
while [ $(date +%s) -lt $END ]; do
  docker exec m49-gate-pg psql -U postgres -d m52_perf -AtF '|' -c "select now()::time(1), pid, state, wait_event_type, wait_event, round(extract(epoch from now()-coalesce(xact_start,query_start))::numeric,1), round(extract(epoch from now()-state_change)::numeric,1), left(regexp_replace(query,'\s+',' ','g'),200) from pg_stat_activity where datname='m52_perf' and state<>'idle' and pid<>pg_backend_pid() and now()-state_change > interval '0.7 s'" >> "$OUT" 2>/dev/null
  sleep 0.3
done
