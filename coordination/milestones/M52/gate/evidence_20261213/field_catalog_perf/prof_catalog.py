import asyncio, time, sys
from decimal import Decimal
from sqlalchemy import event, select
async def main():
    from app.db.session import AsyncSessionLocal, engine
    from app.models.master import Product
    from app.models.sales import Customer
    from app.services.customer_pricing import unit_price
    n=[0]
    event.listen(engine.sync_engine, "before_cursor_execute", lambda *a, **k: n.__setitem__(0, n[0]+1))
    async with AsyncSessionLocal() as db:
        c=(await db.execute(select(Customer).limit(1))).scalar_one()
        ps=list((await db.execute(select(Product).where(Product.is_active.is_(True)).order_by(Product.name).limit(60))).scalars())
        t=time.perf_counter(); n[0]=0
        cache={}; out=[await unit_price(db,p,c,None,Decimal("1"),cache=cache) for p in ps]
        print("products",len(ps),"queries",n[0],"ms",round((time.perf_counter()-t)*1000), "priced", sum(o is not None for o in out))
asyncio.run(main())
