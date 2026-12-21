# M52 closure follow-up 11: the 4 BLOCKED owner pilot production.edit cells after the reveal wait (driver debug kept in $SP/retry11.log)
step "retry";   M52_DEBUG=1 $M --persona all --locale en,sw,tr --viewport desktop,mobile --workers $W --retry --merge-matrix --shot-cells en-desktop > "$SP/retry11.log" 2>&1; grep -a "TOTAL\|^{" "$SP/retry11.log" | tail -6
step "audit";   $M --audit --prune 2>&1 | tail -3; $M --audit 2>&1 | tail -5
step "screenshot copies"; python "$WROOT/coordination/milestones/M52/gate/scripts/m52_shot_thumbs.py" 2>&1 | tail -4
