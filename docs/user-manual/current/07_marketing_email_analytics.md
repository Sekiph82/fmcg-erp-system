# 07. Marketing, e-mail and analytics

## Purpose
Run e-mail campaigns with consent checks, design e-mails, capture leads (landing pages, lead forms), track engagement and website analytics, attribute revenue to sources, run account-based marketing, and review marketing, trade and loyalty programmes and reports.

## Who can use it
- CRM marketing pages (campaigns, designer, landing, lead forms, ABM, web analytics, deliverability): read with `marketing.view`, `marketing.edit`, `crm.view_all` or `crm.edit_all`; write with `marketing.edit`, `marketing.create` or `crm.edit_all`.
- E-mail campaign create, schedule, cancel: `crm.edit_all`. Approval request/decision: `marketing.edit` or `crm.edit_all`; the approver must differ from the requester ("A second editor must approve.").
- Marketing module (campaigns, promotions, segments, visits): permission pairs `campaigns`, `promotions`, `segments`, `customer_visits` with view/create/edit/approve.
- Reports: `reports.view` (create `reports.create`, datasets `reports.create` or `reports.admin`). Analytics dashboards: `sales`, `finance`, `inventory`, `production`, `procurement` view.
- Engagement (CRM > Engagement): `crm.view` or `crm.view_all`.

## Screens
| Area | Route |
|---|---|
| E-mail campaigns | CRM > E-mail campaigns (`/dashboard/crm/email-campaigns`) |
| E-mail designer | CRM > E-mail designer (`/dashboard/crm/email-designer`) |
| Engagement | CRM > Engagement (`/dashboard/crm/engagement`) |
| Website analytics | CRM > Web analytics (`/dashboard/crm/web-analytics`) |
| Journey attribution | CRM > Attribution (`/dashboard/crm/attribution`) |
| Account-based marketing | CRM > ABM (`/dashboard/crm/abm`) |
| Landing pages and A/B tests | CRM > Landing (`/dashboard/crm/landing`) |
| Website lead forms | CRM > Lead forms (`/dashboard/crm/lead-forms`) |
| Marketing campaigns, promotions, trade spend, surveys, visits, e-commerce, analytics | `/dashboard/marketing/...` |
| Loyalty, NPS, surveys, promotions, TPM | `/dashboard/loyalty`, `/nps`, `/surveys`, `/promotions`, `/tpm` |
| Analytics and reports | `/dashboard/analytics`, `/reports`, `/report-builder` |

## Send an e-mail campaign
1. Optionally build a design in the e-mail designer (blocks, desktop/mobile preview, test send to your own address, Publish freezes a version; edits create a new version).
2. In E-mail campaigns create a campaign: name, subject, body (placeholders `{contact_name}` and `{company_name}` only; others are refused), an active customer segment, the company, optional design, engagement tracking, optional A/B split (variant B subject/body/design) and send-time optimisation.
3. Preview audience shows addresses and how many have consent.
4. If approval is required (`MARKETING_EMAIL_APPROVAL_REQUIRED`), request approval; another editor approves. Without approval: "This campaign needs approval by a second editor before it is scheduled."
5. Send now / schedule. Only DRAFT or FAILED campaigns can be scheduled. A segment with no e-mail addresses is refused. The worker queues it within about a minute.
6. Statuses: DRAFT, SCHEDULED, QUEUED, FAILED, CANCELLED. Results show message statuses (QUEUED, SENDING, SENT, SUPPRESSED, FAILED) and converted customers (orders within 30 days after a send; one order can count for several campaigns). A/B result gives a verdict.

Safety rules: audience is limited to the campaign's company. Consent and suppression are checked when queuing and again right before sending; an unsubscribe in between wins. Unsubscribed, bounced and complained addresses are never mailed. One message per campaign and address (dedupe key). Every marketing mail carries a signed unsubscribe link and RFC 8058 one-click headers; the page only confirms on the visitor's click or POST. A daily direct-marketing send limit applies in the designer and ABM sends.

## Engagement, deliverability, tracking
- Engagement lists sent mails with opened, clicked, rates and "machine only" opens (scanner/proxy), plus unsubscribes in the period. Tracking pixel and link redirect are public endpoints.
- Mail feedback webhooks (bounce, complaint, unsubscribe) from Mailgun, SendGrid or a generic signed sender update suppression. Summary and an SPF/DKIM/DMARC DNS plan and checker are available as API (`/api/v1/deliverability`); there is no dedicated page for them in the menu.

## Web analytics, attribution, lead capture
- Website analytics: install snippet with a cookie banner (necessary / analytics / marketing); nothing is sent before the visitor chooses. Shows visitors, sessions, page views, top pages, first-touch sources, custom events, funnels, and a contact journey (only visitors linked after marketing consent).
- Attribution: first touch, last touch and linear models per source (journeys, opportunities, paying customers, repeat, revenue). Revenue is per currency, and the screen shows "reconciles with order totals" or a warning.
- Landing pages: variants with weights; a visitor always sees the same variant; a winner is named only with enough views and a significant difference.
- Lead forms: public link and iframe embed; spam trap, rate limit, recorded consent; creates CRM leads with source and campaign.
- ABM: account groups, key accounts, buying committee, coordinated campaign to committee members with approval.

## Other programmes (pages exist; details in their own screens)
Promotions (scheme statuses DRAFT, APPROVED, ACTIVE, EXPIRED, SUSPENDED, ARCHIVED; types such as BUY_X_GET_Y, PERCENT_DISCOUNT, BUNDLE), TPM trade promotion plans (DRAFT, UNDER_REVIEW, APPROVED, ACTIVE, CLOSED, ARCHIVED; budget, calendar, claims, ROI, settlement), loyalty, NPS, surveys, report builder (catalog, saved, schedules, dashboards, datasets, row-level security) and sales/finance/inventory analytics.

## Simulator vs live
- E-mail goes through the app's outbox and SMTP. In development a local Mailpit mail catcher receives mail; real delivery needs the owner's SMTP or mail provider (`SMTP_HOST` and credentials) and domain DNS. Not live-tested.
- Open, click, bounce and complaint events are exercised with the tracking endpoints and signed test events. Real Mailgun/SendGrid webhooks need the owner's account and signing keys (`MAIL_EVENTS_*`); activation-only.
- Website analytics and lead forms need the owner's public website domain to receive live traffic.
- Ad networks are covered in the audience and ads guides, not here.
