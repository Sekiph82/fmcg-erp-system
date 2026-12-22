# Follow-up 12 on the gate-28 walk DB (run by m52_closure_gate.sh with GATE_FOLLOWUP, from frontend/):
# the social and ads simulator domains again after the social-phase key fix, then COM-1 (actions + a11y) after the driver fix.
sa social standard social dmm
sa ads standard ads ads-formats studio
cd "$ROOT/backend"; PYTHONIOENCODING=utf-8 python scripts/m52_social_ads_matrix.py --merge 2>&1 | tail -3
webbe
cd "$ROOT/frontend"
step "actions COM-1"; $M --actions --force --flow COM-1 --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "a11y COM-1";    $M --a11y --force --flow COM-1 --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "actions delegated"; $M --actions --force --flow AD,AU,SO --viewport desktop 2>&1 | tail -5
step "social/ads a11y"; python -c "import json,glob,collections;c=collections.Counter(v['status'] for f in glob.glob('$WROOT/coordination/milestones/M52/gate/a11y/social_ads/*.json') for v in json.load(open(f,encoding='utf-8'))['pages'].values());print('SOCIAL/ADS A11Y',dict(c))"
