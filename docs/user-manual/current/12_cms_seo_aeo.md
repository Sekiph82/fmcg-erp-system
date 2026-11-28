# CMS, SEO and AEO (current behaviour)

## Purpose
Run the POVU website and blog (pages, blog posts, dynamic table pages, translations, redirects, calls to action), check search and answer-engine readiness, manage controlled brand/label assets and employee business cards.

## Who can use it
- Website & blog: `marketing.view` opens the screen. Create/edit needs `marketing.create` or `marketing.edit`; approving, publishing, making a table or media public, or gating access needs `marketing.approve` (superuser also passes). Refusals: "You do not have permission for this content action." / "Marketing edit permission is required."
- Review rule: the person who submitted a page cannot approve it ("A different person must review this page").
- SEO, AEO and visitor verification (SEO pro): reading uses marketing view rights; changes need the write permission. A sitemap submission to Google needs a second approver.
- Brand assets: any signed-in user; each approval stage is decided in order.
- Business cards: managing cards needs `hr.cards_manage`; "My card" is for any employee.

## Screens
| Screen | Route |
|---|---|
| Website & blog (sites, pages, blog, tables, redirects, CTAs, media) | Marketing > Website (`/dashboard/marketing/website`) |
| SEO, AEO and visitor verification | Marketing > SEO pro (`/dashboard/marketing/seo-pro`) |
| Media studio (images, jobs, storage) | Marketing > Media studio |
| Brand Asset Management | `/dashboard/brand-assets` and asset detail |
| Public site | `/public/cms/site/{key}/page`, `/blog`, `/sitemap.xml`, `/robots.txt`; podcast feed `/podcast/{show}.xml` |
| Public business card | `/public/cards/{slug}` (+ `.vcf`, photo) |

## Main tasks
**Publish a page or post.** Website > "Create site" (key, languages) > create a "Page", "Blog post" or "Dynamic (table)" page > edit > "Save draft" > "Submit for review" > a different approver clicks "Approve" (or "Send back") > "Publish". Each publish keeps a version; "Roll back to this" restores an earlier one and "Unpublish" takes the page off the site. "Preview" has Desktop / Phone views.
**SEO check.** On a page click "Run SEO audit": it reports title/meta, canonical, indexability, FAQ block, translations (hreflang) and similar checks. "Run AEO check" audits answer-engine readiness.
**FAQ / structured data.** A page with an FAQ block outputs `FAQPage` JSON-LD; other schema.org data is generated from the page. Each page may set canonical, keywords and noindex.
**Translations.** Create a translation (draft linked by hreflang, state NEEDS_REVIEW; optional AI draft), then "Mark translation reviewed".
**Redirects and CTAs.** "Add 301" redirects; save call-to-action buttons; an A/B test on a CTA can be switched to adaptive ("Switch to adaptive") or stopped ("Stop and keep the leader").
**Tables.** "Create table" (needs at least one column of text, number, url or image), "Edit rows", "Save rows"; publishing a table makes its rows public (approver action). Row slugs must be unique.
**Audio/video.** Upload media; "Narrate (audio)" produces an audio version of a page.
**Search Console.** SEO pro > Google Search Console: "Connect (read-only)" (or with sitemap submission), "Load properties", "Search analytics" (pages past 25,000 rows via row limit and start row), "Inspect URL", sitemap status. Per-site Search Console data is also available for the website. Crawls: add an authorised site (you must confirm you own it or may audit it), crawl, "Compare with previous" (two crawls of the same site), Core Web Vitals, keyword import (CSV), AEO prompt sets ("Run now").
**Brand assets.** "Upload Brand Asset", then approval stages in order: R&D, Regulatory, Marketing, Print. Each stage Approve or Reject; a new version can be made, and a BOM change can be flagged on the asset.
**Business cards.** HR edits a card (photo, publish, revoke, republish) and can download all QR codes as a zip.

## Statuses
- Page: DRAFT, IN_REVIEW, APPROVED, PUBLISHED, ARCHIVED. Kind: PAGE, POST, DYNAMIC. Access: PUBLIC or MEMBERS. Translation: SOURCE, NEEDS_REVIEW, REVIEWED, STALE.
- Site domain: LOCAL_ONLY or DNS_PENDING.
- Brand asset: DRAFT, IN_REVIEW, APPROVED, REJECTED, ARCHIVED, PRINT_READY.
- Search Console data: OK, NOT_CONFIGURED, or STALE (last stored snapshot when Google is unavailable).

## Rules and limits
- Only the live version of a PUBLISHED page is served; drafts, reviews and archived pages answer 404. Editing reviewed content sends it back to review.
- Members-only pages answer 401/403 and carry noindex; noindex pages are left out of the sitemap.
- A closed business card (revoked or employee left) and an unknown slug give the same answer.
- Media upload: allowed types mp4, m4v, webm, m4a, mp3, ogg, wav; maximum 200 MiB ("Media over 200 MiB"); the file content must match its extension ("The file content is not the media type its name says"); it is virus-scanned and rejected if infected or, when the scanner is configured, unavailable ("The file was rejected by the malware scanner ...").
- Brand asset stages: "An earlier approval stage is still open." and "This stage was already decided."

## Simulator vs live
- Pages, blog, sitemap, robots, JSON-LD, redirects, translations, media checks and brand assets all work in the app. Sites are LOCAL_ONLY until a real domain and DNS exist (owner activation).
- **Google Search Console:** tested against a local simulator. It needs the owner's Google account and OAuth client; until then it reads NOT_CONFIGURED and no data is shown.
- **Virus scanning** needs a ClamAV host (`DOCUMENT_CLAMAV_HOST`); without it the scan result is not enforced as fail-closed.
- **AI translation/narration, image generation and AEO prompt runs** use the AI provider settings (mock unless the owner adds keys); crawls and Core Web Vitals lab runs are tested against local test sites only.
