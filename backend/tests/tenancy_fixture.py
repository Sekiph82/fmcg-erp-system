"""M52.S01.T017: helper for fixtures that give a fresh company its own documents. The database refuses a row that references another
company's row, so the master data such a document uses (supplier, material, product, warehouse, accounts ...) must belong to the same
company. `adopt_this_transaction` moves the master rows the fixture has created so far in the CURRENT transaction into that company and makes
every later row of the transaction (document lines, stock, ledger rows ...) default to it. The rest of the TEST then acts as that company
(the ContextVar stays set for the test's task), exactly like a request made by a user of that company."""
from sqlalchemy import text

from app.core.tenant_context import current_company_id

MASTERS = ("suppliers", "materials", "products", "warehouses", "customers", "chart_of_accounts", "cost_centers", "storage_locations",
           "lots", "batch_lots", "stocks", "inventory_account_mappings", "supplier_item_prices", "distributors", "sales_reps",
           "accounting_periods", "fiscal_years", "recipes", "boms", "advanced_boms", "production_orders", "work_centers", "machines")


async def adopt(db, company_id, *rows):
    """Move flushed rows (anything with an `id` and a company) into `company_id`."""
    for r in rows:
        await db.execute(text(f'UPDATE "{r.__table__.name}" SET company_id = :c WHERE id = :i'), {"c": company_id, "i": r.id})
    await db.flush()


async def adopt_this_transaction(db, company_id) -> None:
    """Master rows created by this transaction (xmin = our txid) so far belong to `company_id` from now on."""
    await db.flush()
    if company_id is None:
        return
    for t in MASTERS:
        exists = (await db.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": t})).scalar()
        if exists:
            await db.execute(text(f'UPDATE "{t}" SET company_id = :c WHERE xmin::text = (txid_current() % 4294967296)::text '
                                  f'AND company_id = (SELECT id FROM companies ORDER BY is_default DESC, is_active DESC, created_at, id LIMIT 1) '
                                  f'AND company_id <> :c'), {"c": company_id})
    await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})
    current_company_id.set(company_id)


async def use_company(db, company_id) -> None:
    """From now on this transaction (and the rest of the test) acts as `company_id`."""
    await db.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})
    current_company_id.set(company_id)


async def reset_company(db) -> None:
    """Back to the default company (a fixture that seeds several companies in turn starts each one from here)."""
    await db.execute(text("SELECT set_config('app.company_id', '', true)"))
    current_company_id.set(None)
