# M52 closure follow-up 10 (on the closure_279593b9 walk DB) after e8ae19bf: FI-2a (payer picks Pesapal on the USD invoice),
# FI-3 (readback slash), then the matrix retry of the non-PASS rows (pilot/retest records now exist from the action fixtures;
# leave dates skip holidays), audit, and the two a11y cells (VO-RA 2FA timing, SV-3 chat timeout).
step "actions FI-2a,FI-3"; $M --actions --force --flow FI-2a,FI-3 --locale en,sw,tr --viewport desktop,mobile --workers 2 2>&1 | tail -8
step "retry";   $M --persona all --locale en,sw,tr --viewport desktop,mobile --workers $W --retry --merge-matrix --shot-cells en-desktop 2>&1 | tail -5
step "audit";   $M --audit --prune 2>&1 | tail -3; $M --audit 2>&1 | tail -5
step "a11y VO-RA,SV-3"; $M --a11y --force --flow VO-RA,SV-3 --locale en,sw,tr --viewport desktop,mobile --workers 2 2>&1 | tail -5
step "screenshot copies"; python "$WROOT/coordination/milestones/M52/gate/scripts/m52_shot_thumbs.py" 2>&1 | tail -4
