# Sales automation

## Purpose
Automate and govern selling: e-mail sequences, automation rules, a visual workflow designer, lead routing, stage approvals, playbooks and deal plans, lead scoring, quotas and forecast, and the approvals inbox.

## Who can use it
- Most CRM tabs need `crm.view`; the Workflows tab needs `crm.view_all`.
- Routing rules, stage-approval rules and decisions: company-wide CRM editors (`crm.edit_all`; otherwise "Company-wide CRM editors only."). Deal splits: anyone who may edit the deal. Handoffs: CRM viewers.
- Workflow designer: read/simulate `crm.view_all`; draft `crm.edit_all`; publish, roll back, approval decisions and webhook tokens need `crm.approve` / `crm.approve_all`.
- Playbooks: `crm.edit_all` drafts and submits; a different `crm.edit_all` user approves. Reps run published playbooks on records they may edit.
- Quotas: managers (`crm.view_all`/`crm.edit_all`) see all; others see only their own rep quotas; writes need `crm.edit_all`.
- Stage approval cannot be self-approved: "You cannot approve your own request."
- Sales depth (video messages, meeting brief/recap, win model): CRM or sales view rights, changes need create/edit rights.

## Where to find it
CRM hub tabs (`/dashboard/crm`): Sequences, Automation, Workflows, Routing & approvals, Playbooks, Quotas, Forecast, Funnel, Lead Scoring, Win / Loss. Also `crm/<tab>` routes. **My Approvals** (`/dashboard/my-approvals`) is the inbox for generic approval requests. The ERP **Sales** area (`/dashboard/sales`: orders, quotes, invoices, pricing and more) is the order-to-cash side and is not covered here.

## Main tasks
**Sequences**: **New sequence**, name, steps (subject, message with `{contact_name}` and `{company_name}`, wait days), **Create sequence**. **Enroll record** (an open record with an e-mail; each record goes through a sequence once). Pause / Resume. **Mark replied** stops an enrolment by hand. An enrolment stops automatically when the contact replied, unsubscribed or bounced, or the record is no longer open (won, lost, deleted). Stop reasons are shown. Sending goes through the e-mail outbox and its rate limits and consent.

**Automation rules**: **New automation rule**: event (record created, stage changed, status changed, deal won, deal lost), optional condition field/value, action (create follow-up task, notify users, set a field, assign owner round robin, enroll in a sequence). Run log with **Retry** on failed runs (only failed runs: "Only failed runs can be retried.") and **Run now**.

**Workflow designer**: **New workflow name**, add steps (trigger, condition yes/no, delay, approval, action, end; exactly one trigger). Triggers are CRM events plus scheduled, inbound webhook and web event (web events must be defined under Web analytics first). Validate (refuses cycles, unreachable steps, missing branches), simulate, **Save as new version**, **Publish**, **Roll back to this** (older version). Recent runs show status. Inbound webhook: **Create token** (shown once; **Rotate** / **Revoke**); an external system POSTs `/public/crm-workflow-hooks/{id}` with the bearer token and an `event_id`, a replay enrols once. Version states: draft, PUBLISHED, ARCHIVED.

**Routing & approvals**: **Lead routing** rules by strategy Round robin, Weighted or Fixed, with filters (region, source, minimum expected value) and priority. Inactive people and people marked unavailable (agent phone profile) are skipped. **Stage approvals**: **Add approval rule** (stage id that needs approval to enter, optional minimum expected value); **Approve** / **Reject** (reason). **Won-deal handoffs**: **Take over**.

**Playbooks & guided selling**: library, **New playbook (CRM managers)**, questions JSON and steps, draft, submit, approve, new version; **Stage gate** blocks leaving a stage until completed. On a deal: **Run on a deal**, **Deal plan** shared to the customer by link (customer sees title and steps only, may tick their own steps), **Deal split**, buying group, deal score.

**Lead Scoring**: **Make default rules editable**, **Add rule** (field, operator, points, category Fit or Engagement), **Recalculate all**, "Why?" on each prioritised lead.
**Quotas & forecast**: **+ Quota** (scope COMPANY, TEAM, TERRITORY or REP; period; target; currency), attainment from confirmed orders, commit / best case / pipeline, gap to target, **Export CSV**. Currencies are never added across each other (other currencies are listed separately). **Forecast** tab: filters, monthly forecast by stage, **Save snapshot**, view a snapshot.
**Funnel / Win-Loss**: stage conversion, cycle days, loss reasons, competitors.
**My Approvals**: lists requests waiting for you; **Approve** or **Reject** (with a reason) or open the source screen.

## Statuses
Sequence enrolment: active, paused, STOPPED (with reason), completed. Automation run: RUNNING, WAITING, WAITING_APPROVAL, DONE, FAILED. Stage approval request: pending, approved, rejected. Generic approval requests: pending, approved, rejected, cancelled.

## Simulator vs live
Everything above runs inside the app; no external provider is needed except for e-mail delivery of sequence steps (mail adapters are simulator-tested only, see the communication guide) and the optional inbound webhook, which is called by your own external system. The AI features (lead prioritization, pipeline risk, copilot) depend on the configured AI provider; with no key they are not live.
