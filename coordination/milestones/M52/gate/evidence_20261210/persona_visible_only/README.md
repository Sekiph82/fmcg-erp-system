# M52 R23-18 - persona ACTION_VISIBLE_ONLY cells closed (2026-12-10)

Before: 150 persona-matrix cells were ACTION_VISIBLE_ONLY (the button was seen but no action flow proved it) for
S.owner, S.admin, S.ceo, S.cfo, S.cto, S.finance_manager, S.accountant.

Fix:
- `frontend/e2e/m52-actions.mjs`: admin added to the personas of VO-RI, VO-RO, VO-BA, so admin rows have their own action proof.
- The VO action flows were run for those personas (all locales x viewports), writing cells into `gate/actions/<cat>.json`:
  - `act_vo_rest.log` - TOTAL PASS 1230, 0 FAIL / 0 BLOCKED
  - `act_vo_admin.log` - TOTAL PASS 1248, 0 FAIL / 0 BLOCKED
- Persona matrix re-run with `--retry-visible` (`pm_vis.log`): 132 PASS, 18 BLOCKED. The 18 were the posting-rules
  "propose" cells: an earlier VO-PRV run had completed the posting rules, so the propose button (`m52-finance-configure`) is
  correctly hidden. Fixture `python backend/scripts/m52_fixture_posting_rules.py missing` restored the missing-rules state and the
  18 cells were re-run with `--retry` (`pm_prp.log`): 18 PASS.

Result: `coordination/milestones/M52/personas/results/S.*.json` - 70,494 cells, all PASS (0 FAIL, 0 BLOCKED, 0 SKIP,
0 ACTION_VISIBLE_ONLY).

Note for full forced runs: run the posting-rules `missing` fixture before the posting-rules persona cells.
