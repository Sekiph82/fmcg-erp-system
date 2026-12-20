# M52 closure follow-up 9d: after the driver wait fixes (24a07e49), re-run the social-ads parts with non-PASS cells in 9c:
# ads (account controls on every network/locale), ads-formats (rate-limit/article timeouts, tiktok spark submit), Instagram
# inbox moderation on mobile. Full driver output goes to $SP/sa9d_<name>.log for diagnosis.
saf() {   # saf <phase> <tier> <name> <driver args...>
  local ph=$1 tier=$2 nm=$3; shift 3
  killport 8262; sleep 2
  (cd "$ROOT/backend" && DATABASE_URL="$APPDB" M52_LINKEDIN_TIER=$tier exec python scripts/m52_walk_sims.py backend $ph > "$SP/be9d_$nm.log" 2>&1) &
  waitport 8262 || exit 1; sleep 8
  step "social-ads $nm ($ph/$tier)"; (cd "$ROOT/frontend" && node e2e/social-ads-matrix.mjs "$@" --a11y "$WROOT/coordination/milestones/M52/gate/a11y/social_ads/$nm.json" > "$SP/sa9d_$nm.log" 2>&1; tail -6 "$SP/sa9d_$nm.log")
}
saf social standard social_instagram_mobile --domain social --network instagram --locale en,sw,tr --viewport mobile
saf ads standard ads --domain ads --locale en,sw,tr --viewport desktop,mobile
saf ads standard ads-formats --domain ads-formats --locale en,sw,tr --viewport desktop,mobile
cd "$ROOT/backend"
PYTHONIOENCODING=utf-8 python scripts/m52_social_ads_matrix.py --merge 2>&1 | tail -3
webbe
cd "$ROOT/frontend"
step "social/ads a11y"; python -c "import json,glob,collections;c=collections.Counter(v['status'] for f in glob.glob('$WROOT/coordination/milestones/M52/gate/a11y/social_ads/*.json') for v in json.load(open(f,encoding='utf-8'))['pages'].values());print('SOCIAL_A11Y',dict(c))"
step "screenshot copies"; python "$WROOT/coordination/milestones/M52/gate/scripts/m52_shot_thumbs.py" 2>&1 | tail -4
