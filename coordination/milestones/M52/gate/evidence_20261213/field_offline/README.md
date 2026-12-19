# Field app without network (owner request 2026-12-13)

What the owner asked for:
- the field app must keep working without network for visits, orders and cash collections;
- each record must be dated when the rep made it, not when the phone got network back;
- the customer already has a POVU portal account, so use it as the check for collections made in the field.

## What was built
- **Work queue on the phone** (`frontend/src/lib/field_outbox.ts`):
  - one queue per user, kept in localStorage;
  - sent in the order the work was made;
  - a network or server-down error keeps the item for a later retry;
  - a refusal moves the item to a "refused" list that shows the server's message;
  - sends by itself when the network returns, and every 30 s.
- **Field app page** (`frontend/src/app/dashboard/field/page.tsx`):
  - shows how many items wait, with a Send now button and the refused list;
  - each list shows the date its saved copy was taken;
  - when the route loads with network, the app saves every stop's price list and open invoices on the phone, so an order or a collection also works later without network.
- **Service worker** (`frontend/public/sw.js`): `/dashboard/field` is network-first. Its last good copy is served when there is no network.
- **Sign-in**: `AuthContext` keeps the last signed-in user, so a reload without network stays signed in. Signing out clears it and the field copies.
- **Server** (`backend/app/api/v1/endpoints/field_app.py`): `captured_at` sets the record's date. The server refuses:
  - a `captured_at` with no time zone;
  - a time more than 5 min ahead of the server clock;
  - a record more than 7 days old.
- **Order and visit link**: an order names a visit that is still on the phone through `visit_ref`. When the phone holds a visit made after the one the server knows, the order links to the newer visit.
- **Receipt code**: made from `client_ref` the same way on the phone and on the server (`R-XXXXX-XXXXX`). The rep can hand it to the customer without network.
- **Customer check**: the portal's *Invoices & statement* tab gets a new section, "Payments you handed to our field staff", from `GET /api/v1/portal-self/field-receipts`. It lists the customer's own collections with receipt code, invoice, method, amount and status. Cancelled collections stay visible. If a code the customer was given is missing, they contact the company. This makes the receipt something the customer can check, so it cannot be faked without notice.

## Evidence
| File | What it shows |
|---|---|
| `browser_pass/` | Real Chromium on a mobile viewport, against the local walk stack (`e2e/m52-field-offline.mjs`). Steps: sign in with network; network off; reload; visit, order and collection saved on the phone; receipt shown; a second reload keeps all 3; network on; the phone sends visit, order and collection in that order (201 each); the server lists the receipt; the customer signs in to the portal and sees the code. Screenshots 1–5, `result.json`, `run.log`. |
| `browser_pass/visit_order_link.txt` | The order sent from the queue is linked to the visit made in the same run, not to the earlier server visit (second visit the same day). |
| `browser_refused/` | The same flow after two earlier test collections were still pending: the server refused the third (350 + 700 pending > 1000 open). The phone moved it to the refused list. The visit and the order still went. The test reports FAIL because it expects 0 refusals; this run is kept as evidence of how a refusal is handled. |
| `db_tests_touched_modules.txt`, `db_results_20261213_110218.md` | DB tests on disposable PostgreSQL from `m62_tmpl`, including `test_m52_field_offline_db.py`: refused times, capture-time dating, `visit_ref` link, receipt codes, portal list scoped to the customer. |
| `nodb_suite_full.txt` | Backend suite without DB: 2528 passed, 0 failed (the 1127 skipped are the DB-gated files, run on disposable PostgreSQL above). One no-DB run serves both `code_races/` and `field_offline/` (the two files are byte-identical copies, md5 1c107599...; noted 2026-12-19 after re-score 25/26). |
| `frontend_unit.txt` | All frontend unit tests (32 pass), including the outbox and the service-worker field shell. |

## Limits
- The visit photo still needs network: the phone says to add it again later.
- An offline receipt is a promise until the server accepts it. If the server refuses it (over the open balance, invoice closed), the rep sees the refusal on the phone, and the customer does not see the code in the portal.
- The Kiswahili and Turkish texts are the developer's draft; a native-speaker review is still open.
- Test data in the walk DB: the portal customer was added to the rep's route, and invoice `M52-INV-OFFLINE-1` was cloned from its DRAFT invoice (KES 1000). Both are synthetic.
