#!/usr/bin/env python
"""TEST ONLY (M52 walkthrough): put the persona company's accounting posting rules into a known state for the Finance -> Posting Rules flows.

    python backend/scripts/m52_fixture_posting_rules.py missing    one rule (van_sales / VAN_CASH_DIFFERENCE) is gone and the rest are PROPOSED drafts:
                                                                    "Propose the missing 1 rules" shows (flow VO-PRP)
    python backend/scripts/m52_fixture_posting_rules.py proposed   every rule is a PROPOSED draft (inactive) and the mandatory switch is off:
                                                                    "Approve the rule set" shows (flow VO-PRV)

Both modes first undo an earlier approval (active "Approved by finance." rules back to proposed drafts, mandatory switch removed), so the
flows can be repeated per persona, locale and viewport and leave the company as the seed left it. Disposable DATABASE_URL only; the
persona company is the one the user m52_owner belongs to. Prints the company id (the flow runner keeps a fixture's printed id).
"""
import asyncio
import os
import sys

import asyncpg

PROPOSED = "PROPOSED by the system - review the accounts, then approve the rule set."
MANDATORY_KEY = "finance.posting_rules_mandatory"


async def main(mode: str) -> int:
    if "m52_walk" not in os.environ.get("DATABASE_URL", ""):
        sys.exit("refusing: DATABASE_URL is not the disposable m52_walk database")
    if mode not in ("missing", "proposed"):
        print("usage: m52_fixture_posting_rules.py missing|proposed", file=sys.stderr)
        return 2
    conn = await asyncpg.connect(os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        async with conn.transaction():
            company = await conn.fetchval("select c.company_id from users u join user_company_access c on c.user_id = u.id where u.username = 'm52_owner' limit 1")
            await conn.execute("update accounting_posting_rules set is_active = false, notes = replace(notes, 'Approved by finance.', $2) "
                               "where company_id = $1 and is_active and notes like 'Approved by finance.%'", company, PROPOSED)
            await conn.execute("delete from system_configs where company_id = $1 and key = $2", company, MANDATORY_KEY)
            # the catalogue has no semi-finished-goods stock account (1215) in this chart: finance picks one, as the screen asks, so the set can be approved
            await conn.execute("update accounting_posting_rules r set debit_account_id = coalesce(r.debit_account_id, (select id from chart_of_accounts where code = '1210' and company_id = $1 limit 1)), "
                               "credit_account_id = coalesce(r.credit_account_id, (select id from chart_of_accounts where code = '1220' and company_id = $1 limit 1)) "
                               "where r.company_id = $1 and r.source_event = 'SEMI_FINISHED_ISSUE'", company)
            if mode == "missing":
                await conn.execute("delete from accounting_posting_rules where company_id = $1 and source_module = 'van_sales' and source_event = 'VAN_CASH_DIFFERENCE'", company)
    finally:
        await conn.close()
    print(company)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "")))
