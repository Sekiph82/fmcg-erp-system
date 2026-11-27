"""Print rows that reference another company's data. Exit code 1 when there are any.  python scripts/tenancy_audit.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main() -> int:
    from app.db.session import AsyncSessionLocal, engine
    from app.services.tenancy_audit import cross_company_references
    async with AsyncSessionLocal() as db:
        found = await cross_company_references(db)
    await engine.dispose()
    for f in found:
        print(f"{f['table']}.{f['column']} -> {f['references']}: {f['rows']} row(s), e.g. {', '.join(f['sample_ids'])}")
    print("cross-company references:", sum(f["rows"] for f in found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
