# 05. Audience management

## Purpose
Build lists of customers (audiences) from CRM, customer-master and order data, see who is in them, and, where allowed, share a hashed copy with ad platforms. Also covers enrichment of customer data, customer-success health, conversation insights and sensitive-field protection.

## Who can use it
- Audiences: read with `marketing.view`, `marketing.edit`, `crm.view_all` or `crm.edit_all`. Create, change, recompute, delete, export and upload need `marketing.edit`, `marketing.create` or `crm.edit_all` (otherwise "Marketing editors only.").
- Ad-platform sync: same read/write rights. Approving a sync needs `marketing.approve`, and the approver must not be the requester or the creator.
- Customer data hub and customer intel (success page): `crm.view`, `crm.view_all` or `crm.edit_all`; settings and alerts changes are restricted to `crm.edit_all` holders.
- Sensitive data: everyone with CRM access sees masked values; seeing real values needs `data.view_sensitive`. Classifying fields needs `roles.manage` ("Only administrators classify fields.").
- Conversation insights: agents see their own, managers (`crm.view_all`/`crm.edit_all`) see all and are the only reviewers.

## Screens
| Screen | Route |
|---|---|
| Audiences | CRM > Audiences (`/dashboard/crm/audiences`) |
| Ad platform sync | link on the Audiences page (`/dashboard/crm/audiences/sync`) |
| Prospecting and customer data | CRM > Data hub (`/dashboard/crm/data-hub`) |
| Customer success | CRM > Success (`/dashboard/crm/success`) |
| Conversation insights | CRM > Insights (`/dashboard/crm/insights`) |
| Sensitive data | CRM > Sensitive (`/dashboard/crm/sensitive`) |
| Customer segments (older, manual) | Marketing > Segments (`/dashboard/marketing/segments`) |

## Build an audience
1. Open Audiences. Enter a name.
2. Under "Include customers where ALL of these hold", add conditions (field, operator, value). Optionally add "Exclude customers where ANY of these hold" conditions. Up to 20 conditions per part.
3. Fields: channel, city, country, region, segment, customer_type, lifecycle, orders_90d, days_since_last_order, plus website behaviour (visited_path, web_event with a day window of 1 to 400) and intent_score. Operators: eq, ne, in, not_in, gte, lte, empty, not_empty (web fields have their own operators).
4. Keep "Members need marketing consent" ticked (recommended). Then only addresses with marketing consent SUBSCRIBED become members.
5. Click Preview: shows member count, how many matched but are blocked (no consent or no e-mail), and up to 10 sample names. Click Save audience to store and compute it.
6. Row actions: Recompute, Similar customers, Hashed export, Upload to Meta, Upload to Google, Delete.

Refusals: "Add at least one condition." / "Unknown field or operator" (422); "An audience with this name exists." (409).

"Similar customers" is a local explainable score against the audience profile. It is labelled as not a platform lookalike.

## Sharing with ad platforms
- Hashed export (CSV of SHA-256 hashed e-mails) and the quick Upload buttons (Meta, Google) work only when the setting `AUDIENCE_EXPORT_ENABLED` is on. Off: export answers "Audience export is switched off..." (403) and upload answers NOT_CONFIGURED and sends nothing.
- The sync screen offers the full lifecycle for Meta, Google (Data Manager API), LinkedIn and TikTok: 1. choose segment and ad account, 2. syncs (create, preview of the add/remove difference, request approval, approve, sync, poll status, reconcile, delete), 3. consent withdrawal, 4. conversion upload and what each platform supports. Meta also offers a platform lookalike request.
- Only consented, non-suppressed members are sent, re-checked at sync time. Consent withdrawal removes the member from every synced audience in the next run and puts the address on a suppression list, so it cannot be added again. Removal never needs approval.
- Minimum list sizes shown on screen: Meta 100 (advisory), Google 1,000 (advisory), LinkedIn 300 (advisory), TikTok 1,000 (blocks the sync when not met).
- Offline conversions (won deals, paid invoices, consented e-mails only, hashed): "Send to Meta CAPI" / "Send to Google". LinkedIn and TikTok conversion upload are not implemented.

## Data hub (CRM > Data hub)
Authorized data sources (name, licence note, why we may use it), find prospects by keywords (existing customers are left out; nothing is contacted automatically), preview a draft and propose a first e-mail (needs approval by a colleague), research and enrich a customer (sourced values can be applied, rejected or marked verified), and business card to contact (paste text or scan a JPEG/PNG up to 4 MB; the picture is not kept; you must confirm you checked every field and have the holder's permission).

## Customer success, insights, sensitive data
- Success: customer list with health, churn risk and buying intent, alerts you can acknowledge, "Train churn model". Without a trained model the risk uses an ordering-rhythm rule and is marked low confidence.
- Insights: findings are quotes from consented calls and from chats handled by a person (the feature must be switched on with `CONVERSATION_INTELLIGENCE_ENABLED`). Status: waiting for review, reviewed, rejected; managers can add a coaching note.
- Sensitive: classify customer/contact fields (for example tax id, phone, e-mail, address, credit limit) as sensitive with an optional retention period of 30 to 3650 days; sensitive values show masked (for example "•••123"). "Reveal one value" is audited. A second block sets per-role hidden or read-only fields.

## Simulator vs live
- Meta, Google, LinkedIn and TikTok audience and conversion calls are verified only against a local simulator. Real platform lists need the owner's ad accounts and credentials, plus all of: `AUDIENCE_EXPORT_ENABLED`, `ADS_LIVE_MUTATIONS`, `PROVIDER_EGRESS=live`, an admin activating the ad account, and configured credentials. Otherwise syncs run as SIMULATED and are stored apart from LIVE. Live behaviour has not been tested.
- External prospect data provider and business-card OCR: activation-only unless the owner configures a provider; the screen shows the active provider.
- The audience rules, preview counts, consent filtering, hashing and local similarity score work fully inside the app.
- Marketing > Segments is the older manual segment list (name, type, active flag); it is separate from rule-based audiences.
