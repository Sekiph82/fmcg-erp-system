"""Synthetic POVU data for the M54.S02.T001 order-chain e2e on a DISPOSABLE database (DATABASE_URL): one finished-goods warehouse with stock, one
POVU product, a customer (Nairobi GPS) with an active portal account + BUYER, a second customer/partner (cross-account denial), a sales team
holder so the customer's CONNECT business room is created, a staff ERP login (sales rights, no 2FA) and a driver login (active SalesRep).
Prints `<partner hex> <suffix> <other partner hex>`; the synthetic ERP passwords go only to the gitignored file named by CHAIN_SECRETS.
CHAIN_ACCOUNT picks the partner's portal account type: CUSTOMER (default, list price 150), DISTRIBUTOR (linked ERP distributor with its own
active distributor price list: 120) or RETAILER (retail shop, list price 150).
`python chain_fixture.py sync` runs one customer-room reconcile pass (what the ERP worker loop does every 5 minutes) once the partner exists in Synapse."""
import asyncio
import json
import os
import sys
import uuid
from datetime import date
from decimal import Decimal


async def sync():
    from app.services.connect_directory import sync_customer_rooms
    out = await sync_customer_rooms()
    print({str(k): v if isinstance(v, dict) else repr(v) for k, v in out.items()})


async def inspect(order_id: str):
    """What the chain left in the ERP database for one order: the records, the stock movement, the CONNECT outbox and the audit trail."""
    from sqlalchemy import func, or_, select
    from app.db.session import AsyncSessionLocal
    from app.models.portal import PortalActivityLog as PortalActivity
    from app.models.delivery import ProofOfDelivery
    from app.models.inventory import StockMovement
    from app.models.notifications import ConnectPartnerEvent
    from app.models.sales import Invoice, SalesOrder, Shipment
    oid = uuid.UUID(order_id)
    async with AsyncSessionLocal() as db:
        so = await db.get(SalesOrder, oid)
        shs = (await db.execute(select(Shipment).where(Shipment.so_id == oid))).scalars().all()
        invs = (await db.execute(select(Invoice).where(Invoice.so_id == oid))).scalars().all()
        pods = (await db.execute(select(ProofOfDelivery).where(ProofOfDelivery.shipment_id.in_([s.id for s in shs])))).scalars().all()
        moved = (await db.execute(select(func.coalesce(func.sum(StockMovement.quantity), 0)).where(
            StockMovement.reference_number.in_([so.order_no] + [s.shipment_no for s in shs])))).scalar_one()
        ids = [str(oid)] + [str(s.id) for s in shs] + [str(i.id) for i in invs]
        events = (await db.execute(select(ConnectPartnerEvent.key, ConnectPartnerEvent.status).where(
            or_(*[ConnectPartnerEvent.key.like(f"%:{i}:%") for i in ids])))).all()
        # the trail: the partner's own steps (portal activity) and who did each staff step (actor columns on the records)
        partner = (await db.execute(select(PortalActivity.activity_type).where(PortalActivity.reference_id == str(oid)))).scalars().all()
        staff = {"confirmed_by": bool(so.confirmed_by_id and so.confirmed_at), "shipment_by": all(s.created_by_id for s in shs),
                 "invoice_by": all(i.created_by_id for i in invs), "pod_by": all(p.confirmed_by_id for p in pods)}
    print(json.dumps({"order": {"status": so.status.value, "source": so.source.value, "offline_id": so.offline_id, "notes": so.notes,
                                "distributor_id": str(so.distributor_id) if so.distributor_id else None},
                      "shipments": [s.status.value for s in shs], "invoices": [[i.status.value, float(i.total_amount)] for i in invs],
                      "pod": [{"signature": bool(p.signature_text or p.signature_key), "gps": p.gps_lat is not None} for p in pods],
                      "stock_moved": float(moved), "events": [list(e) for e in events], "partner_trail": [getattr(a, "value", a) for a in partner], "staff_trail": staff}))


async def main():
    from sqlalchemy import select
    from app.core.security import hash_password
    from app.db.session import AsyncSessionLocal
    from app.models.company import Company, UserCompanyAccess
    from app.models.ecosystem_identity import IdentityLink
    from app.models.field_sales import SalesRep
    from app.models.finance import AccountingPostingRule, AccountType, ChartOfAccount
    from app.models.inventory import Stock, StockType
    from app.models.master import Product, ProductCategory, UnitOfMeasure, Warehouse, WarehouseType
    from app.models.distribution import Distributor
    from app.models.price_list import PLAssignment, PLHeader, PLLine, PLStatus, PLType
    from app.models.portal import PortalAccount, PortalAccountStatus, PortalAccountType, PortalUser, PortalUserRole
    from app.models.role import AccessScope, Permission, Role
    from app.models.sales import Customer, CustomerChannel
    from app.models.user import User
    s = uuid.uuid4().hex[:6]
    kind = PortalAccountType(os.environ.get("CHAIN_ACCOUNT", "CUSTOMER"))
    unit = 120 if kind == PortalAccountType.DISTRIBUTOR else 150
    team = f"TEAM-{s}"
    pw = {"staff": uuid.uuid4().hex, "driver": uuid.uuid4().hex}
    async with AsyncSessionLocal() as db:
        co = (await db.execute(select(Company).order_by(Company.is_default.desc(), Company.created_at).limit(1))).scalar_one()
        wh = Warehouse(code=f"FG-{s}", name="POVU finished goods Nairobi", warehouse_type=WarehouseType.FINISHED_GOODS, is_active=True)
        prod = Product(sku=f"POVU-SAFI-500-{s}", name="POVU Safi dish liquid 500 ml", category=ProductCategory.HOUSEHOLD,
                       uom=UnitOfMeasure.PCS, selling_price=Decimal("150"), standard_cost=Decimal("90"))
        duka = Customer(code=f"DUKA-{s}", name="Duka Bora Kawangware",
                        channel=CustomerChannel.DISTRIBUTOR if kind == PortalAccountType.DISTRIBUTOR else CustomerChannel.RETAIL, currency="KES", sales_team_id=team,
                        gps_lat=Decimal("-1.2833000"), gps_lng=Decimal("36.8833000"), delivery_address="Kawangware, Nairobi",
                        email=f"duka-{s}@example.com", phone="0712345678", payment_terms_days=7)
        other = Customer(code=f"OTH-{s}", name="Mama Safi Duka Kibera", channel=CustomerChannel.RETAIL, currency="KES", sales_team_id=team)
        dist = Distributor(code=f"DIST-{s}", name="POVU Westlands Distributors", currency="KES")
        db.add_all([wh, prod, duka, other, dist])
        await db.flush()
        if kind == PortalAccountType.DISTRIBUTOR:   # the distributor's own price list, found through its assignment
            pl = PLHeader(price_list_code=f"PL-DIST-{s}", price_list_name="POVU distributor prices", currency="KES",
                          pl_type=PLType.DISTRIBUTOR, valid_from=date.today(), status=PLStatus.ACTIVE)
            db.add(pl)
            await db.flush()
            db.add_all([PLLine(header_id=pl.id, product_id=prod.id, uom="PCS", base_price=Decimal("120"), currency="KES"),
                        PLAssignment(header_id=pl.id, distributor_id=dist.id, valid_from=date.today())])
        db.add(Stock(stock_type=StockType.PRODUCT, warehouse_id=wh.id, product_id=prod.id, quantity_on_hand=Decimal("500"),
                     quantity_reserved=Decimal("0"), quantity_available=Decimal("500"), is_blocked=False))
        hexes = []
        for cust, name, role in ((duka, "Amina Achieng", PortalUserRole.BUYER), (other, "Baraka Otieno", PortalUserRole.BUYER)):
            acc = PortalAccount(account_code=f"PA-{cust.code}", account_type=kind if cust is duka else PortalAccountType.CUSTOMER, linked_customer_id=str(cust.id),
                                linked_distributor_id=str(dist.id) if cust is duka and kind == PortalAccountType.DISTRIBUTOR else None,
                                portal_status=PortalAccountStatus.ACTIVE, can_view_prices=True, preferred_language="en")
            db.add(acc)
            await db.flush()
            u = PortalUser(portal_account_id=acc.id, full_name=name, email=f"{name.split()[0].lower()}-{s}@example.com",
                           password_hash=hash_password(uuid.uuid4().hex), role_type=role, is_active=True)
            db.add(u)
            await db.flush()
            hexes.append(u.id.hex)
        # staff: sales rights (no finance/admin role, so no 2FA challenge), unscoped
        perms = []
        for code in ("sales.view", "sales.create", "sales.edit", "sales.view_all", "sales.create_all", "sales.edit_all"):
            p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
            if p is None:
                p = Permission(code=code, name=code, module="sales", action=code.split(".", 1)[1])
                db.add(p)
            perms.append(p)
        role = Role(name=f"chain-sales-{s}", description="synthetic M54.S02.T001 dispatcher", permissions=perms)
        db.add(role)
        staff = User(email=f"chainstaff-{s}@example.com", username=f"chainstaff{s}", full_name="Wanjiru Dispatcher",
                     hashed_password=hash_password(pw["staff"]), is_active=True, roles=[role])
        driver = User(email=f"chaindrv-{s}@example.com", username=f"chaindrv{s}", full_name=f"Juma Driver {s}",
                      hashed_password=hash_password(pw["driver"]), is_active=True)
        holder = User(email=f"chainteam-{s}@example.com", username=f"chainteam{s}", full_name="Rehema Sales Team",
                      hashed_password=hash_password(uuid.uuid4().hex), is_active=True)
        db.add_all([staff, driver, holder])
        await db.flush()
        db.add_all([SalesRep(user_id=driver.id, code=f"DRV-{s}", name=f"Juma Driver {s}", is_active=True),
                    UserCompanyAccess(user_id=staff.id, company_id=co.id, is_default=True),
                    UserCompanyAccess(user_id=driver.id, company_id=co.id, is_default=True),
                    # the sales-team holder (IdP-linked, never signed in to CONNECT) makes the customer's business room exist
                    UserCompanyAccess(user_id=holder.id, company_id=co.id),
                    IdentityLink(user_id=holder.id, issuer="http://localhost:8180/realms/povu", subject=f"chainteam-{uuid.uuid4()}"),
                    AccessScope(user_id=holder.id, scope_type="sales_team", scope_id=team, scope_name="Chain team", can_view=True)])
        # invoice-on-delivery posting rule
        recv = ChartOfAccount(code=f"CHAR{s}", name="Synthetic receivables", account_type=AccountType.ASSET, currency="KES")
        rev = ChartOfAccount(code=f"CHRV{s}", name="Synthetic revenue", account_type=AccountType.REVENUE, currency="KES")
        tax = ChartOfAccount(code=f"CHTX{s}", name="Synthetic tax payable", account_type=AccountType.LIABILITY, currency="KES")
        db.add_all([recv, rev, tax])
        await db.flush()
        db.add(AccountingPostingRule(source_module="sales", source_event="SALES_INVOICE_ISSUED", rule_name=f"Synthetic chain invoice {s}",
                                     debit_account_id=recv.id, credit_account_id=rev.id, tax_account_id=tax.id, priority=1, is_active=True))
        await db.commit()
        warehouse_id = str(wh.id)
    with open(os.environ["CHAIN_SECRETS"], "w", encoding="utf-8") as f:
        json.dump({"staff": [f"chainstaff{s}", pw["staff"]], "driver": [f"chaindrv{s}", pw["driver"]], "warehouse_id": warehouse_id, "driver_name": f"Juma Driver {s}",
                   "today": date.today().isoformat(), "unit_price": unit, "account": kind.value}, f)
    print(hexes[0], s, hexes[1])


asyncio.run(sync() if sys.argv[1:] == ["sync"] else inspect(sys.argv[2]) if sys.argv[1:2] == ["inspect"] else main())
