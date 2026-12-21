# M52 closure gate (persona walk) at 279593b9, with follow-ups 10 and 11 to 8820fb09 (2026-12-20..21)

Same script and stack as `closure_c6dd04f7/README.md` (`gate/scripts/m52_closure_gate.sh`; disposable `m52_walk` on
`m49-gate-pg` 127.0.0.1:25432, recreated from the template at the start of the gate; synthetic POVU data; `PROVIDER_EGRESS=local`;
never the dev DB/Redis or the `fmcg-erp-system-*` / `povu-*` containers). This is a fresh full run after the social calendar
and ad campaign list batching fixes (42531141, 279593b9): every result file was rewritten by it.

Logs: `gate.log` (the full gate, ~19 h), `followup_gate.log` (follow-ups 10 and 11 on the same walk database, each between its
`candidate <sha> tree_dirty=[]` and `end tree_dirty=[] <sha>` lines). Follow-up scripts: `followup10.sh`, `followup11.sh`.

## Final state

| Part | Result | Code of the last run |
|---|---|---|
| Persona matrix (screens x controls x persona x en/sw/tr x desktop/mobile) | **73950 / 73950 PASS**; without result 0, orphan keys 0 (`followup_gate.log`, follow-up 11 audit) | 279593b9; the 296 cells retried in follow-up 10 at e8ae19bf, 4 of them again in follow-up 11 at 8820fb09 |
| Social / ads / audience matrix | **3270 / 3270 PASS** (`personas/SOCIAL_ADS_MATRIX.json`), social/ads a11y 204 PASS | 279593b9 |
| Scripted action flows (en/sw/tr x desktop/mobile) | **1488 / 1488 PASS** | 279593b9; FI-2a and FI-3 (12 cells) at e8ae19bf |
| Accessibility (axe + contrast) | **1524 / 1524 PASS** | 279593b9; VO-RA (5 personas, 30 cells) and SV-3 (6 cells) at e8ae19bf |
| Layout at 390 px | **702 pages, 0 offending** (`gate/layout/LAYOUT_390.json`) | 279593b9 |

Every start and end line is `tree_dirty=[]`; the drivers stamp `tree_dirty=false` on every cell.

## Runs

| Run | Candidate | What ran | Result |
|---|---|---|---|
| Gate | 279593b9 | everything | matrix PASS 73652, BLOCKED 294, FAIL 4 (retry: BLOCKED 294, FAIL 2); actions FAIL 9; a11y FAIL 2; layout 0; social/ads 3270 PASS |
| Follow-up 10 | e8ae19bf | FI-2a/FI-3 actions forced; matrix retry of the non-PASS rows; audit; VO-RA/SV-3 a11y forced | actions 1488 PASS, a11y 1524 PASS, matrix 73946 PASS + 4 BLOCKED |
| Follow-up 11 | 8820fb09 | matrix retry of the 4 BLOCKED rows; audit | **matrix 73950 / 73950 PASS** |

## What the follow-ups fixed (cause, then the change)

- **294 BLOCKED, pilot and retest screens** (`/dashboard/recipes/pilot` production.view/edit, `/dashboard/shelf-life/retest-queue`
  shelf_life.create): the records these rows need (a running pilot order, a retest) are created only by the action-flow fixtures,
  and the gate ran the matrix retry before the actions. The gate now runs the retry after the actions (e8ae19bf).
- **2 FAIL, P09 ESS apply leave** (422 "The selected dates contain no working days."): the driver picked one random weekday, which
  can be a public holiday. It moves to the next weekday and submits again, at most 5 tries (e8ae19bf).
- **5 FAIL, FI-2a** (503 "only local providers": checkout went to api.stripe.com): the seeded invoice is USD, and USD routes to
  Stripe once M60-CP has saved its (synthetic) keys. The payer now picks Pesapal on the payment page. Product fix found on the way:
  the payment page labelled a STRIPE option "Pesapal"; it says "Stripe" now (e8ae19bf).
- **4 FAIL, FI-3** ("backend state not found"): the readback built `/api/v1/sales/orders//<id>` from a POST to a trailing-slash
  route, and the list fallback no longer held the new order among 200. The slash is stripped (e8ae19bf).
- **2 FAIL a11y** (VO-RA desktop.sw "setup login failed: 2FA code refused"; SV-3 mobile.en chat response timeout): no code
  change; both cells PASS when run again in follow-up 10. The cause was not found, so they are recorded as transient, not fixed.
- **4 BLOCKED, owner pilot "Save measurements"**: the matrix looked for the control 0.7 s after opening the pilot row; the order's
  record arrives later under load. The reveal looks again for about 4 s (8820fb09).

Changes after 279593b9 are driver, gate-script and one payment-page label only (`frontend/e2e/*.mjs`, `m52_closure_gate.sh`,
`frontend/src/app/pay/[token]/page.tsx`); tsc, eslint and `next build` were clean for e8ae19bf, and the follow-ups ran on a fresh
Next build of their own candidate.
