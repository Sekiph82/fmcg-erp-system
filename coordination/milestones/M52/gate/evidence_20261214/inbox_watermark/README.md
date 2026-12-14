# CRM inbox sync reads only what changed (Kenya load target), 2026-12-14

Before: every inbox load rebuilt the conversation index from all e-mail, WhatsApp, ticket, chat and channel messages under one
lock (2000 conversations / 20 000 messages: ~0.9 s per load, and concurrent loads queue behind the lock).

Now (`backend/app/services/crm_inbox_service.py`, table `crm_inbox_sync_state`, migration 20270105_0148, tenant table, one row
per company): per source the sync keeps [row count, latest change time] of its tables.
* marks unchanged -> the source is not read;
* tables only grew by rows changed since the last sync -> only the touched conversations are read (re-read overlap 2 min);
* anything else (deleted history, rows stamped before the last sync such as a late Messenger webhook with the provider's
  time, a late commit) -> that source is read in full and stale index rows are removed;
* handed-over website chats are always read (no change time on a chat session);
* every 10 minutes a full rebuild (also picks up a customer moving company).

Evidence
* `bench_2000_conversations.txt` (`bench_script.py`, disposable DB from the m63 template, 2000 WhatsApp conversations):
  full rebuild median 895 ms; nothing changed 28 ms; one new message 38 ms.
* DB tests `db_results_20261214_134358.*`: 8/8 files PASS — new test_m52_inbox_sync_incremental_db (skip, touched-only,
  ticket assignment, late webhook next to a fresh message, deleted history, 10-minute full), inbox batch, M36 inbox / live chat
  / portal ticket files, M44 messaging, M56 text-back, tenancy 46/46.
* `first_try/`: the first run failed M44 messaging (a late Messenger message next to fresh ones was missed: the growth check
  counted rows inside the re-read overlap). Fixed by counting growth against the exact previous sync time; the new test now
  covers that case.
* No-DB suite `nodb_suite.log`: 2528 passed.
* Migration round trip upgrade / downgrade -1 / upgrade on the template: OK (FORCE row level security on).
