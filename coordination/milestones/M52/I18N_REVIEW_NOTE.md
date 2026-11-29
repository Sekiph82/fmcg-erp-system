# M52 localization remainder: status and native-speaker review note

Date: 2026-11-27 (M52.S01.T008 carried item from M51.S01.T008).

## Done

- 140 `<option>` elements that had no `value` (their text was submitted as data) now carry an explicit `value` equal to the old text. Their visible text goes through `enumLabel()` (`frontend/src/lib/enum-labels.ts`), a map of raw enum codes (PENDING, HALF_DAY, NATURAL_GAS ...) to `tx()` literals; unknown codes (departments, categories) pass through unchanged. English output is identical; Kiswahili and Turkish show translated text, and the API still receives the English code.
- Single-word labels: month and weekday arrays (`MONTHS_SHORT`, `DAYS_SHORT`, `DAYS_LONG`), about a dozen `cond ? "Yes" : "No"` style values (Yes/No/Enabled/Disabled/Never/Unavailable/Excellent/Good/Fair/Poor/Stockouts/None/Me/Assigned) and the new accessibility strings are wrapped; about 100 catalog entries added with Kiswahili and Turkish text.
- The note's "about 379 single-word labels" was a rough count; an AST scan of `src/app/dashboard` and `src/components` found the real remainder to be the items above. What is deliberately left English: acronyms and codes (KES, SKU, UOM, GTIN, CSV, HTTP, OEE, kWh ...), brand names (M-Pesa, WhatsApp, Slack, Shopify ...), comparison literals (`compared_in_code`, 12), API payload literals (4) and literal-typed props (6) listed in `frontend/scripts/i18n-codemod.skip.json`, and non-staff public pages that use the separate `t()` catalogs or none (`app/supplier`, `app/forms`, `app/addin`, `app/verify`, `components/site/*`).
- Update 2026-11-29:
  - **Backend refusal texts** are localized through `backend_messages.json` (en, sw, tr), shown by `txApi()` on the frontend.
  - **PDF:** the only PDF the system generates is the e-signature snapshot. It now keeps Turkish text readable (letters the built-in font lacks fall back to their base letter instead of "?"). The snapshot's content is the approved document text itself, not UI text, so there is nothing to translate in it.
  - **CSV exports (about 24 endpoints): column headers stay as stable field names in English, by design.** They are data files: the same headers are read back by imports, spreadsheets and integrations, and a header that changes with the user's language breaks that. The backend also has no notion of the user's language (translation happens in the browser). Values inside the files (names, notes) are whatever language the data was entered in. If a customer needs translated headers for a printed report, that should be a report layout, not the data export.

## Needs a native speaker before any customer sees it

The Kiswahili and Turkish catalogs (15,833 keys in `staff_ui.json`, 530 in `backend_messages.json`) are machine-assisted. Ask one Kiswahili and one Turkish speaker who know FMCG/ERP vocabulary to review, in this order:

1. Finance and HR terms (payroll, PAYE/NHIF/NSSF labels, leave types, journal and ledger words).
2. Status and enum labels added in this task (`enum-labels.ts`: attendance, leave, certification levels, steam fuels, supplier status).
3. Short labels where one English word has several meanings (Plan, Lot, Model, Terminal, Transfer, Segment, Net, Trend).
4. Weekday and month abbreviations (sw: Jtt, Jnn, Jtn, Alh, Ijm, Jms, Jpl).

Open item that needs the coordinator's browser: the email-designer walkthrough in Kiswahili and Turkish.
