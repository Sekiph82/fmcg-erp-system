# Advertising

## Purpose
Plan and control paid campaigns on Meta, Google Ads, LinkedIn and TikTok from one place: reporting, a campaign builder that creates everything paused, second-person approval, spend caps and a live-change gate. It also logs ad performance by hand and tracks brand spend.

## Who can use it
- API (`/api/v1/ads`): read with `marketing.view`, `marketing.edit`, `crm.view_all` or `crm.edit_all`; write with `marketing.edit` or `crm.edit_all` ("Marketing editors only.").
- Approving a campaign, budget or resume: `marketing.approve` ("Approvers only (marketing.approve)."). The approver must not be the requester or the author: "A second person must approve (not the requester or the author)."
- Account caps, members and live activation: admins only ("Admins only.").
- Legacy drafts need a different editor to approve ("A second editor must approve.").

## Where to find it
- **CRM > Ads** tab (`/dashboard/crm?tab=ads`, page `crm/ads`): ad accounts, 30-day performance, legacy campaign drafts, link **Open campaign builder**.
- **Marketing > Ads** (`/dashboard/marketing/ads`): hand-logged ad performance (**+ Log Ad**) and links to the **Campaign builder** (`marketing/ads/campaigns`) and the **Advertising lifecycle** (`marketing/ads/lifecycle`).
- **Brand spend** (`marketing/brand-spend`): spend records with status filter and **Approve**.
- `marketing/ai-optimizer` only redirects to Marketing > Analytics.

## Main tasks
1. **Add an ad account** (Ads tab): pick Meta, Google Ads, LinkedIn or TikTok, account id, name, currency ("This account is already added." if duplicate). **Sync 7 days** pulls reporting; performance shows spend, clicks, conversions and cost per conversion, stored as the platform returns them (conversions follow each platform's own attribution).
2. **Set controls** (admin, campaign builder): daily cap, monthly cap (monthly cannot be below daily), members. Without both caps a campaign cannot be approved: "An admin must set this account's daily and monthly spend caps first." A tree above the cap is refused before any provider call ("Daily budgets on this account would total ..., above the daily cap ...").
3. **Create a campaign** (builder, **New**): name, objective, daily budget, start date, targeting, ad text; **Create paused draft**. Objectives offered: Meta awareness/traffic; Google search/display/demand gen; LinkedIn brand awareness/website visit; TikTok reach/traffic. Tree levels are Meta campaign, ad set, ad creative, ad; Google budget, campaign, ad group, responsive search ad; LinkedIn campaign group, campaign, creative; TikTok campaign, ad group, ad. Minimum daily budgets are enforced (TikTok 50, LinkedIn 10 USD). A global guardrail also caps each draft (`ADS_MAX_DAILY_BUDGET`, default 50 in account currency).
4. **Validate**: uses the platform's validate-only call where one exists, otherwise "Passed local checks".
5. **Request approval**; an approver with `marketing.approve` clicks **Approve** or **Reject**. Approval is bound to the budget version and payload; changing either makes it superseded.
6. **Submit (paused)**: objects are created paused (Meta/Google PAUSED, LinkedIn DRAFT, TikTok DISABLE). Nothing goes live on submit.
7. **Edit budget** creates a new budget version that needs approval. **Request resume approval**, then **Resume**; **Pause** is allowed at any time and only reduces spend. **Reconcile** reads the provider state back; an unknown outcome is never re-sent blindly ("The previous attempt has an unknown outcome: reconcile first").
8. **Lifecycle page**: tree of account, campaign, ad set, ad; per-node status, schedule edits (**Request edit**, second person approves, **Apply**), **Read back** from the provider, reporting window and **Sync reporting**.
9. Video and image assets (Meta video, TikTok video/image, LinkedIn post) can be registered for an account; provider review rejection reasons are stored on the ad node and shown. Unsupported formats are not offered ("Not offered:" with reason).

## Statuses
Tree: DRAFT, PENDING_APPROVAL, APPROVED, SUBMITTING, PARTIAL, UNKNOWN, PAUSED, ACTIVE, RESUME_SENT. Approval: PENDING, approved, rejected, SUPERSEDED. Provider status is shown as read back, with "read-back differs" when it differs from intent. Mode per tree: LIVE or SIMULATED (kept for the tree's life: a simulated tree is never pushed live). Brand spend: approval status with **Approve**.

## Simulator vs live
- Live mutation is off by default. A campaign is LIVE only if all of these hold: `PROVIDER_EGRESS=live`, `ADS_LIVE_MUTATIONS` on, an admin activated the account, and provider credentials are configured. The controls panel lists which switch is off. Otherwise the tree is SIMULATED: with local egress and credentials the real adapter calls the local simulator; without credentials nothing is sent and ids are synthetic (SIM-...).
- Meta Marketing API, Google Ads API, LinkedIn Marketing API and TikTok Business API adapters are tested only against local simulators (including Google partial failure, Meta/TikTok review rejection, LinkedIn version header). No real ad account or token exists yet: using them live needs the owner's accounts and credentials, LinkedIn Standard tier (Development tier writes are refused), and a recorded successful run. Not live-tested.
- Provider throttling (429) is parsed for a retry time in the adapter; the campaign pages show the error text, and a separate retry time display was not verified.
- Legacy drafts are never published; use the campaign builder.
