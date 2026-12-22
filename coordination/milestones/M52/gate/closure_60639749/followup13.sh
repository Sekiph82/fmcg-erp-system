# Follow-up 13 on the gate-28 walk DB: the social domain after the driver write retry (follow-up 12 stopped it on a held file), the
# ads domain after the simulator report-day fix, then COM-1 with its lock, the delegated actions and the social/ads a11y count.
sa social standard social dmm
sa ads standard ads
cd "$ROOT/backend"; PYTHONIOENCODING=utf-8 python scripts/m52_social_ads_matrix.py --merge 2>&1 | tail -3
webbe
cd "$ROOT/frontend"
step "actions COM-1"; $M --actions --force --flow COM-1 --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "a11y COM-1";    $M --a11y --force --flow COM-1 --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "actions delegated"; $M --actions --force --flow AD,AU,SO --viewport desktop 2>&1 | tail -5
step "social/ads a11y"; python -c "import json,glob,collections;c=collections.Counter(v['status'] for f in glob.glob('$WROOT/coordination/milestones/M52/gate/a11y/social_ads/*.json') for v in json.load(open(f,encoding='utf-8'))['pages'].values());print('SOCIAL/ADS A11Y',dict(c))"
