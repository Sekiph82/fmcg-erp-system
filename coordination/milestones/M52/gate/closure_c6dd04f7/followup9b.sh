# M52 closure follow-up 9b (re-score 26 gaps): a11y of the M60 flows, layout over every page incl. subpages, persona en-desktop
# cells forced with screenshots, every social/ads/audience domain with axe (audience after the not-found change), screenshot copies
step "a11y M60 (forced)"; $M --a11y --force --flow M60 --locale en,sw,tr --viewport desktop,mobile --workers 3 2>&1 | tail -5
step "layout (all pages and subpages)"; $M --layout 2>&1 | tail -5
step "matrix en-desktop forced with shots"; $M --persona all --locale en --viewport desktop --force --workers $W --merge-matrix --shot-cells en-desktop 2>&1 | tail -5
step "retry"; $M --persona all --locale en --viewport desktop --workers $W --retry --merge-matrix --shot-cells en-desktop 2>&1 | tail -5
step "audit"; $M --audit 2>&1 | tail -5
rm -rf "$ROOT/coordination/milestones/M52/gate/a11y/social_ads"
cd ../backend
sa social standard social dmm
sa ads standard ads ads-formats studio
sa audience standard audience
sa ads development ads-tier
cd ../frontend
step "actions AI-1 (ads phase)"; M52_BACKEND_PHASE=ads $M --actions --force --flow AI-1 --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
step "a11y AI-1 (ads phase)";    M52_BACKEND_PHASE=ads $M --a11y --force --flow AI-1 --locale en,sw,tr --viewport desktop,mobile 2>&1 | tail -5
cd ../backend
PYTHONIOENCODING=utf-8 python scripts/m52_social_ads_matrix.py --merge 2>&1 | tail -3
webbe
cd ../frontend
step "actions delegated"; $M --actions --force --flow AD,AU,SO --viewport desktop 2>&1 | tail -5
step "social/ads a11y"; python -c "import json,glob,collections;c=collections.Counter(v['status'] for f in glob.glob('$ROOT/coordination/milestones/M52/gate/a11y/social_ads/*.json') for v in json.load(open(f,encoding='utf-8'))['pages'].values());print('SOCIAL_A11Y',dict(c))"
step "screenshot copies"; python "$ROOT/coordination/milestones/M52/gate/scripts/m52_shot_thumbs.py" 2>&1 | tail -4
