# M52 closure follow-up 9c, on the same walk DB as 9b (814 social posts, the load that exposed the calendar N+1):
# GET /social/posts now batches channels + conflicts, dark sky-100 badge contrast, gate paths in Windows form.
# Persona en-desktop non-PASS cells again (with shots), every social/ads/audience domain with axe, AI-1, delegated, copies.
step "matrix en-desktop retry"; $M --persona all --locale en --viewport desktop --workers $W --retry --merge-matrix --shot-cells en-desktop 2>&1 | tail -5
step "retry 2"; $M --persona all --locale en --viewport desktop --workers $W --retry --merge-matrix --shot-cells en-desktop 2>&1 | tail -5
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
step "social/ads a11y"; python -c "import json,glob,collections;c=collections.Counter(v['status'] for f in glob.glob('$WROOT/coordination/milestones/M52/gate/a11y/social_ads/*.json') for v in json.load(open(f,encoding='utf-8'))['pages'].values());print('SOCIAL_A11Y',dict(c))"
step "screenshot copies"; python "$WROOT/coordination/milestones/M52/gate/scripts/m52_shot_thumbs.py" 2>&1 | tail -4
