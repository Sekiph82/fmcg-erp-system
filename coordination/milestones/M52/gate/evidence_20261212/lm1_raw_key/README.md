# R23-20 LM-1 raw-key check re-run at HEAD (actions mode)

2026-12-12. Code at 5a9fc2d9 (HEAD 44ecf996 adds evidence files only). Fresh production build `.next-m52walk10` built at HEAD, served by `next start` on 3252 against the walk backend 8262 (walk DB m52_walk on the test container, synthetic POVU data).

Command: `node e2e/persona-matrix.mjs --actions --flow LM-1 --locale en,sw,tr --viewport desktop,mobile --workers 1`.

Result: LM-1 6/6 PASS (en/sw/tr x desktop/mobile); each cell scanned the 12 key pages for raw translation keys and found none. Cells in `gate/actions/loc.json`; `act_lm1.log` is the raw driver output.
