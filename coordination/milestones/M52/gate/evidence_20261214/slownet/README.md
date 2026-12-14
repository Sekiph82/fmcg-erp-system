# P-3 slow-network test of the field screens, 2026-12-14

Kenya deployment plan P-3: a field rep signs in on a phone and works one stop (route, check-in, save visit, order with the price list,
send order, collection tab), then opens the app again later (warm). Run on three network profiles and in two languages.
Script: `frontend/e2e/m52-field-slownet.mjs`, walk stack (synthetic POVU data), mobile viewport 390x844.

* Throttling is Chromium's network emulation (CDP `Network.emulateNetworkConditions`): it adds latency and caps bandwidth per
  request. It models a mobile link; it is not a radio, packet loss is not simulated, and the server is a laptop on localhost.
* Profiles: 4G = DevTools "Slow 4G" (9 Mbit/s, 170 ms RTT), 3G = DevTools "Fast 3G" (1.6 Mbit/s down, 750 kbit/s up, 562 ms RTT),
  weak 2G = WebPageTest "2G" (280 kbit/s down, 256 kbit/s up, 800 ms RTT).
* `ms` = action until the text the rep needs is on screen (sign-in page: until every file has loaded). `usable ms` = until the
  sign-in button reacts (React attached). KB = encoded bytes over the link, from the browser's own network events.
* Guide used to flag rows (not a product budget): 4G 3 s, 3G 8 s, 2G 20 s per screen. A step over 90 s fails the run.

## Finding and fix

Before: every page, the sign-in page included, downloaded one 1.35 MB (gzip) script holding the staff translation catalogues of
all three languages (`staff_ui.json` 2.8 MB + `backend_messages.json` 1.25 MB, bundled whole). On 2G the sign-in button reacted
only after 40.5 s. Every other field screen was already fast (at most 4.2 s on 2G, about 20-25 KB per screen).

Fix: `frontend/scripts/i18n-split.mjs` writes one catalogue file per language (next.config.mjs runs it before every build), and
`src/lib/i18n/core.ts` loads only the phone's language on demand (English needs none: its texts are the keys). The service worker
keeps the file, so the app stays in Kiswahili offline (`field_offline_sw.log`, screenshot `field_offline_sw.jpg`).

| | sign-in page KB | 2G: button usable | 2G: all loaded | 3G: button usable | 3G: all loaded | 4G: all loaded |
|---|---|---|---|---|---|---|
| before, English | 1354 | 40.6 s | 43.8 s | 8.1 s | 10.7 s | 3.3 s |
| before, Kiswahili | 1354 | 40.5 s | 43.8 s | 8.2 s | 10.7 s | 3.3 s |
| after, English | 298 | 10.2 s | 13.7 s | 2.9 s | 5.5 s | 2.3 s |
| after, Kiswahili | 697 | 10.2 s | 23.2 s | 3.0 s | 6.0 s | 2.3 s |

The sign-in page is the only first-visit cost: after it, the route opens in 3.2-4.1 s on 2G (cold) and 2.7-3.6 s (warm), the
order tab with prices in 1.9 s, a visit or order is sent in about 1 s. Kiswahili on 2G is still over the 20 s guide for the
first visit only (the button works at 10.2 s and the page shows English until the Kiswahili file arrives); a smaller Kiswahili
file per screen area would cut it further.

## Files

* `before/<lang>/`, `after/<lang>/`: `table.md` (all steps), `result.json` (raw), `run.log`, 2G screenshots of sign-in and route.
  "before" = build of 98cfa62b (catalogues bundled), "after" = this change; same script for both.
* `field_offline_en_*`: `e2e/m52-field-offline.mjs` on the new build (visit, order, collection offline, sent in order, receipt in
  the portal): PASS.
* `field_offline_sw.*`: `e2e/m52-field-offline-sw.mjs`, Kiswahili phone, offline reload keeps Kiswahili: PASS.

## Follow-up found by the full walk run (same day)

Loading the language file on demand made the dashboard re-key itself when the Kiswahili/Turkish file arrived, so anything typed
or selected before that was lost (walk run 6). Fixed in `DashboardShell.tsx`: until the file is there the dashboard shows
"Loading…", and it is keyed by the language whose file has arrived (`shownLocale()` in `core.ts`; `lx()` lists likewise never
cache English under a language still loading). Re-run on the final build, Kiswahili, all three profiles: `build21_sw/` — same
figures (2G sign-in usable 10.3 s, all loaded 23.2 s; route 3.0 s cold / 2.7 s warm; order tab 1.4 s), PASS. Offline Kiswahili
reload on the final build: `field_offline_sw_build20.*`, PASS. The field route's visit result now shows in the rep's language
("✓ Imetembelewa, hakuna agizo"; before it was the raw code in English).
