"""M60.G10.T2-T4 through the real app on a disposable PostgreSQL: staff set up tiers/assignments/RRP+floor, a dealer prices and
stocks, a retailer's CONNECT/portal order routes to its dealer (company fallback when unassigned or the dealer is suspended),
accept / reject / deliver with reserved stock, retailer cancel rules, reassignment, visibility isolation between dealers,
dealer purchases with tier price and credit check, goods receipt, partner notices and the reports."""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select

from tests.m60_g10_support import PW, build_world, migrate_head, skip_without_db, staff

pytestmark = [skip_without_db, pytest.mark.asyncio(loop_scope="module")]
P, D, N = "/api/v1/portal-self", "/api/v1/dealer-self", "/api/v1/dealer-network"
TOMORROW = (date.today() + timedelta(days=1)).isoformat()


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    from app.db.session import engine
    await engine.dispose()


def _c():
    from app.main import app
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _login(key, w):
    c = _c()
    r = await c.post(f"{P}/auth/login", json={"email": f"{key}-{w.s}@example.com", "password": PW})
    assert r.status_code == 200, r.text
    return c


async def _world():
    from app.db.session import AsyncSessionLocal
    migrate_head()
    async with AsyncSessionLocal() as db:
        return await build_world(db)


def _order(ref, lines, **kw):
    return {"client_ref": ref, "requested_delivery_date": TOMORROW, "lines": [{"product_id": str(p), "quantity": str(q)} for p, q in lines], **kw}


async def test_dealer_network_end_to_end():
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.dealer_network import DealerOrder
    from app.models.sales import SalesOrder, SOStatus

    w = await _world()
    # ── staff (sales manager): tier, dealer terms, assignments, RRP/floor; others are refused
    st = _c()
    try:
        app.dependency_overrides[get_current_user] = lambda: staff(())
        assert (await st.get(f"{N}/dealers")).status_code == 403
        app.dependency_overrides[get_current_user] = lambda: staff()
        assert (await st.put(f"{N}/dealers/{w.dx}", json={"tier_id": str(w.gold), "customer_id": str(w.cx)})).status_code == 200
        assert (await st.put(f"{N}/dealers/{w.dy}", json={"customer_id": str(w.cy)})).status_code == 200
        tier = await st.post(f"{N}/tiers", json={"code": f"SILVER-{w.s}", "name": "Silver"})
        assert tier.status_code == 201 and (await st.post(f"{N}/tiers", json={"code": f"silver-{w.s}", "name": "dup"})).status_code == 409
        a = await st.post(f"{N}/assignments", json={"customer_id": str(w.r1), "distributor_id": str(w.dx), "territory": "Umoja"})
        assert a.status_code == 201, a.text
        assert a.json()["territory_mismatch"] is False
        assert (await st.post(f"{N}/assignments", json={"customer_id": str(w.r2), "distributor_id": str(w.dx)})).status_code == 201
        assert (await st.post(f"{N}/assignments", json={"customer_id": str(w.r3), "distributor_id": str(w.dy)})).status_code == 201
        assert [d["id"] for d in (await st.get(f"{N}/suggest/{w.r4}")).json()] == []      # no Kisumu dealer
        assert {d["id"] for d in (await st.get(f"{N}/suggest/{w.r1}")).json()} == {str(w.dx)}
        un = (await st.get(f"{N}/retailers", params={"unassigned": "true", "search": w.s})).json()
        assert [r["customer_id"] for r in un] == [str(w.r4)]                               # dealers' own records are not offered
        assert (await st.put(f"{N}/price-guides/{w.p1}", json={"rrp": "150", "price_floor": "120"})).status_code == 200
        assert (await st.put(f"{N}/price-guides/{w.p1}", json={"rrp": "100", "price_floor": "120"})).status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    dx, dy = await _login("dx", w), await _login("dy", w)
    r1, r2, r3, r4 = [await _login(k, w) for k in ("r1", "r2", "r3", "r4")]
    me = (await dx.get(f"{P}/me")).json()
    assert me["is_dealer"] is True and (await r1.get(f"{P}/me")).json()["supplied_by"]["name"] == f"Dealer X {w.s}"
    assert (await r4.get(f"{P}/me")).json()["supplied_by"] is None
    assert (await r1.get(f"{D}/me")).status_code == 403                                      # a retailer has no dealer screens

    # ── dealer X prices (floor enforced) and stocks
    pr = await dx.get(f"{D}/prices", params={"search": w.s})
    row = {i["sku"]: i for i in pr.json()["items"]}[w.p1_sku]
    assert row["price"] is None and row["rrp"] == 150 and row["price_floor"] == 120
    low = await dx.put(f"{D}/prices/{w.p1}", json={"price": "119"})
    assert low.status_code == 422 and "minimum retail price" in low.json()["detail"]
    assert (await dx.put(f"{D}/prices/{w.p1}", json={"price": "130"})).status_code == 200
    assert (await dx.put(f"{D}/prices/{w.p2}", json={"price": "75"})).status_code == 200
    assert (await dx.post(f"{D}/stock/adjust", json={"product_id": str(w.p1), "new_quantity": "20"})).status_code == 200
    assert (await dx.post(f"{D}/stock/adjust", json={"product_id": str(w.p2), "new_quantity": "100"})).status_code == 200

    # ── retailer R1 (assigned to X) sees X's list and stock; R4 (no dealer) sees the company's
    cat = (await r1.get(f"{P}/catalog", params={"search": w.s})).json()
    assert cat["supplied_by"] == f"Dealer X {w.s}"
    got = {i["sku"]: i for i in cat["items"]}
    assert got[w.p1_sku]["unit_price"] == 130 and got[w.p1_sku]["availability"] == "in_stock"
    cat4 = {i["sku"]: i for i in (await r4.get(f"{P}/catalog", params={"search": w.s})).json()["items"]}
    assert cat4[w.p1_sku]["unit_price"] == 150
    assert (await r1.get(f"{P}/payment-options")).json()["allowed"] == ["mpesa"]   # dealers are paid by M-Pesa, no cash (2026-12-16)
    q = await r1.post(f"{P}/orders/quote", json=_order("quote-0001", [(w.p1, 30), (w.p2, 4)]))
    assert q.status_code == 200 and q.json()["total"] == 30 * 130 + 4 * 75
    await dx.delete(f"{D}/prices/{w.p2}")
    assert (await r1.post(f"{P}/orders/quote", json=_order("quote-0002", [(w.p2, 1)]))).status_code == 422   # no longer sold by the dealer
    assert (await dx.put(f"{D}/prices/{w.p2}", json={"price": "75"})).status_code == 200

    # ── routing: R1's order is the dealer's, not a company order; once per client_ref
    big = await r1.post(f"{P}/orders", json=_order("order-big-01", [(w.p1, 30)]))
    assert big.status_code == 201 and big.json()["status"] == "PENDING" and big.json()["order_no"].startswith("DLR-") and big.json()["total"] == 3900
    again = await r1.post(f"{P}/orders", json=_order("order-big-01", [(w.p1, 30)]))
    assert again.json()["duplicate"] is True and again.json()["id"] == big.json()["id"]
    small = await r1.post(f"{P}/orders", json=_order("order-small-1", [(w.p1, 5), (w.p2, 10)]))
    other = await r2.post(f"{P}/orders", json=_order("order-r2-001", [(w.p2, 3)]))
    comp = await r4.post(f"{P}/orders", json=_order("order-r4-001", [(w.p1, 2)]))
    assert comp.status_code == 201 and comp.json()["order_no"].startswith("WEB-")          # unassigned: company order as before
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(func.count()).select_from(SalesOrder).where(SalesOrder.customer_id.in_([w.r1, w.r2])))).scalar_one() == 0
        assert (await db.execute(select(func.count()).select_from(SalesOrder).where(SalesOrder.customer_id == w.r4))).scalar_one() == 1

    # ── visibility: X sees its own, Y sees nothing of X's territory
    inbox = (await dx.get(f"{D}/orders")).json()
    assert {o["order_no"] for o in inbox} == {big.json()["order_no"], small.json()["order_no"], other.json()["order_no"]}
    assert (await dy.get(f"{D}/orders")).json() == []
    assert {x["name"] for x in (await dx.get(f"{D}/retailers")).json()} == {f"Duka Umoja {w.s}", f"Duka Kasarani {w.s}"}
    assert [x["name"] for x in (await dy.get(f"{D}/retailers")).json()] == [f"Duka Nyali {w.s}"]
    bid = big.json()["id"]
    for act in ("", "/accept", "/reject", "/deliver"):
        res = await (dy.get(f"{D}/orders/{bid}") if not act else dy.post(f"{D}/orders/{bid}{act}", json={}))
        assert res.status_code == 404, act
    assert (await r2.get(f"{P}/orders/{bid}")).status_code == 404                           # another retailer cannot open it either
    assert (await r2.post(f"{P}/orders/{bid}/cancel", json={})).status_code == 404

    # ── accept needs the stock: 30 > 20 on hand; the small order reserves; the reservation limits what is left
    assert (await dx.post(f"{D}/orders/{bid}/accept")).status_code == 409
    sid = small.json()["id"]
    acc = await dx.post(f"{D}/orders/{sid}/accept")
    assert acc.status_code == 200 and acc.json()["status"] == "ACCEPTED"
    assert (await dx.post(f"{D}/orders/{sid}/accept")).status_code == 200                   # repeat is harmless
    s1 = {r["sku"]: r for r in (await dx.get(f"{D}/stock", params={"search": w.s})).json()}
    assert s1[w.p1_sku]["reserved"] == 5 and s1[w.p1_sku]["available"] == 15
    assert (await dx.post(f"{D}/stock/adjust", json={"product_id": str(w.p1), "new_quantity": "3"})).status_code == 409   # below the reservation
    # the retailer may withdraw a pending order, not an accepted one
    assert (await r1.post(f"{P}/orders/{sid}/cancel", json={})).status_code == 409
    assert (await r1.post(f"{P}/orders/{bid}/cancel", json={})).json()["status"] == "CANCELLED"
    assert (await dx.post(f"{D}/orders/{bid}/accept")).status_code == 409                   # cancelled meanwhile
    # reject with a reason (R2's order)
    oid = other.json()["id"]
    rj = await dx.post(f"{D}/orders/{oid}/reject", json={"reason": "Out of town this week"})
    assert rj.json()["status"] == "REJECTED"
    assert (await r2.get(f"{P}/orders/{oid}")).json()["decision_reason"] == "Out of town this week"
    # deliver: short on one line; stock leaves, reservation released, SALE movement
    det = (await dx.get(f"{D}/orders/{sid}")).json()
    line_p2 = next(l for l in det["lines"] if l["sku"].startswith("POVU-DSH"))
    dl = await dx.post(f"{D}/orders/{sid}/deliver", json={"delivered": {line_p2["id"]: "8"}})
    assert dl.status_code == 200 and dl.json()["status"] == "DELIVERED" and dl.json()["total"] == 5 * 130 + 8 * 75
    s2 = {r["sku"]: r for r in (await dx.get(f"{D}/stock", params={"search": w.s})).json()}
    assert (s2[w.p1_sku]["on_hand"], s2[w.p1_sku]["reserved"]) == (15, 0) and s2[[k for k in s2 if "DSH" in k][0]]["on_hand"] == 92
    assert (await dx.post(f"{D}/orders/{sid}/deliver", json={})).status_code == 200         # repeat
    assert (await dx.post(f"{D}/orders/{sid}/reject", json={})).status_code == 409           # too late to reject
    d = (await r1.get(f"{P}/orders/{sid}")).json()
    assert d["tracking"]["stage"] == "delivered" and d["supplied_by"] == f"Dealer X {w.s}" and d["invoices"] == []
    listed = (await r1.get(f"{P}/orders")).json()
    assert {o["order_no"] for o in listed} == {big.json()["order_no"], small.json()["order_no"]}
    # a short delivery above the ordered quantity is refused (order a new one for that)
    o3 = (await r1.post(f"{P}/orders", json=_order("order-third-1", [(w.p1, 4)]))).json()
    await dx.post(f"{D}/orders/{o3['id']}/accept")
    l3 = (await dx.get(f"{D}/orders/{o3['id']}")).json()["lines"][0]
    assert (await dx.post(f"{D}/orders/{o3['id']}/deliver", json={"delivered": {l3["id"]: "5"}})).status_code == 422
    # withdrawing an accepted order releases the reservation
    assert (await dx.post(f"{D}/orders/{o3['id']}/reject", json={"reason": "damaged"})).json()["status"] == "REJECTED"
    s3 = {r["sku"]: r for r in (await dx.get(f"{D}/stock", params={"search": w.s})).json()}
    assert s3[w.p1_sku]["reserved"] == 0

    # ── reassignment: new orders go to the new dealer, the old order stays with X
    try:
        app.dependency_overrides[get_current_user] = lambda: staff()
        re = await st.post(f"{N}/assignments", json={"customer_id": str(w.r1), "distributor_id": str(w.dy), "reason": "shop moved"})
        assert re.status_code == 201 and re.json()["territory_mismatch"] is True
        hist = (await st.get(f"{N}/assignments", params={"customer_id": str(w.r1), "history": "true"})).json()
        assert [(h["distributor_name"], h["is_active"]) for h in hist if h["distributor_id"] in (str(w.dx), str(w.dy))] and len(hist) == 2
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert (await dy.put(f"{D}/prices/{w.p1}", json={"price": "125"})).status_code == 200
    after = await r1.post(f"{P}/orders", json=_order("order-after-1", [(w.p1, 1)]))
    assert after.status_code == 201 and after.json()["supplied_by"] == f"Dealer Y {w.s}" and after.json()["total"] == 125
    assert (await dy.get(f"{D}/orders")).json()[0]["order_no"] == after.json()["order_no"]
    assert (await dx.get(f"{D}/orders/{sid}")).status_code == 200 and (await dy.get(f"{D}/orders/{sid}")).status_code == 404

    # ── a suspended dealer: the retailer orders from the company again
    from app.models.distribution import Distributor, DistributorStatus
    async with AsyncSessionLocal() as db:
        (await db.get(Distributor, w.dy)).status = DistributorStatus.SUSPENDED
        await db.commit()
    assert (await r1.get(f"{P}/me")).json()["supplied_by"] is None
    fb = await r1.post(f"{P}/orders", json=_order("order-fallbk-1", [(w.p1, 1)]))
    assert fb.json()["order_no"].startswith("WEB-")
    assert (await dy.get(f"{D}/orders")).status_code == 403
    async with AsyncSessionLocal() as db:
        (await db.get(Distributor, w.dy)).status = DistributorStatus.ACTIVE
        await db.commit()

    # ── reports: whole chain
    try:
        app.dependency_overrides[get_current_user] = lambda: staff()
        by_dealer = (await st.get(f"{N}/reports/sell-out", params={"group_by": "dealer"})).json()
        x = next(r for r in by_dealer if r["dealer_id"] == str(w.dx))
        assert x["orders"] == 1 and x["quantity"] == 13 and x["value"] == 5 * 130 + 8 * 75
        assert [r["name"] for r in (await st.get(f"{N}/reports/sell-out", params={"group_by": "retailer", "distributor_id": str(w.dx)})).json()] == [f"Duka Umoja {w.s}"]
        skus = {r["sku"]: r for r in (await st.get(f"{N}/reports/sell-out", params={"group_by": "sku", "distributor_id": str(w.dx)})).json()}
        assert skus[w.p1_sku]["quantity"] == 5 and (await st.get(f"{N}/reports/sell-out", params={"group_by": "x"})).status_code == 422
        rep = {r["sku"]: r for r in (await st.get(f"{N}/reports/dealer-stock", params={"distributor_id": str(w.dx)})).json()}
        assert rep[w.p1_sku]["on_hand"] == 15 and rep[w.p1_sku]["sold_to_retailers"] == 5
        orders = (await st.get(f"{N}/orders", params={"distributor_id": str(w.dx), "status": "delivered"})).json()
        assert [o["status"] for o in orders] == ["DELIVERED"] and orders[0]["retailer"].startswith("Duka Umoja")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # ── notices: who is told what
    from app.services import connect_partner_events as ev
    async with AsyncSessionLocal() as db:
        assert (await ev._describe(db, f"dord:{sid}:PENDING"))[0] == w.cx          # new order -> the dealer's account
        assert (await ev._describe(db, f"dord:{sid}:ACCEPTED"))[0] == w.r1         # decision -> the retailer
        assert (await ev._describe(db, f"dord:{bid}:CANCELLED"))[0] == w.cx        # retailer cancelled -> the dealer
        o = await db.get(DealerOrder, uuid.UUID(oid))
        assert (await ev._describe(db, f"dord:{oid}:REJECTED"))[1]["reason"] == "Out of town this week" and o.decision_reason
        for lang in ("en", "sw", "tr"):
            assert all(f"dord:{s}" in ev.TEXT[lang] for s in ("PENDING", "ACCEPTED", "REJECTED", "DELIVERED", "CANCELLED"))
        assert {"dord:PENDING"} <= set(ev.TEXT["en"]) and "DealerOrder" in ev.TRACKED


async def test_dealer_purchases_use_tier_price_and_credit_then_receipt():
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.core.deps import get_current_user
    from app.models.sales import SalesOrder, SOLine, SOStatus

    w = await _world()
    st = _c()
    try:
        app.dependency_overrides[get_current_user] = lambda: staff()
        assert (await st.put(f"{N}/dealers/{w.dx}", json={"tier_id": str(w.gold), "customer_id": str(w.cx)})).status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    dx = await _login("dx", w)
    cat = {i["sku"]: i for i in (await dx.get(f"{P}/catalog", params={"search": w.s})).json()["items"]}
    assert cat[w.p1_sku]["unit_price"] == 100                                               # Gold list, not the 150 selling price
    assert (await dx.get(f"{P}/payment-options")).json()["default"] == "credit"
    over = await dx.post(f"{P}/orders", json=_order("buy-over-001", [(w.p1, 60)], payment_method="credit"))   # 6000 > limit 5000
    assert over.status_code == 409 and "credit limit" in over.json()["detail"]
    ok = await dx.post(f"{P}/orders", json=_order("buy-ok-0001", [(w.p1, 30)], payment_method="credit"))
    assert ok.status_code == 201 and ok.json()["status"] == "DRAFT" and ok.json()["total"] == 3000
    cash = await dx.post(f"{P}/orders", json=_order("buy-cash-001", [(w.p1, 60)], payment_method="cash"))   # not on credit: no credit check
    assert cash.status_code == 201
    # nothing to receive until the company ships it; then the dealer books it in once
    oid = ok.json()["id"]
    assert (await dx.post(f"{D}/purchases/{oid}/receive")).status_code == 409
    async with AsyncSessionLocal() as db:
        so = await db.get(SalesOrder, uuid.UUID(oid))
        so.status = SOStatus.SHIPPED
        for l in (await db.execute(select(SOLine).where(SOLine.so_id == so.id))).scalars():
            l.shipped_quantity = l.ordered_quantity
        await db.commit()
    assert [p["received"] for p in (await dx.get(f"{D}/purchases")).json() if p["id"] == oid] == [False]
    rc = await dx.post(f"{D}/purchases/{oid}/receive")
    assert rc.status_code == 200 and rc.json()["received"][0]["quantity"] == 30
    assert (await dx.post(f"{D}/purchases/{oid}/receive")).json()["received"] == []
    assert [r["on_hand"] for r in (await dx.get(f"{D}/stock", params={"search": w.s})).json() if r["sku"] == w.p1_sku] == [30]
    dy = await _login("dy", w)
    assert (await dy.post(f"{D}/purchases/{oid}/receive")).status_code == 404               # another dealer's order
    # the viewer role cannot change dealer data
    from app.models.portal import PortalUser, PortalUserRole
    async with AsyncSessionLocal() as db:
        u = (await db.execute(select(PortalUser).where(PortalUser.email == f"dx-{w.s}@example.com"))).scalar_one()
        u.role_type = PortalUserRole.VIEWER
        await db.commit()
    v = await _login("dx", w)
    assert (await v.get(f"{D}/stock")).status_code == 200
    assert (await v.put(f"{D}/prices/{w.p1}", json={"price": "130"})).status_code == 403
    assert (await v.post(f"{D}/stock/adjust", json={"product_id": str(w.p1), "new_quantity": "1"})).status_code == 403
