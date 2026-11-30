# Run logs: new AI/CRM flows, bulk edit team, accessibility fixes (after bf59993)

Stack: frontend 3252 (production build), backend 8262, disposable PostgreSQL database m52_walk, simulators only.

| Run | File | Result |
|---|---|---|
| 1-5 | actions_*_run1..4, a11y_subset_run5 | flow authoring iterations |
| 6-8 | actions_FULL_run6_first, actions_COM2_rerun7, actions_FULL_run8 | 246 PASS / 6 BLOCKED / 0 FAIL (run8) |
| 9 | a11y_FULL_run9 | 207 PASS / 21 FAIL: AI banner badge contrast, content studio list, prospecting labels |
| 10, 10b | actions_fix_subset_run10, actions_CRM5_run10b | after fixes; CRM-5 team select needed a wait (6/6 in 10b) |
| 11, 12 | actions_FULL_run11, a11y_fix_*_run12 | actions 246/0; a11y 2 FAIL per locale (CRM views selects without a name) |
| 13-15 | actions_CRM5_run13, actions_FULL_run14, a11y_fix_*_run15 | a11y 76 PASS / 0 FAIL per locale; actions 245 + 1 FAIL (HR-2 mobile.sw 409, leave dates already used by an earlier run) |
| 16 | actions_FULL_run16 | 5 FAIL MF-1: synthetic year widened to 9899, asyncpg on Windows cannot encode it; change reverted |
| 17 | actions_FULL_run17 | final: 246 PASS / 6 BLOCKED / 0 FAIL, after deleting accumulated synthetic leave (41) and meeting (47) rows from m52_walk |

Final state: gate/actions (run17) and gate/a11y (run15).
