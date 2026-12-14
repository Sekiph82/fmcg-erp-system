# Full walk 8 (3 workers) at clean HEAD 8230a044, 2026-12-14

Build `.next-m52walk22`, backend at 8230a044 (inbox watermark), walk DB `m52_walk` migrated to 20270105_0148.
Every gate cell is stamped `code_sha 8230a044…`, `tree_dirty false`.

* `full8_actions.log`: **1238 PASS / 4 FAIL**.
  * MK-1s@cmo mobile.tr (segment option not listed yet), QA-1 desktop.tr (button click timeout), HR-1 desktop.tr
    (`m52-payroll-ke-create` not visible in 15 s), AI-1p@data_manager mobile.tr (ask field not found).
    All four passed on the single re-run (`tri21_actions.log`, 31 cells, 0 FAIL): load timing under 3 parallel workers.
* `full8_a11y.log`: **1269 PASS / 9 FAIL**.
  * SE-1 (6 cells): SAML sign-in came back `/login?sso_error=…`. `tri20_a11y.log` repeated it alone (6/6 FAIL), so not timing.
    Audit log of the walk DB (`saml_audit_walk_db.txt`): `saml_rejected:invalid_response:Signature validation failed` from
    12:55 on, LOGIN_SUCCESS before 08:53. Cause: the simulator IdP (`tests.provider_sim.saml_idp_m50_app`) makes a new
    signing key at every start; it had been restarted after the walk DB was seeded, so the stored IdP certificate was the old
    one. The product did what it must (refused a response signed by an unknown key). Fix in the environment only:
    `seed_personas.seed_saml` re-run against the walk DB (reads the simulator `/metadata`), as its docstring says.
    LOGIN_SUCCESS again from 16:26.
  * SV-3 desktop.tr (public chat start response timeout), VO-BX@quality_manager desktop.tr (export button click timeout),
    VO-IL@brand_manager mobile.tr (setup sign-in 2FA code refused: TOTP window): passed on re-run.
* `tri21_a11y.log` (SE-1, SV-3, VO-BX, VO-IL: 79 cells) and `tri21_actions.log`: **0 FAIL**.

Gate after merge (`../../actions/*.json`, `../../a11y/*.json`): **actions 1242 PASS, a11y 1278 PASS, 0 FAIL**
(plus the 10 social/ads/audience rows DELEGATED to `social-ads-matrix.mjs`, unchanged).
