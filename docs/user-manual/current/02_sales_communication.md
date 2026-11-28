# Sales communication

## Purpose
Mail, meetings and booking pages, calendar, calls, team messaging, WhatsApp, the CRM conversation inbox and shared sales documents.

## Who can use it
- Mailboxes (`/api/v1/email`) are personal: a user reaches only the mailboxes they connected. Shared mailboxes use their own member-scoped endpoints.
- Meetings: you see meetings you host or are invited to by e-mail; everyone's with `crm.view_all` or `sales.view_all`. Only the host (or `crm.edit_all`) changes or cancels ("Only the host can change this meeting.").
- Booking pages: anyone signed in runs a page for themselves; a team page with other hosts needs `crm.edit_all` ("Only CRM managers can put other people on a booking page.").
- Calls: your own calls; all calls with `crm.view_all`/`sales.view_all`. Only the caller sets the outcome ("Only the caller can change this call."). Phone menus (IVR) and coaching playlists: managers only.
- WhatsApp configs and consent: `crm.edit_all` / `crm.view_all`.
- Sales documents: view `sales.view`, share links need `sales.create` (or `documents.create`).
- Custom inbox channels: CRM administrators.

## Where to find it
Sidebar **Communication** (`/dashboard/communication`) groups Calendar, Calls, Chatter, Email, Meetings, Messages, Notifications, WhatsApp. CRM tabs: **Inbox** (`crm/inbox`), **E-mail** outbox and consent (`crm/outbox`), **Messaging channels** (`crm/messaging-channels`); `crm/sales-docs`; Calendar sub-pages: events, view, bookings, resources, availability, shifts, reports.

## Main tasks
**Connect a mailbox** (Email): **+ Connect email account**, provider Gmail / Outlook (Microsoft 365) / Other (IMAP/SMTP). For IMAP/SMTP enter servers, ports and an app password; the login is tested before saving (422 if it fails; "IMAP and SMTP server names are required for this provider."). Then **Sync inbox**, **Compose**, **Reply**. Threads are linked to customers; send needs at least one recipient. Not connected: "Not connected: cannot send or receive."

**Schedule a meeting** (Meetings > **Schedule Meeting**): title and date required, duration, time zone of the wall time (stored in UTC), invitees by e-mail, platform (Jitsi link is created if empty; or paste a Meet/Zoom/Teams link). Invites and cancellations are e-mailed from your mailbox as calendar invitations. Double booking of the host is refused; editing a meeting changed by someone else gives "The meeting was changed by someone else; reload it." **My calendar link** creates a private, revocable `.ics` feed to subscribe to in Google Calendar or Outlook. After a meeting: agenda, notes, outcome, **Save & Complete**; brief and recap (transcript upload, recap approval) via sales-depth.

**Booking page** (API `/booking-pages`; public page at `/api/v1/public/book/<slug>`): working hours, hosts (round robin for teams), slots; visitors book, reschedule and cancel with a manage token; hosts stay anonymous.

**Calls**: **Log Call** (phone required) or click-to-call. Recording link is accepted only when "The other person agreed to this call being recorded" is ticked ("A recording can be attached only when the other party agreed to be recorded."). Recording links expire after `CALL_RECORDING_RETENTION_DAYS` (default 90); expired recordings are dropped, the call stays. Transcripts need a consented, in-retention recording and `CALL_TRANSCRIPTION_ENABLED`; consent can be withdrawn. Power dialer: sessions where each call needs an outcome before the next ("Finish the current call (set its outcome) before the next one.").

**Messages** (team chat): channels, direct messages, threads, edit/delete, search.
**WhatsApp**: add an account (Meta Cloud API, Twilio or Africa's Talking), send text or template, consent register. Sending needs proof of opt-in ("Describe how the customer agreed to WhatsApp messages (proof)."); an opted-out phone is refused until the customer replies START. Phones must be international format.
**CRM Inbox**: conversations across channels (e-mail, WhatsApp, website chat, Messenger, Instagram DM, custom), filters by status/assignee/channel, mark read, assign, reply. **E-mail outbox**: queue a one-to-one e-mail from a CRM record, consent register, cancel queued, retry failed. Daily limit: "Daily e-mail limit reached." (429).
**Sales documents**: library of latest versions; **Create link** (1-90 days, optional customer label, pin a version), shown once; **Withdraw** revokes; views and downloads are counted.

## Statuses
Meeting: Scheduled, Completed, Cancelled. Call: QUEUED, RINGING, ANSWERED, COMPLETED, NO_ANSWER, BUSY, FAILED (final state is never overwritten). Outbox message: queued, sent, failed, cancelled (only queued can be cancelled, only failed retried). Inbox: open/closed, assigned/unassigned.

## Simulator vs live
Nothing here was tested against a real account (no real keys exist yet; connectors show NOT_CONNECTED until a recorded successful run).
- Mail: IMAP/SMTP, Gmail API (history sync) and Microsoft Graph (delta sync) adapters are tested only against local simulators. Live use needs the owner's Google/Microsoft app credentials and provider approvals.
- Calendar: two-way Google Calendar and Outlook sync with push-channel renewal and delta recovery: simulator only, activation-only.
- Voice: with no `VOICE_PROVIDER` set, click-to-call opens a `tel:` link and the rep sets the outcome by hand. The Africa's Talking provider path (callbacks, IVR, dialer) runs only against a simulator. Voicemail drop is reported unsupported.
- WhatsApp: **Demo** mode simulates sending locally; **Live** mode needs token and phone id and was not tested live.
- Messenger/Instagram DMs and Slack notices: activation-only.
- Jitsi links are generated, not verified against a live server.
