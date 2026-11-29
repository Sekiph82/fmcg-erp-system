# Accessibility in en, sw and tr after the notification-badge contrast fix (2026-11-30)

Build: 8a57bd5 plus the fix in frontend/src/components/NotificationBell.tsx (unread badge bg-red-500 -> bg-red-700; white text on it was 3.8:1).
Command per locale: `node e2e/persona-matrix.mjs --a11y --locale <l> --viewport desktop,mobile --workers 1` (axe WCAG 2 A/AA, serious and critical, plus the contrast check).

| locale | PASS | FAIL | BLOCKED |
|---|---|---|---|
| sw | 66 | 0 | 8 |
| tr | 66 | 0 | 8 |
| en | 66 | 0 | 8 |

Per-cell lines: a11y_sw.log, a11y_tr.log, a11y_en.log (the TOTAL line at the end of each log also counts cells left in the result files by earlier
runs; ignore it). Final per-cell results for all three locales: ../a11y/*.json (198 PASS, 24 BLOCKED, 0 FAIL).
BLOCKED: LM-1, LM-3, SE-1, SV-3 have no UI screen of their own. Not measured: the 10 delegated ads/social/audience flows and the 8 unscripted flows.
Before the fix (rerun_721a22c/a11y_sw, a11y_tr): 44 and 45 cells failed on this one element.
