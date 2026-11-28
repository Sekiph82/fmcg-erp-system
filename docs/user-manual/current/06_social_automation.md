# 06. Social automation

## Purpose
Plan, approve and publish organic posts to company social channels, read comments and mentions in one inbox, draft brand-safe copy with the content studio, and manage member-only media. Networks: Facebook Page, Instagram, LinkedIn, TikTok, X, YouTube.

## Who can use it
- Social (CRM > Social): read with `marketing.view`, `marketing.edit`, `social_media.view`, `crm.view_all` or `crm.edit_all`; write with `marketing.edit`, `social_media.edit` or `crm.edit_all` ("Marketing editors only.").
- Content studio: `marketing.view` to read; `marketing.create` or `marketing.edit` to write and submit drafts; `marketing.approve` to manage brand profiles and decide reviews.
- Members and media (CMS): see the website/CMS guide for its permission codes.

## Screens
| Screen | Route |
|---|---|
| Social (channels, posts, calendar, inbox) | CRM > Social (`/dashboard/crm/social`) |
| Content studio | Marketing > Content studio (`/dashboard/marketing/content-studio`) |
| Social media activity log | Marketing > Social media (`/dashboard/marketing/social-media`) |
| Influencers | Marketing > Influencers (`/dashboard/marketing/influencers`) |
| Members and media | Marketing > Members media (`/dashboard/marketing/members-media`) |

The Social media and Influencers pages are plain records: a manually logged activity list (platform, type, impressions, reach, engagements, clicks, saves) and an influencer directory (platform, handle, followers, engagement %, region, status). They do not publish or fetch data.

## Publish a post (CRM > Social)
1. Add a channel: network, channel id, name, time zone (default Africa/Nairobi), optional listening, network options.
2. Create a post for a channel: text, optional link, media (must be public https URLs), alt text, schedule time. The screen shows, per network, which formats exist (text, link, photo, multi-photo, video, reel, story and so on) from the capability matrix. A format a network does not offer through its API is shown unavailable with the reason; use Export to post it by hand.
3. Request approval (draft becomes PENDING). A second editor approves or rejects ("A second editor must approve." for the author or requester). Editing approved content makes a new version that needs approval again.
4. Submit now, or let the scheduled time pick it up. Only an approved post of the current version can be submitted.
5. Use Refresh to re-read provider status, Cancel, Retry (failed approved posts), Export (manual route) or Release (an UNKNOWN post that a person confirmed is not on the network).

TikTok extra: the creator-info query supplies allowed privacy levels; you choose privacy and explicit consent options per post. Until the TikTok app is audited (`TIKTOK_APP_AUDITED`), posts can only be private (Only me). Pulled video URLs must be under a verified URL prefix.

Per-post insights (metrics) can be refreshed where the network API supports them.

## Post statuses
DRAFT, PENDING (waiting approval), APPROVED, SUBMITTING, SUBMITTED, PROCESSING, PUBLISHED, FAILED, CANCELLED, EXPORTED, UNKNOWN.
- A post becomes PUBLISHED only after the network confirms the final state (Instagram: container FINISHED, then publish; TikTok: publish status PUBLISH_COMPLETE; a TikTok submission id alone is not "published").
- UNKNOWN means no answer or a server error on a mutating call. It is never resubmitted automatically; check the channel, then Release or reconcile. A post not final after `SOCIAL_PUBLISH_TIMEOUT_MINUTES` (30) becomes UNKNOWN.
- Cancel messages: "Already published; delete it on the network itself." and "The outcome is unknown; reconcile it (or check the channel) first."

## Inbox (comments and mentions)
Items arrive only from channels with listening switched on: through signed Meta webhooks, or by CSV import for other networks. No scraping. Each item shows sentiment and topic tags with the words that caused them (an aid, not a verdict). Assign, change status, suggest a reply, request and approve a reply (approver must differ from the requester), mark author opt-out, and apply retention (default 365 days). Replies are posted only where the network allows it; otherwise the row shows the operation unavailable with a reason.

## Content studio
1. Create a brand profile: voice, banned words, terminology (wrong = right), claim words, approved evidence (one per line: id | fact | source; claims must cite [E:id]) and a monthly AI budget (0 = rules only).
2. New draft: pick profile, channel, template, brief (at least 10 characters, for example "Launch POVU AllClean 1 L (POVU-ALC-1L) for Nairobi shops").
3. Status flow: DRAFT, IN_REVIEW (Submit for approval), APPROVED or REJECTED. A different person must approve; error findings must be resolved first. Only drafts can be edited; edit makes it DRAFT again.
4. Remix creates one draft per chosen channel, each needing its own approval. "Add to page draft" copies to a website page draft. "Generate image" stores a draft creative in the asset library; it cannot be used in e-mail, social or the website until approved there.
Nothing is published from the content studio.

## Simulator vs live
- All six networks are tested only against local simulators. Real posting needs the owner's developer apps, tokens and approvals, plus `SOCIAL_PUBLISHING_ENABLED` and the network token (Meta page token, LinkedIn, TikTok). Without them the route is MANUAL and Export is the way. Every submission records SIMULATED or LIVE.
- Facebook (text, link, one photo), Instagram (container flow) , LinkedIn (text with link) and TikTok (Direct Post) have API publishing code. X and YouTube are manual export only in this build.
- Meta webhooks check `X-Hub-Signature-256` and ignore a replayed body; TikTok webhooks check the TikTok signature and only trigger a status fetch. Public webhook delivery needs a reachable URL and owner secrets (`META_WEBHOOK_VERIFY_TOKEN` and app secrets); not live-tested.
- AI drafting and images run on the rule engine unless an AI provider is configured; activation-only.
