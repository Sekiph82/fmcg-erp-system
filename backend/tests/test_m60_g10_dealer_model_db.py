"""M60.G10.T1 dealer network data model on a disposable PostgreSQL: migration objects, tier -> price list, one active dealer per
retailer with reassignment history, RRP / price floor, dealer stock bounds and once-only receipts."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from tests.m60_g10_support import PW, RUN, TASK_DB_NAME_ENV, build_world, migrate_head, skip_without_db
import os

pytestmark = [skip_without_db, pytest.mark.asyncio(loop_scope="module")]


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    from app.db.session import engine
    await engine.dispose()


@pytest.fixture(scope="module")
def migrated():
    migrate_head()


async def _world():
    from app.db.session import AsyncSessionLocal, engine
    assert engine.url.host in {"127.0.0.1", "localhost", "::1"}
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(func.current_database()))).scalar_one() == os.environ[TASK_DB_NAME_ENV]
        return await build_world(db)


async def test_tables_are_tenant_tables_and_tier_price_reaches_the_price_engine(migrated):
    from app.db import tenancy as T
    from app.db.session import AsyncSessionLocal
    from app.models.distribution import Distributor
    from app.schemas.price_list import PriceResolveRequest
    from app.services import dealer_network as dn
    from app.services.price_list_service import resolve_price

    w = await _world()
    async with AsyncSessionLocal() as db:
        names = ("dealer_tiers", "dealer_retailer_assignments", "dealer_price_guides", "dealer_retail_prices", "dealer_stock",
                 "dealer_stock_movements", "dealer_orders", "dealer_order_lines")
        for t in names:
            row = (await db.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"), {"t": t})).one()
            assert tuple(row) == (True, True) and T.is_tenant(t), t
            assert (await db.execute(text("SELECT is_nullable FROM information_schema.columns WHERE table_name = :t AND column_name = 'company_id'"),
                                     {"t": t})).scalar_one() == "NO"
        dx = await db.get(Distributor, w.dx)
        await dn.set_dealer_terms(db, dx, w.gold, w.cx)
        await db.commit()
        # the dealer's company order resolves the Gold list (100) instead of the product's selling price (150)
        res = await resolve_price(db, PriceResolveRequest(product_id=w.p1, quantity=Decimal("5"), uom="PCS", customer_id=w.cx, distributor_id=w.dx, currency="KES"), margin=False)
        assert Decimal(str(res["effective_price"])) == Decimal("100")
        # moving the dealer to no tier removes the assignment: back to the selling price path
        await dn.set_dealer_terms(db, dx, None, w.cx)
        res = await resolve_price(db, PriceResolveRequest(product_id=w.p1, quantity=Decimal("5"), uom="PCS", customer_id=w.cx, distributor_id=w.dx, currency="KES"), margin=False)
        assert not res.get("source_price_list")
        # a customer record belongs to one dealer, and a dealer's own record cannot be a retailer
        dy = await db.get(Distributor, w.dy)
        with pytest.raises(HTTPException) as e:
            await dn.set_dealer_terms(db, dy, None, w.cx)
        assert e.value.status_code == 409
        with pytest.raises(HTTPException) as e:
            await dn.assign_retailer(db, w.cx, w.dy, None)
        assert e.value.status_code == 422


async def test_one_active_dealer_per_retailer_with_history(migrated):
    from app.db.session import AsyncSessionLocal
    from app.models.dealer_network import DealerRetailerAssignment
    from app.services import dealer_network as dn

    w = await _world()
    async with AsyncSessionLocal() as db:
        assert await dn.assigned_dealer(db, w.r1) is None                                  # no dealer -> company
        a = await dn.assign_retailer(db, w.r1, w.dx, None, territory="Umoja")
        assert a["changed"] and not a["territory_mismatch"]
        assert (await dn.assign_retailer(db, w.r1, w.dx, None))["changed"] is False       # same dealer again: nothing new
        b = await dn.assign_retailer(db, w.r1, w.dy, None, reason="moved shop")           # reassignment ends the old row
        assert b["changed"] and b["territory_mismatch"]                                    # Nairobi shop under a Mombasa dealer: warned, allowed
        await db.commit()
        assert (await dn.assigned_dealer(db, w.r1)).id == w.dy
        rows = (await db.execute(select(DealerRetailerAssignment).where(DealerRetailerAssignment.customer_id == w.r1)
                                 .order_by(DealerRetailerAssignment.assigned_at))).scalars().all()
        assert [(r.distributor_id, r.is_active) for r in rows] == [(w.dx, False), (w.dy, True)] and rows[0].ended_at is not None
        # the database itself refuses a second active row
        db.add(DealerRetailerAssignment(customer_id=w.r1, distributor_id=w.dx, is_active=True, assigned_at=rows[0].assigned_at))
        with pytest.raises(IntegrityError):
            await db.flush()
        await db.rollback()
        # a suspended dealer means the retailer orders from the company again
        from app.models.distribution import Distributor, DistributorStatus
        (await db.get(Distributor, w.dy)).status = DistributorStatus.SUSPENDED
        await db.commit()
        assert await dn.assigned_dealer(db, w.r1) is None
        (await db.get(Distributor, w.dy)).status = DistributorStatus.ACTIVE
        assert await dn.unassign_retailer(db, w.r1) and not await dn.unassign_retailer(db, w.r1)
        await db.commit()
        with pytest.raises(HTTPException) as e:
            await dn.assign_retailer(db, w.r1, uuid.uuid4(), None)
        assert e.value.status_code == 404


async def test_rrp_floor_and_dealer_retail_prices(migrated):
    from app.db.session import AsyncSessionLocal
    from app.models.distribution import Distributor
    from app.services import dealer_network as dn

    w = await _world()
    async with AsyncSessionLocal() as db:
        dx = await db.get(Distributor, w.dx)
        with pytest.raises(HTTPException) as e:
            await dn.set_price_guide(db, w.p1, Decimal("120"), Decimal("130"))             # floor above RRP
        assert e.value.status_code == 422
        await dn.set_price_guide(db, w.p1, Decimal("150"), Decimal("120"))
        with pytest.raises(HTTPException) as e:
            await dn.set_retail_price(db, dx, w.p1, Decimal("119.99"))                     # below the floor
        assert e.value.status_code == 422 and "minimum retail price" in e.value.detail
        await dn.set_retail_price(db, dx, w.p1, Decimal("120"))                            # at the floor is fine
        await dn.set_retail_price(db, dx, w.p1, Decimal("160"))                            # above RRP allowed (update, same row)
        await dn.set_retail_price(db, dx, w.p2, Decimal("70"))                             # no guide: free
        await db.commit()
        n = (await db.execute(text("SELECT count(*) FROM dealer_retail_prices WHERE distributor_id = :d"), {"d": w.dx})).scalar_one()
        assert n == 2
        with pytest.raises(HTTPException):
            await dn.set_retail_price(db, dx, w.p2, Decimal("0"))
        assert await dn.remove_retail_price(db, dx, w.p2) and not await dn.remove_retail_price(db, dx, w.p2)
        with pytest.raises(IntegrityError):                                                # the database also refuses floor > rrp
            await db.execute(text("UPDATE dealer_price_guides SET price_floor = 999 WHERE product_id = :p"), {"p": w.p1})
        await db.rollback()


async def test_dealer_stock_bounds_and_once_only_receipt(migrated):
    from app.db.session import AsyncSessionLocal
    from app.models.distribution import Distributor
    from app.models.sales import OrderSource, SalesOrder, SOLine, SOStatus
    from app.services import dealer_network as dn

    w = await _world()
    async with AsyncSessionLocal() as db:
        dx = await db.get(Distributor, w.dx)
        st = await dn.adjust_stock(db, dx, w.p1, Decimal("40"), "tester")
        assert st.quantity_on_hand == 40
        with pytest.raises(HTTPException):
            await dn.adjust_stock(db, dx, w.p1, Decimal("-1"), "tester")
        so = SalesOrder(order_no=f"SO-G10-{w.s}", customer_id=w.cx, order_date=date.today(), requested_delivery_date=date.today(), currency="KES",
                        source=OrderSource.DISTRIBUTOR, distributor_id=w.dx, status=SOStatus.CONFIRMED)
        db.add(so)
        await db.flush()
        db.add(SOLine(so_id=so.id, line_no=1, product_id=w.p1, ordered_quantity=Decimal("60"), shipped_quantity=Decimal("60"), unit="PCS", unit_price=Decimal("100"), discount_pct=Decimal("0")))
        await db.commit()
        with pytest.raises(HTTPException) as e:
            await dn.receive_company_order(db, dx, so.id, "dealer")                       # not shipped yet
        assert e.value.status_code == 409
        so = await db.get(SalesOrder, so.id)
        so.status = SOStatus.SHIPPED
        await db.commit()
        first = await dn.receive_company_order(db, dx, so.id, "dealer")
        second = await dn.receive_company_order(db, dx, so.id, "dealer")                   # a repeat adds nothing
        await db.commit()
        assert len(first["received"]) == 1 and second["received"] == [] and second["already_received_lines"] == 1
        rows = await dn.stock_rows(db, w.dx)
        assert [r["on_hand"] for r in rows if r["product_id"] == str(w.p1)] == [100.0]
        # another dealer cannot receive this order
        with pytest.raises(HTTPException) as e:
            await dn.receive_company_order(db, await db.get(Distributor, w.dy), so.id, "dealer")
        assert e.value.status_code == 404
        # reservation can never exceed on-hand: the database bound
        with pytest.raises(IntegrityError):
            await db.execute(text("UPDATE dealer_stock SET quantity_reserved = quantity_on_hand + 1 WHERE distributor_id = :d"), {"d": w.dx})
        await db.rollback()
