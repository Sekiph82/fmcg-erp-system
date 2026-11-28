# Core CRM

## Purpose
Track leads and deals from first contact to a won customer: records with pipeline stages, contacts, custom fields and objects, duplicate merge, teams and saved views, and a chatter/activity feed.

## Who can use it
Permission codes checked by the API (a superuser passes all):
- View: `crm.view`, `crm.view_all`, `crm.view_own_scope`, `crm.view_own_region`. Edit: `crm.edit`, `crm.edit_all`, `crm.edit_own_scope`, `crm.edit_own_region`.
- Without `crm.view_all`, a user sees only contacts they own or that are linked to records assigned to them.
- Defining custom object types and merging duplicates need `crm.edit_all` ("Only CRM administrators define object types.", "Only CRM administrators merge records.").
- Custom objects can also be viewed with `sales.view` and edited with `sales.edit`.

## Where to find it
Sidebar **CRM** (`/dashboard/crm`). The hub is a set of tabs, each also a route: Overview, My work (`crm/workspace`), Pipeline (`crm/pipeline`), Contacts, Leads, Opportunities, Activities, Territory, Stages, Teams & views (`crm/views`), Win / Loss, Funnel. Other pages: `crm/records/<id>` (record detail), `crm/customers/<id>`, `crm/duplicates`, `crm/objects` (custom objects), `custom-fields`, `chatter`. `crm/qualify` and `crm/overdue` only redirect into hub tabs.

## Main tasks
**Lead to customer**
1. Leads tab, **+ New Lead**: company name (required), contact person, email, phone, source, notes, **Create Lead**. Filters: status, temperature.
2. Open the record (**View**). On the record page: **+ Log Activity** (subject required), **Update Score**; competitors and product interests (for example POVU AllClean 5L) can be added.
3. **Convert to Opportunity** moves a lead into the opportunity stages. Move stages on the **Pipeline Board** by dragging a card or **Move to stage**. Only a user with edit rights in that record's scope can move it ("You can view this record but cannot modify it in this scope.").
4. Close: **Mark as Won** (final revenue, win reason) or **Mark as Lost** (loss reason required). **Put On Hold** and **Reopen** are also on the record. Win/loss data feeds the Win / Loss tab and the forecast.
5. A record can be linked to a customer through the API (`/records/{id}/customer`). A lost record is refused: "A lost record does not become a customer."

**Stages** (Stages tab): **+ New Stage**, **Seed Defaults**, activate/deactivate, default probability. Seeded defaults: New Lead, Contacted (lead); Qualified, Proposal Sent, Negotiation, Verbal Commitment (opportunity); Won, Lost (terminal); On Hold, Nurturing. Stage history is recorded on each change.

**Bulk edit** (API only, `/crm-pipeline/records/bulk-edit`, all or nothing): owner (assigned rep), temperature, territory, next action date, sales team. Stage is not allowed in bulk. If any record is outside your scope the whole call is refused (403 `bulk_edit_refused`).

**Contacts**: add contact (name, email, phone, job title, language English/Swahili), link to a customer or record, lifecycle stage. Moving lifecycle backwards asks "Why move this contact back?".

**Duplicates** (`crm/duplicates`): choose Customers or Contacts, review likely pairs, **Keep first / Keep second**; the preview shows moved rows, filled empty fields and e-mail consent (stricter status wins). Add a reason, **Merge**. **Not duplicates** dismisses a pair. **Merge history** has **Undo**. Both rows are locked, every foreign key is moved, a merged customer is deactivated (kept), a merged contact is deleted; the log keeps a snapshot so undo restores it. Errors: "Pick two different records.", "One of these customers is already merged or inactive.", "Already undone."

**Custom fields** (`custom-fields`): define fields per entity, options, form layout order, values, required-field check, workflow rules.
**Custom objects** (`crm/objects`): create a type (key, label, fields of type text, number, date, bool, select, email, phone; required/unique flags), add records, associate to a customer or product, **Export CSV**, **Import CSV**, count-by-field report.

**Teams, tags, views** (`crm/views`): sales teams with members, tags, saved views (only me, team, or shared) shown as list or calendar.
**Territory**: territories with region, reps and performance (pipeline, win rate).
**Chatter / activities**: activity feed with comments, pin, attachments, SLA-breach list; AI helpers (summary, follow-up, insight extractor) only write recommendations.

## Statuses
Record status: OPEN, WON, LOST, ON_HOLD. Record type: LEAD or OPPORTUNITY. A published playbook marked "blocks stage exit" stops a stage move with 409: "Complete the playbook '...' before moving this deal on."

## Simulator vs live
Core CRM has no external provider; it runs fully inside the app. Provider-backed pieces (mail, calendar, calls, ads) are in the other guides.
