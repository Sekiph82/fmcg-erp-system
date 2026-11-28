# 08. Service

## Purpose
Handle customer tickets with assignment and SLA timers, publish help articles, answer website chats with a bot and hand over to a person, and collect satisfaction scores.

## Who can use it
- Helpdesk tickets: ticket actions use helpdesk/CRM permissions; ticket files need `crm`, `quality` or `consumer_complaints` view (read) or edit (write), else "You do not have access to ticket files."
- Service desk (SLA, routing, macros, surveys): helpdesk view rights to read; edit rights or a service-agent profile to act; settings and policies need `crm.edit_all` ("Only service administrators change this.").
- Knowledge base: `knowledge_base.view`, `.create`, `.edit`; publishing needs `knowledge_base.publish`.
- Website chat staff side: CRM inbox (CRM view rights).
- Consumer complaints: module `consumer_complaints` view/create/edit; `quality.approve` for the approval step. Returns: `sales` view/create/edit/approve.
- Conversation insights: see guide 05.

## Screens
| Screen | Route |
|---|---|
| Helpdesk tickets | `/dashboard/helpdesk` (also tickets, open, escalated sub-pages) |
| SLA breaches | `/dashboard/helpdesk/sla` |
| Service settings (agents, skills, SLA policies, business hours, macros) | `/dashboard/helpdesk/service` |
| Ticket pipelines (stages) | `/dashboard/helpdesk/pipelines` |
| AI service agent review | `/dashboard/helpdesk/service-agent` |
| Knowledge base (home, articles, categories) | `/dashboard/knowledge-base` |
| Website chat | CRM > Inbox, open a chat (`/dashboard/crm/chats/[id]`) |

## Tickets
1. New Ticket: customer, category (QUALITY, DELIVERY, BILLING, PRODUCT, OTHER), priority (LOW, MEDIUM, HIGH, CRITICAL), source (PHONE, EMAIL, PORTAL, WHATSAPP, MANUAL). Ticket number looks like TKT-YYYYMMDD-0001.
2. Status: OPEN, IN_PROGRESS, ESCALATED, RESOLVED, CLOSED. Actions: assign, escalate, resolve, close (captures the satisfaction score), reopen, comment. A comment can be an internal note.
3. Default SLA hours when no policy matches: CRITICAL 1, HIGH 4, MEDIUM 24, LOW 72. Service policies (priority, channel, key-account tier; clock or business hours with holidays) set first-response and resolution due times; first response cannot be later than resolution.
4. Routing: category skill (QUALITY, DELIVERY, BILLING by default) picks among available agents with capacity, longest-idle first; nobody available leaves it unassigned. "Waiting for customer" pauses the timers; resume shifts due times.
5. SLA breach: a periodic tick flags first-response and resolution breaches once each (flags stored in the database, so a restart does not repeat them) and notifies the assignee. Paused timers never breach.
6. On close, one CSAT (1-5) and one CES (1-7) survey are created, sent once, answered once (portal link, and e-mail when the customer has an address). After a chat, one post-chat survey.
7. Attachments: files are scanned with ClamAV (fail closed); a file is downloadable only when CLEAN, infected uploads are rejected ("The file was rejected by the malware scanner."). A staff file reaches the customer only after Share with customer.
8. Customer portal: customers see their tickets, public comments and shared files only; internal notes are never returned. A portal reply on a RESOLVED ticket moves it back to IN_PROGRESS; on a CLOSED ticket it is refused ("This ticket is closed; open a new one.").

## Knowledge base
- Article status: DRAFT, IN_REVIEW, PUBLISHED, ARCHIVED. Editors submit for review; a user with `knowledge_base.publish` publishes ("... needs the Publish Knowledge Base permission; submit for review instead."). Making an article public or changing published content also needs publish rights. Revisions are kept. Public help centre shows only published, non-internal, unscoped articles with search. Article visibility can be limited by access scope or a member access list.

## Website chat
Visitors start a chat without login (token held in the page). The bot answers only from published public help articles; otherwise or on request it hands off (status WAITING) and the chat appears in the CRM inbox, where staff reply and Close chat. Chat shows "With the bot", "Waiting for our team" or closed. A lead is created only with an e-mail and ticked consent. Spam limits: 5 new chats per hour per connection, 12 messages per minute, 300 messages per chat. Closed chats are deleted after 365 days; bot-only chats after 7 idle days.

## AI service agent (helpdesk/service-agent)
Shows grounded-answer rate, abstained, escalated and "confirmed resolved" counts and lets a service administrator approve a proposed help article (a second person must approve; it then goes public and the agent can cite it). Safety chats are never counted as resolved.

## Simulator vs live
- Tickets, SLA, KB, chat and surveys are fully inside the app and need no external provider.
- Ticket e-mail, survey e-mail and WhatsApp/e-mail channels use the mail and messaging simulators in development; live delivery needs the owner's SMTP and WhatsApp/Meta accounts (activation-only, not live-tested).
- Malware scanning uses ClamAV; if it is not running, uploads are refused (fail closed).
- The AI service agent runs on the configured AI provider; without one it relies on retrieval of published articles and abstains otherwise.
- VoIP and calendar integrations are not part of Service.
