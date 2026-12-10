# VO-FX and portal M-Pesa (2026-12-10)

- VO-FX (CBK exchange-rate fetch, owner/cfo/finance_manager/accountant): actions 24/24 PASS, a11y 24/24 PASS.
  The backend reads a local CBK stand-in (tests/provider_sim/cbk_app.py); m52_walk_sims.py takes M52_CBK_URL so it can
  run on its own port while the shared provider simulator is busy.
- a11y fix found on phones: globals.css turns clipped boxes holding a table (and .glass-table) into horizontal scrollers;
  A11yEnhancer now makes those keyboard-reachable too.
- Portal M-Pesa pay (P18, P19, P20, P24..P28): persona matrix `--screen pay_mpesa --retry-visible`, 32 re-run cells PASS;
  results for those personas hold no ACTION_VISIBLE_ONLY, FAIL or BLOCKED cell. Fixture: m52_fixture_portal_pay.py.
Gate totals after this: actions PASS 1116, FAIL 0, BLOCKED 6 (LM-3 real device); a11y PASS 1284, FAIL 0.
