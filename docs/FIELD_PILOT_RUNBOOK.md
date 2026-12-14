# Field pilot runbook (Kenya)

How to run the first field pilot of the field app (`/dashboard/field`) with a small group of reps, and how to read what the
phones report. The pilot itself is run by the owner's team in Kenya; this page is the checklist. Synthetic data rules do not
apply to the pilot: it runs on the real server with real users, so follow the production rules (no test accounts left behind,
no shared logins).

## What the app measures on its own

Every rep's phone measures each field screen and sends the numbers to the server in batches (once a minute, when the app is
hidden, and when the network comes back). Nothing is sent for screens that were shown from the copy kept on the phone; those
are only counted.

| screen name | from | to |
|---|---|---|
| App opened (with download) | the browser starts loading `/dashboard/field` (link, reload, home-screen icon) | the rep's own data is on screen |
| Field app after sign-in | the field app starts after the sign-in page | the rep's own data is on screen |
| My route | the route tab opens | the stops are listed |
| Order screen | the Order tab of a stop opens | the product list with prices is shown |
| Collect screen | the Collect tab of a stop opens | the open invoices are shown |
| My collections / My deliveries / Outlet audits | the tab opens | its list is shown |
| Send visit / Send order / Send collection | the rep presses send (with network) | the server answered |

With each timing: KB over the network, number of requests, and the network type the phone itself reports (slow-2g, 2g, 3g, 4g)
with its downlink and round-trip estimate. iPhones (Safari) do not report a network type: those rows show "not reported".
Timings are kept 60 days on the server and then removed by the daily job.

## Where to read it

Field team page (`/dashboard/field/supervisor`, needs the `field.supervise` permission) → **Phone speed**. Per screen and network:

* **Times / Phones**: how many timings, from how many phones.
* **Typical**: the median time. **Slowest 10%**: the 90th percentile (red when over the guide).
* **Avg KB**: data used per screen. **Over guide**: how many were slower than the guide for that network.

Guides (same as the laptop slow-network test, P-3): **4G 3 s, 3G 8 s, 2G 20 s** per screen. API: `GET /api/v1/field/timings?days=7`.

## Before the pilot (week before)

1. Server sized and checked with the server perf kit (`backend/perf/server_kit/README.md`) on the Kenya server; keep its report.
2. Pick 5–10 reps on different routes: at least two in areas with weak coverage (2G/3G), at least one on a moto route.
3. Each rep has their own login with the field rep role, a `SalesRep` linked to that login, and a route with stops. Check on
   the Field team page that each appears with their outlets.
4. Phones: Android with Chrome where possible (so the network type is reported). Open the field app once **on good network**,
   sign in, choose the rep's language (English / Kiswahili), and add it to the home screen. The first opening downloads the
   app and the rep's prices and invoices for every stop; later openings and offline work use that copy.
5. One supervisor login with `field.supervise` for the pilot lead.

## Each pilot day

| when | who | what |
|---|---|---|
| morning, on good network | rep | open the app on My route: with network it keeps every stop's prices and open invoices on the phone for the day |
| during the day | rep | normal work: check-in, order, collection; no special steps |
| evening | pilot lead | Field team → Phone speed (Today): any screen with red "Slowest 10%"? Which network? Which phones (compare with Rep compliance)? |
| evening | pilot lead | anything queued but not sent? Reps see "… saved on this phone, waiting for network" at the top of the app (with a Send now button); it must disappear once they are on network |

## Offline drill (once, day 2 or 3)

With one rep, in an area with no network (or airplane mode): check in, take an order, record a cash collection. The app shows
"saved on this phone" and the receipt code for the collection. Back on network, within a minute the queue is empty, the visit
and order are dated at the time they were done, and the customer sees the collection with the same receipt code under their
own portal account. If the server refuses something, the app shows "The server refused work saved on this phone" with the reason; report it with the time and phone.

## What counts as a problem

* A screen's **Slowest 10%** over the guide on 3G/4G for more than one phone, two days running.
* **Avg KB** for a screen far above the laptop test (about 20–25 KB per screen after the first opening; the first opening on a
  new phone is about 300 KB in English and about 700 KB in Kiswahili/Turkish, once).
* Work waiting on a phone that does not go out after the rep has had network for 10 minutes.
* "App opened (with download)" over 20 s on 2G for phones that already opened the app before (the first opening on a weak
  network is slower by design: about 23 s on 2G in Kiswahili in the laptop test).

## What to send back after the pilot

1. The Phone speed table for the whole pilot (`?days=` with the pilot length, or a screenshot per day).
2. The list of reps/phones with phone model and network operator.
3. Any refused or stuck work (time, rep, screen, the message shown).
4. The reps' own words: which screen felt slow, where.

These go into the deployment decision together with the server perf kit result (P-1) and the laptop lower-bound runs (P-2).
