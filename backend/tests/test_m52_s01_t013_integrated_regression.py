"""M52.S01.T013 finance / CPQ / manufacturing / GL integrated regression (DB part needs M52_DB=1).

Real services and public endpoints, one synthetic POVU chain, synthetic posting rules (no real accounts):

  lead form -> consent -> opportunity -> customer (company/branch scoped, credit limit) -> CPQ quote with a discount needing a
  second person -> local e-signature -> sales order -> credit check -> allocate (stock reservation) <- production run made from
  a PO/GRN raw lot (raw issue -> WIP -> FG receipt, FG QC, release) -> pick -> dispatch -> POD (invoice + GL) -> M-Pesa link
  (Daraja simulator) -> finance confirms (payment/allocation) -> complaint recall -> forward/backward trace.
Separate legs: supplier invoice (three-way match) -> AP -> supplier payment; payroll (employee and employer rules).
Final test: every journal in the database balances, no source is booked twice, trial balance debit == credit.

COGS on invoicing and sales return -> credit note -> restock -> ledger are asserted inside the chain test (M52.S01.T015).
"""
from __future__ import annotations

import importlib.util
import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

DB = pytest.mark.skipif(os.environ.get("M52_DB") != "1", reason="requires the task-owned disposable PostgreSQL")
ZERO = Decimal("0")


@pytest.fixture(autouse=True)
async def _dispose_engine():
    yield
    if os.environ.get("M52_DB") == "1":
        from app.db.session import engine
        await engine.dispose()


def _client():
    from app.main import app
    import random
    ip = f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 50000)), base_url="http://erp.test")


def _guard_db():
    from app.db.session import engine
    assert engine.url.host in {"127.0.0.1", "localhost", "::1"} and engine.url.password is None
    assert engine.url.port != 5432, "never the dev database"


async def _actor(db, *codes, name="POVU staff"):
    from app.models.role import Permission, Role
    from app.models.user import User
    perms = []
    for code in codes:
        p = (await db.execute(select(Permission).where(Permission.code == code))).scalar_one_or_none()
        if p is None:
            p = Permission(code=code, module=code.split(".")[0], action=code.split(".", 1)[1], name=code, is_active=True)
            db.add(p)
            await db.flush()
        perms.append(p)
    tag = uuid.uuid4().hex
    u = User(email=f"m52-{tag[:12]}@example.com", username=f"m52{tag}", full_name=name,
             hashed_password="synthetic-test-only-not-a-credential", is_active=True, is_superuser=False,
             roles=[Role(name=f"POVU m52 role {tag}", is_active=True, permissions=perms)])
    db.add(u)
    await db.flush()
    return u.id


def _acting(user):
    """Dependency override that also makes the request act in the factory company (what get_current_user does for a real user)."""
    async def dep():
        from app.core.tenant_context import current_company_id
        current_company_id.set(globals().get("_FACTORY_COMPANY"))
        return user
    return dep


async def _load(db, uid):
    from app.models.role import Role
    from app.models.user import User
    return (await db.execute(select(User).where(User.id == uid).execution_options(populate_existing=True).options(
        selectinload(User.roles).selectinload(Role.permissions), selectinload(User.roles).selectinload(Role.access_scopes),
        selectinload(User.access_scopes)))).scalar_one()


def _as(user):
    perms = [SimpleNamespace(code=p.code, module=p.module, action=p.action, is_active=True)
             for r in user.roles for p in r.permissions]
    return SimpleNamespace(id=user.id, username=user.username, email=user.email, full_name=user.full_name,
                           is_superuser=False, is_active=True, access_scopes=[], company_id=None,
                           roles=[SimpleNamespace(name="r", is_active=True, permissions=perms, access_scopes=[])])


def _callback(checkout, receipt, amount=1):
    item = [{"Name": "MpesaReceiptNumber", "Value": receipt}, {"Name": "Amount", "Value": amount}]
    return {"Body": {"stkCallback": {"MerchantRequestID": "m", "CheckoutRequestID": checkout, "ResultCode": 0,
                                     "ResultDesc": "ok", "CallbackMetadata": {"Item": item}}}}


async def _balance(db, account_id) -> Decimal:
    """Posted debit minus credit of one ledger account."""
    from app.models.finance import JournalEntry, JournalLine, JournalStatus
    v = (await db.execute(select(func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0))
                          .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
                          .where(JournalLine.account_id == account_id, JournalEntry.status == JournalStatus.POSTED))).scalar_one()
    return Decimal(v)


async def _journals(db, source_event, source_id):
    from app.models.finance import JournalEntry
    return (await db.execute(select(JournalEntry).where(JournalEntry.source_event == source_event,
                                                        JournalEntry.source_id == source_id))).scalars().all()


async def _assert_balanced(db, journal_id):
    from app.models.finance import JournalLine
    d, c = (await db.execute(select(func.coalesce(func.sum(JournalLine.debit), 0), func.coalesce(func.sum(JournalLine.credit), 0))
                             .where(JournalLine.entry_id == journal_id))).one()
    assert d == c and d > 0, (journal_id, d, c)


async def _qc_template(db, name, qc_type):
    from app.models.quality import ParameterType, QCTemplate, QCTemplateParameter
    t = QCTemplate(name=name, qc_type=qc_type, is_mandatory=True, blocks_progression=True, release_required=True, is_active=True)
    db.add(t)
    await db.flush()
    db.add(QCTemplateParameter(template_id=t.id, parameter_name=f"{name} pH", parameter_type=ParameterType.NUMERIC,
                               unit="pH", target_value="7", min_value=Decimal("6"), max_value=Decimal("8"), is_critical=True))
    await db.flush()
    return t


@DB
@pytest.mark.asyncio
async def test_lead_to_cash_through_manufacturing_and_recall(monkeypatch):
    from app.api.v1.endpoints import collections as collections_api
    from app.api.v1.endpoints import crm_pipeline as crm_api
    from app.api.v1.endpoints import quotation as quote_api
    from app.api.v1.endpoints import returns_mgmt as returns_api
    from app.api.v1.endpoints import sales as sales_api
    from app.core.config import settings
    from app.core.deps import get_current_user
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.company import Branch, Company
    from app.models.crm import CRMLeadForm, CRMLeadSubmission, CRMRecord, CRMRoutingRule
    from app.models.field_ops import CashCollection
    from app.models.finance import (AccountingPeriod, AccountingPostingRule, AccountType, ChartOfAccount,
                                    InventoryAccountMapping, JournalEntry, OperationalPostingEvent, PeriodStatus)
    from app.models.inventory import CostLayer, Lot, MovementType, Stock, StockMovement
    from app.models.returns_mgmt import ReturnCondition, ReturnLine, ReturnOrder, ReturnReason, ReturnStatus
    from app.models.master import (Material, MaterialType, Product, ProductCategory, Supplier, UnitOfMeasure, Warehouse,
                                   WarehouseType)
    from app.models.procurement import GoodsReceipt, GRNLine, POLine, POStatus, PurchaseOrder
    from app.models.production import ProductionOrder, ProductionOrderStatus
    from app.models.quality import QCDecision, QCInspection, QCTemplateParameter, QCTestResult, QCType
    from app.models.quotation import Quotation, QuoteStatus
    from app.models.recipe import Recipe, RecipeItem, RecipeStatus
    from app.models.sales import (Customer, Invoice, InvoiceStatus, Payment, SalesOrder, Shipment, ShipmentLine,
                                  ShipmentStatus, SOLine, SOStatus)
    from app.models.traceability import RecallHeader
    from app.schemas.crm import CRMCloseWonRequest, CRMConvertRequest
    from app.schemas.production import CompleteOrderRequest
    from app.schemas.quotation import QuotationCreate, QuotationLineCreate
    from app.schemas.sales import AllocateSORequest, DispatchShipmentRequest, ShipmentCreate, ShipmentLineCreate
    from app.services import crm_document_service as docs
    from app.services import crm_pipeline_service as pipeline
    from app.services import payment_link_service as pls, production_service, recall_service, sales_service, traceability_service
    from app.services import cpq_service as cpq
    from app.services.procurement_service import post_grn, post_grn_inventory_valuation
    from app.services.production_ledger_service import post_production_completion
    from app.services.qms_service import create_quality_gate_definition, release_lot
    from app.services.quality_service import make_decision, release_qc_quarantine

    _guard_db()
    s = uuid.uuid4().hex[:8]
    today = date.today()
    email = f"duka-{s}@example.com"
    monkeypatch.setattr(settings, "PROVIDER_EGRESS", "local")
    monkeypatch.setattr(settings, "MPESA_CALLBACK_SECRET", "cb-secret")
    pushes = []

    from app.services import mpesa_daraja_service as daraja

    async def live_push(phone, amount, reference, description="Payment"):     # the Daraja simulator accepts the push
        cid = f"ws_CO_LIVE_{uuid.uuid4().hex[:12]}"
        pushes.append(cid)
        return cid, "MR1", {"ResponseCode": "0", "CheckoutRequestID": cid}
    monkeypatch.setattr(daraja, "_stk_push_request", live_push)

    # ── set-up: people, ledger with sales AND production posting rules, scope, factory ─────────────────────────
    async with AsyncSessionLocal() as db:
        rep_id = await _actor(db, "crm.view_all", "crm.create_all", "crm.edit_all", "sales.view_all", "sales.create_all",
                              "sales.edit_all", "sales.convert_all", name="POVU Rep")
        mgr_id = await _actor(db, "sales.view_all", "sales.approve", "sales.approve_all", name="POVU Sales Manager")
        fin_id = await _actor(db, "finance.approve", "sales.view", name="POVU Finance")
        qa_id = await _actor(db, "quality.view", "quality.approve", "consumer_complaints.create", "consumer_complaints.view",
                             name="POVU QA Head")
        op_id = await _actor(db, name="POVU Operator")
        rel_id = await _actor(db, "quality.approve", name="POVU QA Releaser")   # four-eyes: not the inspector/decider
        drv_id = await _actor(db, "sales.view", "sales.create", name="POVU Driver")

        def acct(tag, name, typ):
            return ChartOfAccount(code=f"M52{tag}{s}", name=f"POVU {name}", account_type=typ, currency="KES")
        ar, rev, vat, mp = (acct("AR", "trade receivables", AccountType.ASSET), acct("RV", "sales revenue", AccountType.REVENUE),
                            acct("TX", "output VAT", AccountType.LIABILITY), acct("MP", "M-Pesa clearing", AccountType.ASSET))
        raw_inv, wip, fg_inv = (acct("RW", "raw material stock", AccountType.ASSET), acct("WP", "work in progress", AccountType.ASSET),
                                acct("FG", "finished goods stock", AccountType.ASSET))
        applied, grni = acct("OH", "overhead applied", AccountType.EXPENSE), acct("GR", "GRNI", AccountType.LIABILITY)
        cogs = acct("CG", "cost of goods sold", AccountType.EXPENSE)
        db.add_all([ar, rev, vat, mp, raw_inv, wip, fg_inv, applied, grni, cogs])
        await db.flush()
        prio = -int(time.time())
        db.add_all([
            AccountingPostingRule(source_module="sales", source_event="SALES_INVOICE_ISSUED", rule_name=f"POVU invoice {s}",
                                  debit_account_id=ar.id, credit_account_id=rev.id, tax_account_id=vat.id, priority=prio,
                                  is_active=True),
            AccountingPostingRule(source_module="sales", source_event="CUSTOMER_PAYMENT_RECEIVED_MPESA",
                                  rule_name=f"POVU M-Pesa {s}", credit_account_id=ar.id, clearing_account_id=mp.id,
                                  priority=prio, is_active=True),
            AccountingPostingRule(source_module="sales", source_event="SALES_COGS", rule_name=f"POVU COGS {s}",
                                  debit_account_id=cogs.id, credit_account_id=fg_inv.id, priority=prio, is_active=True),
            AccountingPostingRule(source_module="sales", source_event="SALES_CREDIT_NOTE", rule_name=f"POVU credit note {s}",
                                  debit_account_id=rev.id, credit_account_id=ar.id, tax_account_id=vat.id, priority=prio,
                                  is_active=True),
            AccountingPostingRule(source_module="production", source_event="RAW_MATERIAL_ISSUE", rule_name=f"POVU raw issue {s}",
                                  debit_account_id=wip.id, credit_account_id=raw_inv.id, priority=prio, is_active=True),
            AccountingPostingRule(source_module="production", source_event="CONVERSION_APPLIED", rule_name=f"POVU conversion {s}",
                                  debit_account_id=wip.id, credit_account_id=applied.id, priority=prio, is_active=True),
            AccountingPostingRule(source_module="production", source_event="FINISHED_GOODS_RECEIPT",
                                  rule_name=f"POVU FG receipt {s}", debit_account_id=fg_inv.id, credit_account_id=wip.id,
                                  priority=prio, is_active=True)])
        period = today.strftime("%Y-%m")
        if not await db.scalar(select(AccountingPeriod.id).where(AccountingPeriod.period_ym == period)):
            db.add(AccountingPeriod(period_ym=period, period_start=today.replace(day=1),
                                    period_end=(today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1),
                                    status=PeriodStatus.OPEN, notes="Synthetic M52 period."))
        db.add(CRMRoutingRule(name=f"POVU website leads {s}", priority=prio, active=True, conditions={"source_type": "WEBSITE"},
                              method="ROUND_ROBIN", user_ids=[str(rep_id)]))
        form = CRMLeadForm(slug=f"povu-shop-{s}", name=f"POVU shop sign-up {s}", title="Stock POVU in your shop",
                           consent_text="I agree that POVU may contact me about its products.", require_consent=True)
        company = Company(name=f"POVU Factory {s}", short_code=f"PV{s[:6].upper()}", country="Kenya", base_currency="KES")
        supplier = Supplier(code=f"M52-SUP-{s}", name=f"POVU base supplier {s}")
        raw_wh = Warehouse(code=f"M52-RAW-{s}", name=f"POVU raw {s}", warehouse_type=WarehouseType.RAW_MATERIAL)
        fg_wh = Warehouse(code=f"M52-FG-{s}", name=f"POVU FG {s}", warehouse_type=WarehouseType.FINISHED_GOODS)
        material = Material(code=f"M52-MAT-{s}", name=f"POVU detergent base {s}", material_type=MaterialType.RAW,
                            uom=UnitOfMeasure.KG, standard_cost=Decimal("1"))
        product = Product(sku=f"POVU-DET-1L-{s}", name=f"POVU Detergent 1 L {s}", category=ProductCategory.HOUSEHOLD,
                          uom=UnitOfMeasure.PCS, selling_price=Decimal("200"), standard_cost=Decimal("1"))
        db.add_all([form, company, supplier, raw_wh, fg_wh, material, product])
        await db.flush()
        branch = Branch(company_id=company.id, name=f"POVU Ruiru plant {s}", branch_code=f"R{s[:6]}")
        db.add(branch)
        await db.flush()
        from tenancy_fixture import adopt_this_transaction   # M52.S01.T017: masters + the rest of the test belong to this company
        await adopt_this_transaction(db, company.id)
        globals()["_FACTORY_COMPANY"] = company.id   # the company the rest of the flow acts for
        raw_wh.company_id = fg_wh.company_id = company.id
        db.add(InventoryAccountMapping(material_id=material.id, stock_type="MATERIAL", valuation_method="FIFO",
                                       inventory_account_id=raw_inv.id, grni_account_id=grni.id, is_active=True))
        recipe = Recipe(product_id=product.id, version="1", name=f"POVU detergent recipe {s}", status=RecipeStatus.APPROVED,
                        is_active=True)
        db.add(recipe)
        await db.flush()
        db.add(RecipeItem(recipe_id=recipe.id, material_id=material.id, line_no=1, quantity=Decimal("50"), unit="KG"))   # per planned batch of 50 pcs
        fg_t = await _qc_template(db, f"POVU FG {s}", QCType.FINISHED_GOODS)
        for code, gtype, event, module in ((f"M52FGR_{s}", "FINISHED_GOODS_QUALITY", "on_finished_goods_release", "Inventory"),
                                           (f"M52DSP_{s}", "FINISHED_GOODS_DISPATCH_QUALITY", "on_dispatch", "SALES")):
            await create_quality_gate_definition(db, {
                "code": code, "name": f"POVU {code}", "gate_type": gtype, "trigger_event": event, "target_module": module,
                "effective_from": today, "is_active": True, "is_mandatory": True, "required_template_ids": [fg_t.id]})
        po = PurchaseOrder(po_no=f"M52-PO-{s}", supplier_id=supplier.id, company_id=company.id, branch_id=branch.id,
                           currency="KES", exchange_rate=Decimal("1"), order_date=today, expected_delivery_date=today,
                           status=POStatus.ORDERED, created_by_id=op_id)
        db.add(po)
        await db.flush()
        po_line = POLine(po_id=po.id, line_no=1, material_id=material.id, ordered_quantity=Decimal("100"), unit="KG",
                         unit_price=Decimal("1"))
        db.add(po_line)
        await db.flush()
        grn = GoodsReceipt(grn_no=f"M52-GRN-{s}", po_id=po.id, company_id=company.id, branch_id=branch.id, received_date=today,
                           received_by_id=op_id, warehouse_id=raw_wh.id)
        db.add(grn)
        await db.flush()
        db.add(GRNLine(grn_id=grn.id, po_line_id=po_line.id, material_id=material.id, unit="KG",
                       received_quantity=Decimal("100"), accepted_quantity=Decimal("100"), rejected_quantity=Decimal("0"),
                       lot_number=f"POVU-RAW-{s}"))
        await db.commit()
        ids = SimpleNamespace(form=form.id, product=product.id, material=material.id, raw_wh=raw_wh.id, fg_wh=fg_wh.id,
                              recipe=recipe.id, grn=grn.id, ar=ar.id, rev=rev.id, vat=vat.id, mp=mp.id, raw=raw_inv.id,
                              wip=wip.id, fg=fg_inv.id, applied=applied.id, grni=grni.id, cogs=cogs.id, company=company.id, branch=branch.id,
                              po=po.id)
        await post_grn(db, await db.get(GoodsReceipt, ids.grn), op_id)       # stock in + valuation journal (Dr raw / Cr GRNI)
        await db.commit()
        raw_lot_id = (await db.execute(select(Lot.id).where(Lot.lot_number == f"POVU-RAW-{s}"))).scalar_one()

        # raw receipt: quantity, cost layer and ledger agree; replaying the valuation books nothing twice
        raw_stock = (await db.execute(select(Stock).where(Stock.material_id == ids.material, Stock.warehouse_id == ids.raw_wh))).scalar_one()
        assert raw_stock.quantity_on_hand == Decimal("100")
        layer_value = (await db.execute(select(func.sum(CostLayer.total_value)).where(CostLayer.material_id == ids.material))).scalar_one()
        assert layer_value == Decimal("100") == await _balance(db, ids.raw) == -await _balance(db, ids.grni)
        replay = await post_grn_inventory_valuation(db, ids.grn, op_id)
        assert replay["idempotent_replay"] is True and await _balance(db, ids.raw) == Decimal("100")

    async with _client() as c:
        # ── 1. website lead → consent → scored/routed lead ──────────────────────────────────────────────────────
        r = await c.post(f"/api/v1/public/lead-forms/povu-shop-{s}/submit", json={
            "company_name": f"Duka Moja {s}", "contact_person_name": "Achieng Otieno", "contact_email": email,
            "contact_phone": "0712345678", "consent": True, "utm_source": "facebook", "utm_medium": "cpc",
            "utm_campaign": f"povu-launch-{s}", "message": "We want POVU Detergent for our shop."})
        assert r.status_code == 202, r.text
        from app.services import crm_outbound_service as outbound
        tok = outbound.confirm_token(email)
        assert (await c.post(f"/api/v1/public/consent-confirm?t={tok}")).status_code == 200
    async with AsyncSessionLocal() as db:
        sub = (await db.execute(select(CRMLeadSubmission).where(CRMLeadSubmission.form_id == ids.form))).scalar_one()
        assert sub.status == "ACCEPTED" and sub.crm_record_id
        lead_id = sub.crm_record_id
        opp = await pipeline.convert_to_opportunity(db, str(lead_id), CRMConvertRequest(
            expected_revenue=Decimal("3400"), expected_close_date=today + timedelta(days=14)))
        assert opp.record_type.value == "OPPORTUNITY"
        out = await crm_api.ensure_record_customer(str(lead_id), db, await _load(db, rep_id))
        cust_id = uuid.UUID(out["customer_id"])
        # the shop belongs to the factory's company and branch; every later document must carry that scope
        cust = await db.get(Customer, cust_id)
        cust.company_id, cust.branch_id, cust.credit_limit = ids.company, ids.branch, Decimal("4000")
        from sqlalchemy import text as _text   # M52.S01.T017: the lead the quote points at belongs to the factory company too
        await db.execute(_text("UPDATE crm_records SET company_id = :c WHERE id = :l"), {"c": ids.company, "l": lead_id})
        await db.commit()

        # ── 2. production: approved recipe → released → started → completed (raw issue, WIP, FG receipt) ─────────
        order = ProductionOrder(order_no=f"M52-MO-{s}", product_id=ids.product, recipe_id=ids.recipe,
                                planned_quantity=Decimal("50"), uom="PCS", status=ProductionOrderStatus.PLANNED,
                                target_warehouse_id=ids.fg_wh, source_warehouse_id=ids.raw_wh, created_by=op_id,
                                scheduled_start=datetime.now(timezone.utc), scheduled_end=datetime.now(timezone.utc),
                                batch_no=f"POVU-FG-{s}")
        db.add(order)
        await db.commit()
        mo = order.id
        await production_service.approve_order(db, await db.get(ProductionOrder, mo), qa_id)
        await db.commit()
        await production_service.release_order(db, await db.get(ProductionOrder, mo), op_id)
        await db.commit()
        await production_service.start_order(db, await db.get(ProductionOrder, mo),
                                             datetime.now(timezone.utc) - timedelta(minutes=30), op_id)
        await db.commit()
        await production_service.complete_order(db, await db.get(ProductionOrder, mo), CompleteOrderRequest(
            actual_quantity=Decimal("50"), source_warehouse_id=ids.raw_wh, material_lot_ids={ids.material: raw_lot_id}), op_id)
        await db.commit()
        assert (await db.get(ProductionOrder, mo)).status == ProductionOrderStatus.COMPLETED

        # quantity + valuation continuity raw → WIP → FG: 100 kg bought, 50 kg issued, 50 pcs made
        raw_stock = (await db.execute(select(Stock).where(Stock.material_id == ids.material, Stock.warehouse_id == ids.raw_wh)
                                      .execution_options(populate_existing=True))).scalar_one()
        assert raw_stock.quantity_on_hand == Decimal("50")
        fg_lot_id = (await db.execute(select(Lot.id).where(Lot.lot_number == f"POVU-FG-{s}", Lot.product_id == ids.product))).scalar_one()
        fg_stock = (await db.execute(select(Stock).where(Stock.lot_id == fg_lot_id))).scalar_one()
        fg_stock_id = fg_stock.id
        assert fg_stock.quantity_on_hand == Decimal("50") and fg_stock.is_blocked is True
        pj = await _journals(db, "PRODUCTION_COMPLETED", mo)
        assert len(pj) == 1 and pj[0].is_posted                       # production posting rules produced exactly one journal
        await _assert_balanced(db, pj[0].id)
        conversion = -await _balance(db, ids.applied)                  # labour/machine/energy applied (0 with no routing data)
        assert await _balance(db, ids.raw) == Decimal("50") == raw_stock.quantity_on_hand * Decimal("1")   # 50 kg x KES 1
        assert await _balance(db, ids.wip) == ZERO                    # nothing stranded in WIP
        assert await _balance(db, ids.fg) == Decimal("50") + conversion == fg_stock.quantity_on_hand * Decimal("1") + conversion
        # replay of the completion posting: same journal, no second one
        again = await post_production_completion(db, await db.get(ProductionOrder, mo), op_id)
        assert again.id == pj[0].id and len(await _journals(db, "PRODUCTION_COMPLETED", mo)) == 1
        assert await _balance(db, ids.fg) == Decimal("50") + conversion

        # FG QC → release
        insp_ids = (await db.execute(select(QCInspection.id).where(QCInspection.production_order_id == mo,
                                                                   QCInspection.qc_type == QCType.FINISHED_GOODS))).scalars().all()
        assert insp_ids
        for insp_id in insp_ids:
            insp = await db.get(QCInspection, insp_id)
            for param in (await db.execute(select(QCTemplateParameter).where(
                    QCTemplateParameter.template_id == insp.template_id))).scalars():
                db.add(QCTestResult(inspection_id=insp_id, template_parameter_id=param.id, parameter_name=param.parameter_name,
                                    parameter_type=param.parameter_type, unit=param.unit, numeric_value=Decimal("7"),
                                    min_spec=param.min_value, max_spec=param.max_value, is_passed=True,
                                    is_critical=param.is_critical, tested_by_id=qa_id))
            await db.commit()
            await make_decision(db, await db.get(QCInspection, insp_id), QCDecision.ACCEPT, qa_id, "POVU FG accepted", False, False)
            await db.commit()
        await release_qc_quarantine(db, await db.get(QCInspection, insp_ids[0]), rel_id, "FG release")
        await db.commit()
        await release_lot(db, fg_lot_id, rel_id, "POVU QA lot release")
        await db.commit()
        fg_stock = await db.get(Stock, fg_stock_id)
        await db.refresh(fg_stock)
        assert fg_stock.is_blocked is False
        assert str(raw_lot_id) in repr(await traceability_service.backward_trace(db, fg_lot_id))

        # ── 3. CPQ quote: discount needs a second person, e-signature, order with credit check ───────────────────
        rep, mgr = await _load(db, rep_id), await _load(db, mgr_id)
        q = await quote_api.create_quote(QuotationCreate(
            customer_id=cust_id, crm_record_id=lead_id, quote_date=today, valid_until=today + timedelta(days=30), currency="KES",
            lines=[QuotationLineCreate(line_no=1, product_id=ids.product, qty=Decimal("20"), unit="PCS",
                                       unit_price=Decimal("200"), discount_pct=Decimal("15"), tax_rate=Decimal("16"))]), db, rep)
        quote_id = q.id
        assert q.approval_status == "PENDING_DISCOUNT"
        with pytest.raises(HTTPException) as e:
            await quote_api.send_quote(quote_id, db, rep)
        assert e.value.status_code == 409
        await db.rollback()
        with pytest.raises(HTTPException) as e:                        # price setter cannot approve own discount
            await quote_api.approve_discount(quote_id, quote_api.DiscountDecisionIn(), db, await _load(db, rep_id))
        assert e.value.status_code == 403
        await db.rollback()
        ok = await quote_api.approve_discount(quote_id, quote_api.DiscountDecisionIn(), db, await _load(db, mgr_id))
        assert ok.approval_status == "DISCOUNT_APPROVED"
        st = await cpq.approval_state(db, await cpq._quote(db, quote_id))
        assert st["complete"] and [lv["level"] for lv in st["levels"]] == [1]
        q_row = await cpq._quote(db, quote_id)
        assert (q_row.total_amount, q_row.tax_amount, q_row.grand_total) == (Decimal("3400.0000"), Decimal("544.0000"), Decimal("3944.0000"))
        assert (q_row.company_id, q_row.branch_id) == (ids.company, ids.branch)          # scope inherited from the customer
        assert (await quote_api.send_quote(quote_id, db, await _load(db, rep_id))).status == QuoteStatus.SENT
        token = (await quote_api.create_share_link(quote_id, quote_api.ShareLinkIn(), db, await _load(db, rep_id)))["url"].rsplit("/d/", 1)[1]
        code = await docs.request_signer_code(db, await docs.resolve(db, token), email)
        await db.commit()
    async with _client() as c:                                         # customer e-signs through the local simulator
        doc = await c.get(f"/api/v1/public/documents/{token}")
        assert doc.status_code == 200, doc.text
        d = await c.post(f"/api/v1/public/documents/{token}/decision", json={
            "decision": "ACCEPTED", "signer_name": "Achieng Otieno", "signer_email": email,
            "document_hash": doc.json()["document_hash"], "agree": True, "code": code})
        assert d.status_code == 200 and d.json()["decision"] == "ACCEPTED", d.text

    async with AsyncSessionLocal() as db:
        assert (await db.get(Quotation, quote_id)).status == QuoteStatus.ACCEPTED
        won = await pipeline.close_won(db, str(lead_id), CRMCloseWonRequest(final_revenue=Decimal("3400")))
        assert won.assigned_customer_id == cust_id
        conv = await quote_api.convert_to_so(quote_id, db, await _load(db, rep_id))
        so_id = uuid.UUID(str(conv["so_id"]))
        so = await db.get(SalesOrder, so_id)
        assert (so.company_id, so.branch_id, so.customer_id) == (ids.company, ids.branch, cust_id)
        line = (await db.execute(select(SOLine).where(SOLine.so_id == so_id))).scalar_one()
        assert (line.ordered_quantity, line.discount_pct, line.tax_rate) == (Decimal("20"), Decimal("0.1500"), Decimal("0.1600"))
        chk = await sales_service.get_credit_check(db, cust_id, Decimal("3944"))
        assert chk.can_confirm and chk.credit_available == Decimal("4000")
        assert (await sales_api.confirm_order(so_id, db, await _load(db, rep_id))).status == SOStatus.CONFIRMED
        alloc = await sales_api.allocate_order(so_id, AllocateSORequest(warehouse_id=ids.fg_wh), db, await _load(db, rep_id))
        assert alloc.status == SOStatus.ALLOCATED
        fg_stock = await db.get(Stock, fg_stock_id)
        await db.refresh(fg_stock)
        assert (fg_stock.quantity_on_hand, fg_stock.quantity_reserved) == (Decimal("50"), Decimal("20"))   # reserved, not yet out

        # ── 4. pick → dispatch: on-hand falls by exactly the shipped quantity, reservation released ─────────────
        ship = await sales_api.create_shipment(ShipmentCreate(
            shipment_no=f"M52-SH-{s}", so_id=so_id, warehouse_id=ids.fg_wh, scheduled_date=today,
            lines=[ShipmentLineCreate(so_line_id=line.id, product_id=ids.product, lot_id=fg_lot_id, quantity=Decimal("20"),
                                      unit="PCS")]), db, await _load(db, op_id))
        ship_id = ship.id
        await sales_api.start_picking(ship_id, db, await _load(db, op_id))
        ship_line_id = (await db.execute(select(ShipmentLine.id).where(ShipmentLine.shipment_id == ship_id))).scalar_one()
        await sales_api.pick_line(ship_id, ship_line_id, db, await _load(db, op_id))
        disp = await sales_api.dispatch_shipment(ship_id, DispatchShipmentRequest(), db, await _load(db, op_id))
        assert disp.status == ShipmentStatus.DISPATCHED
        fg_stock = await db.get(Stock, fg_stock_id)
        await db.refresh(fg_stock)
        assert (fg_stock.quantity_on_hand, fg_stock.quantity_reserved) == (Decimal("30"), ZERO)
        drv = _as(await _load(db, drv_id))

    # ── 5. POD invoices once (replayed POD: same row, no second invoice or journal) ────────────────────────────────
    app.dependency_overrides[get_current_user] = _acting(drv)
    try:
        async with _client() as c:
            body = {"shipment_id": str(ship_id), "received_by": "Achieng Otieno", "signature_text": "AO"}
            p1 = await c.post("/api/v1/delivery/pod", json=body)
            assert p1.status_code == 201, p1.text
            assert (await c.post("/api/v1/delivery/pod", json=body)).json()["id"] == p1.json()["id"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    async with AsyncSessionLocal() as db:
        invs = (await db.execute(select(Invoice).where(Invoice.shipment_id == ship_id))).scalars().all()
        assert len(invs) == 1
        inv = invs[0]
        inv_id = inv.id
        assert (inv.status, inv.subtotal, inv.tax_amount, inv.total_amount, inv.currency) == (
            InvoiceStatus.ISSUED, Decimal("3400.00"), Decimal("544.00"), Decimal("3944.00"), "KES")
        ij = await _journals(db, "SALES_INVOICE_ISSUED", inv_id)
        assert len(ij) == 1 and ij[0].is_posted
        await _assert_balanced(db, ij[0].id)
        replayed = await sales_service._post_invoice_to_gl(db, inv, fin_id)          # posting replay returns the same journal
        assert replayed.id == ij[0].id and len(await _journals(db, "SALES_INVOICE_ISSUED", inv_id)) == 1
        assert await _balance(db, ids.ar) == Decimal("3944.00")
        assert await _balance(db, ids.rev) == Decimal("-3400.00") and await _balance(db, ids.vat) == Decimal("-544.00")
        # company/branch scope of every document of the chain (invoice, shipment, payment carry it through the order)
        scope = (await db.execute(select(SalesOrder.company_id, SalesOrder.branch_id, Customer.company_id, Customer.branch_id)
                                  .join(Customer, Customer.id == SalesOrder.customer_id)
                                  .join(Invoice, Invoice.so_id == SalesOrder.id).where(Invoice.id == inv_id))).one()
        assert tuple(scope) == (ids.company, ids.branch, ids.company, ids.branch)
        assert (await db.execute(select(Shipment.id).join(SalesOrder, SalesOrder.id == Shipment.so_id)
                                 .where(Shipment.id == ship_id, SalesOrder.company_id == ids.company))).scalar_one()
        # COGS: the cost of the 20 pcs invoiced left finished-goods stock once, at FIFO cost (KES 1 per pc + conversion)
        cj = await _journals(db, "SALES_COGS", ship_id)
        assert len(cj) == 1
        await _assert_balanced(db, cj[0].id)
        unit_cost = Decimal(str((await db.get(SOLine, line.id)).cost_price))
        assert unit_cost > 0 and await _balance(db, ids.cogs) == unit_cost * 20
        assert await _balance(db, ids.fg) == (Decimal("50") + conversion) - unit_cost * 20         # shipped value left FG

        async def fg_layers():
            return (await db.execute(select(func.coalesce(func.sum(CostLayer.qty_remaining), 0),
                                            func.coalesce(func.sum(CostLayer.total_value), 0))
                                     .where(CostLayer.product_id == ids.product, CostLayer.is_exhausted.is_(False)))).one()
        assert tuple(await fg_layers()) == (Decimal("30"), await _balance(db, ids.fg))            # layers == ledger, 30 pcs
        again = await sales_service._post_cogs_to_gl(db, await db.get(Shipment, ship_id), fin_id)   # replay: no second cost
        assert again.id == cj[0].id and len(await _journals(db, "SALES_COGS", ship_id)) == 1
        assert tuple(await fg_layers()) == (Decimal("30"), await _balance(db, ids.fg))

        # Return -> credit note -> ledger: 5 pcs resaleable back to stock, then 5 pc QUALITY_ISSUE received blocked for QC
        returns = []
        for n, (qty, reason) in enumerate(((5, ReturnReason.OTHER), (5, ReturnReason.QUALITY_ISSUE))):
            r_ = ReturnOrder(return_no=f"M52-RET-{s}-{n}", original_so_id=so_id, customer_id=cust_id, return_date=today,
                             reason=reason, status=ReturnStatus.SUBMITTED, created_by_id=op_id)
            db.add(r_)
            await db.flush()
            db.add(ReturnLine(return_id=r_.id, product_id=ids.product, lot_id=fg_lot_id, quantity=Decimal(qty), unit="PCS",
                              unit_price=Decimal("200"), return_reason=reason, condition=ReturnCondition.RESALEABLE))
            returns.append(r_.id)
        await db.commit()
        res1 = await returns_api.approve_return(returns[0], db, await _load(db, mgr_id))
        res2 = await returns_api.approve_return(returns[1], db, await _load(db, mgr_id))
        assert res1["status"] == "PROCESSED" and res1["credit_note_no"].startswith("CN-")
        assert res2["credit_note_no"] != res1["credit_note_no"]
        with pytest.raises(HTTPException) as e:                         # approving twice: 409, nothing booked again
            await returns_api.approve_return(returns[0], db, await _load(db, mgr_id))
        assert e.value.status_code == 409
        await db.rollback()
        credit1, credit2 = Decimal("986.00"), Decimal("986.00")        # 5 x 170 + 16 % each
        for rid in returns:
            for ev in ("SALES_CREDIT_NOTE", "SALES_RETURN_RESTOCK"):
                js = await _journals(db, ev, rid)
                assert len(js) == 1
                await _assert_balanced(db, js[0].id)
        inv = await db.get(Invoice, inv_id)
        await db.refresh(inv)
        outstanding = Decimal("3944.00") - credit1 - credit2
        assert (inv.paid_amount, inv.status) == (credit1 + credit2, InvoiceStatus.PARTIALLY_PAID)
        assert await _balance(db, ids.ar) == outstanding == inv.total_amount - inv.paid_amount     # AR ledger == AR sub-ledger
        assert await _balance(db, ids.rev) == Decimal("-3400.00") + 10 * Decimal("170")
        assert await _balance(db, ids.vat) == Decimal("-544.00") + Decimal("272.00")
        assert await _balance(db, ids.cogs) == unit_cost * 10
        assert await _balance(db, ids.fg) == (Decimal("50") + conversion) - unit_cost * 10           # restock returned its value
        credit_pays = (await db.execute(select(Payment).where(Payment.invoice_id == inv_id, Payment.method == "credit_note"))).scalars().all()
        assert len(credit_pays) == 2
        fg_rows = (await db.execute(select(Stock.quantity_on_hand, Stock.is_blocked).where(
            Stock.product_id == ids.product, Stock.warehouse_id == ids.fg_wh).order_by(Stock.is_blocked))).all()
        assert [tuple(r) for r in fg_rows] == [(Decimal("35"), False), (Decimal("5"), True)]     # 30 + 5 resaleable; 5 quarantined
        assert tuple(await fg_layers()) == (Decimal("40"), await _balance(db, ids.fg))            # FG value continuity
        assert (await db.execute(select(func.count()).select_from(StockMovement).where(
            StockMovement.movement_type == MovementType.RETURN, StockMovement.reference_number.like(f"M52-RET-{s}-%")))).scalar_one() == 2
        due = f"{outstanding:.2f}"

        # credit check on the next order: 1972 outstanding (after credit notes) + 232 > 2100 limit, refused before stock is reserved
        (await db.get(Customer, cust_id)).credit_limit = Decimal("2100")
        await db.commit()
        so2 = SalesOrder(order_no=f"M52-SO2-{s}", customer_id=cust_id, order_date=today, requested_delivery_date=today,
                         status=SOStatus.DRAFT, currency="KES", company_id=ids.company, branch_id=ids.branch)
        db.add(so2)
        await db.flush()
        db.add(SOLine(so_id=so2.id, line_no=1, product_id=ids.product, ordered_quantity=Decimal("1"), unit="PCS",
                      unit_price=Decimal("200"), discount_pct=ZERO, tax_rate=Decimal("0.16")))
        await db.commit()
        so2_id = so2.id
        with pytest.raises(HTTPException) as e:
            await sales_api.confirm_order(so2_id, db, await _load(db, rep_id))
        assert e.value.status_code == 422 and "Credit limit exceeded" in e.value.detail
        await db.rollback()
        fg_stock = await db.get(Stock, fg_stock_id)
        await db.refresh(fg_stock)
        assert fg_stock.quantity_reserved == ZERO
        link, pay_token = await pls.create(db, inv_id, fin_id, 14, False)
        await db.commit()

    # ── 6. M-Pesa payment (Daraja simulator) → finance confirms → payment allocated to the invoice, once ──────────
    async with _client() as c:
        assert (await c.get(f"/api/v1/public/pay/{pay_token}")).json()["amount_due"] == due
        r = await c.post(f"/api/v1/public/pay/{pay_token}/mpesa", json={"phone": "0712345678"})
        assert r.status_code == 200 and r.json()["simulated"] is False, r.text
        assert (await c.post("/api/v1/integrations/mpesa/callback?token=cb-secret",
                             json=_callback(pushes[0], f"QP{s.upper()}", int(Decimal(due))))).status_code == 200
        # the same callback delivered again must not create a second collection or payment
        assert (await c.post("/api/v1/integrations/mpesa/callback?token=cb-secret",
                             json=_callback(pushes[0], f"QP{s.upper()}", int(Decimal(due))))).status_code == 200
    async with AsyncSessionLocal() as db:
        cols = (await db.execute(select(CashCollection).where(CashCollection.invoice_id == inv_id))).scalars().all()
        assert len(cols) == 1 and cols[0].status == "PENDING" and cols[0].amount == outstanding
        col_id = cols[0].id
        assert (await db.get(Invoice, inv_id)).paid_amount == credit1 + credit2     # credit notes only, no cash yet
        assert (await collections_api.confirm(col_id, db, await _load(db, fin_id)))["status"] == "CONFIRMED"
        with pytest.raises(HTTPException) as e:                        # confirming twice never pays twice
            await collections_api.confirm(col_id, db, await _load(db, fin_id))
        assert e.value.status_code == 409
        await db.rollback()
        inv = await db.get(Invoice, inv_id)
        await db.refresh(inv)
        assert inv.status == InvoiceStatus.PAID and inv.paid_amount == inv.total_amount
        pays = (await db.execute(select(Payment).where(Payment.invoice_id == inv_id, Payment.method == "mpesa"))).scalars().all()
        assert len(pays) == 1
        pj_ = await _journals(db, "CUSTOMER_PAYMENT_RECEIVED_MPESA", pays[0].id)
        assert len(pj_) == 1
        await _assert_balanced(db, pj_[0].id)
        # AR control account reconciles with the open invoices of this company's customer
        open_ar = sum((max(i.total_amount - i.paid_amount, ZERO) for i in (await db.execute(
            select(Invoice).where(Invoice.customer_id == cust_id))).scalars()), ZERO)
        assert await _balance(db, ids.ar) == open_ar == ZERO
        assert await _balance(db, ids.mp) == outstanding
        # no unbooked or double-booked posting event of this chain
        pending = (await db.execute(select(func.count()).select_from(OperationalPostingEvent).where(
            OperationalPostingEvent.status != "POSTED",
            OperationalPostingEvent.source_id.in_([str(inv_id), str(pays[0].id), str(mo)])))).scalar_one()
        assert pending == 0
        qa = _as(await _load(db, qa_id))

    # ── 7. SAFETY complaint on the FG lot → recall → forward trace reaches the shop; initiating twice is refused ──
    app.dependency_overrides[get_current_user] = _acting(qa)
    try:
        async with _client() as c:
            cc = await c.post("/api/v1/consumer-complaints/", json={
                "consumer_name": "Wanjiku", "channel": "PHONE", "product_name": f"POVU Detergent 1 L {s}",
                "lot_number": f"POVU-FG-{s}", "severity": "SAFETY", "description": "Skin irritation after use"})
            assert cc.status_code == 201 and cc.json()["recall_triggered_flag"] is True, cc.text
            rc = await c.post(f"/api/v1/consumer-complaints/{cc.json()['id']}/initiate-recall")
            assert rc.status_code == 201, rc.text
            assert (await c.post(f"/api/v1/consumer-complaints/{cc.json()['id']}/initiate-recall")).status_code == 409
            recall_id = uuid.UUID(rc.json()["recall_id"])
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    async with AsyncSessionLocal() as db:
        recall = await db.get(RecallHeader, recall_id)
        assert recall.source_lot_id == fg_lot_id
        scope_rows = await recall_service.calculate_scope(db, recall_id)
        await db.commit()
        assert fg_lot_id in {ln.affected_lot_id for ln in scope_rows}
        await recall_service.contain_recall(db, recall_id)
        await db.commit()
        assert cust_id in {i.customer_id for i in await recall_service.build_customer_impact(db, recall_id)}
        await db.commit()
        assert str(cust_id) in repr(await traceability_service.forward_trace(db, fg_lot_id))
        assert str(cust_id) in repr(await traceability_service.forward_trace(db, raw_lot_id))
        # recall does not move money or stock by itself: ledger totals unchanged
        assert await _balance(db, ids.ar) == ZERO and await _balance(db, ids.wip) == ZERO


@DB
@pytest.mark.asyncio
async def test_supplier_invoice_ap_payment_and_control_accounts():
    """PO/GRN (GRNI) → three-way-matched supplier invoice (GRNI + VAT → AP) → supplier payment (AP → bank), once each."""
    from app.api.v1.endpoints.finance import create_purchase_payment
    from app.db.session import AsyncSessionLocal
    from app.models.finance import (AccountingPostingRule, AccountType, ChartOfAccount, InventoryAccountMapping,
                                    PurchaseInvoiceStatus, PurchasePayment)
    from app.schemas.finance import PurchasePaymentCreate
    from app.services import finance_service, invoice_match_service, procurement_service

    _guard_db()
    spec = importlib.util.spec_from_file_location("m06_t001_seed", Path(__file__).with_name("test_m06_s03_t001_three_way_match_db.py"))
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    s = uuid.uuid4().hex[:16]
    async with AsyncSessionLocal() as db:
        user, _, _, material, _, po, _, grn, _, invoice, _ = await seed._seed_chain(db, s)
        user.is_superuser = True
        sfx = s[:8].upper()
        ap, tax, var, bank = (ChartOfAccount(code=f"M52AP{sfx}", name="POVU payables", account_type=AccountType.LIABILITY),
                              ChartOfAccount(code=f"M52IT{sfx}", name="POVU input VAT", account_type=AccountType.ASSET),
                              ChartOfAccount(code=f"M52VR{sfx}", name="POVU purchase variance", account_type=AccountType.EXPENSE),
                              ChartOfAccount(code=f"M52BK{sfx}", name="POVU bank", account_type=AccountType.ASSET))
        db.add_all([ap, tax, var, bank])
        await db.flush()
        ap_id, tax_id, bank_id = ap.id, tax.id, bank.id
        prio = -int(time.time())
        db.add_all([AccountingPostingRule(source_module="procurement", source_event="PURCHASE_INVOICE_POSTED",
                                          rule_name=f"POVU supplier invoice {s}", credit_account_id=ap.id, tax_account_id=tax.id,
                                          priority=prio, is_active=True),
                    AccountingPostingRule(source_module="procurement", source_event="SUPPLIER_PAYMENT_MADE",
                                          rule_name=f"POVU supplier payment {s}", debit_account_id=ap.id, credit_account_id=bank.id,
                                          priority=prio, is_active=True)])
        mapping = await db.scalar(select(InventoryAccountMapping).where(InventoryAccountMapping.material_id == material.id))
        mapping.variance_account_id = var.id
        await db.commit()   # M52.S01.T017: the fixture's company exists for every session before the receipt is posted
        await procurement_service.post_grn(db, grn, user.id)
        match = await invoice_match_service.run_match(db, invoice.id)
        assert match.is_payable is True and match.duplicate_flag is False
        invoice_id = invoice.id
        grni_id, inv_acct_id = mapping.grni_account_id, mapping.inventory_account_id
        assert await _balance(db, inv_acct_id) == Decimal("250") and await _balance(db, grni_id) == Decimal("-250")

        event = await finance_service.post_purchase_invoice(db, invoice_id, user.id)
        assert event.status.value == "POSTED" and event.amount == Decimal("290.0000")
        await _assert_balanced(db, event.journal_entry_id)
        assert (await finance_service.post_purchase_invoice(db, invoice_id, user.id)).id == event.id      # replay
        assert len(await _journals(db, "PURCHASE_INVOICE_POSTED", invoice_id)) == 1
        # GRNI cleared, AP carries invoice total (net 250 + VAT 40)
        assert await _balance(db, grni_id) == ZERO and await _balance(db, tax_id) == Decimal("40")
        assert await _balance(db, ap_id) == Decimal("-290")
        await db.commit()
        pay_date, total = invoice.invoice_date, invoice.total_amount
        assert total == Decimal("290")

        body = PurchasePaymentCreate(invoice_id=invoice_id, payment_date=pay_date, amount=Decimal("100"), method="bank")
        pay1 = await create_purchase_payment(invoice_id, body, db, user, idempotency_key=f"m52-{s}-1")
        again = await create_purchase_payment(invoice_id, body, db, user, idempotency_key=f"m52-{s}-1")     # same key: replay
        assert again.id == pay1.id
        pay2 = await create_purchase_payment(invoice_id, PurchasePaymentCreate(
            invoice_id=invoice_id, payment_date=pay_date, amount=Decimal("190"), method="bank"), db, user,
            idempotency_key=f"m52-{s}-2")
        with pytest.raises(HTTPException) as e:                        # fully paid: a third payment is refused, nothing booked
            await create_purchase_payment(invoice_id, body, db, user, idempotency_key=f"m52-{s}-3")
        assert e.value.status_code == 422
        await db.rollback()
        inv = await db.get(type(invoice), invoice_id)
        await db.refresh(inv)
        assert inv.status == PurchaseInvoiceStatus.PAID and inv.paid_amount == total
        assert (await db.execute(select(func.count()).select_from(PurchasePayment).where(
            PurchasePayment.invoice_id == invoice_id))).scalar_one() == 2
        # AP control account reconciles with the invoice sub-ledger (outstanding 0) and the bank shows the money out
        for p in (pay1, pay2):
            js = await _journals(db, "SUPPLIER_PAYMENT_MADE", p.id)
            assert len(js) == 1, "supplier-invoice payment must be booked exactly once in the ledger"
            await _assert_balanced(db, js[0].id)
        assert await _balance(db, ap_id) == ZERO == (-(total - inv.paid_amount))
        assert await _balance(db, bank_id) == -total


@DB
@pytest.mark.asyncio
async def test_payroll_employee_and_employer_rules_post_balanced_once():
    from app.db.session import AsyncSessionLocal
    from app.models.company import Branch, Company
    from app.models.finance import AccountingPostingRule, AccountType, ChartOfAccount
    from app.models.hr import Employee
    from app.models.payroll_ke import KePayrollLine, PayrollRun, PayrollRunStatus
    from app.services.payroll_ke_service import approve_payroll_run, employer_contributions, post_payroll_to_gl
    from app.models.user import User

    _guard_db()
    s = uuid.uuid4().hex[:8]
    year = 2200 + int(s[:2], 16) % 90                                   # a month no other synthetic run uses
    async with AsyncSessionLocal() as db:
        hr = User(email=f"hr-{s}@example.com", username=f"hr{s}", full_name="POVU HR", hashed_password="x")
        company = Company(name=f"POVU Payroll Co {s}", short_code=f"PY{s[:6].upper()}", country="Kenya", base_currency="KES")
        db.add_all([hr, company])
        await db.flush()
        branch = Branch(company_id=company.id, name=f"POVU HQ {s}", branch_code=f"H{s[:6]}")
        db.add(branch)
        accts = {k: ChartOfAccount(code=f"M52P{k}{s}", name=f"POVU {k}", account_type=t, currency="KES") for k, t in
                 (("SAL", AccountType.EXPENSE), ("NET", AccountType.LIABILITY), ("DED", AccountType.LIABILITY),
                  ("ERX", AccountType.EXPENSE), ("ERP", AccountType.LIABILITY))}
        db.add_all(accts.values())
        await db.flush()
        prio = -int(time.time())
        db.add_all([
            AccountingPostingRule(source_module="payroll", source_event="PAYROLL_APPROVED", rule_name=f"POVU payroll {s}",
                                  debit_account_id=accts["SAL"].id, credit_account_id=accts["NET"].id, tax_account_id=accts["DED"].id,
                                  priority=prio, is_active=True),
            AccountingPostingRule(source_module="payroll", source_event="EMPLOYER_CONTRIBUTIONS", rule_name=f"POVU employer {s}",
                                  debit_account_id=accts["ERX"].id, credit_account_id=accts["ERP"].id, priority=prio, is_active=True)])
        emp = Employee(employee_code=f"M52-E-{s}", full_name="Synthetic Packer", department="Production", role="Packer",
                       hire_date=date(2024, 1, 1), company_id=company.id, branch_id=branch.id)
        db.add(emp)
        await db.flush()
        run = PayrollRun(run_no=f"PR-M52-{s}", period_month=1, period_year=year, period_start=date(year, 1, 1),
                         period_end=date(year, 1, 31), status=PayrollRunStatus.CALCULATED, total_gross=Decimal("100000"),
                         total_paye=Decimal("20000"), total_nhif=Decimal("2750"), total_nssf=Decimal("2160"),
                         total_housing_levy=Decimal("1500"), total_net=Decimal("73590"), employee_count=1)
        db.add(run)
        await db.flush()
        er = employer_contributions(Decimal("2160"), Decimal("1500"))     # NSSF 2160 + housing levy 1500 + NITA 50
        assert er["total"] == 3710.0
        db.add(KePayrollLine(run_id=run.id, employee_id=emp.id, company_id=company.id, branch_id=branch.id,
                             basic_salary=Decimal("100000"), gross_salary=Decimal("100000"), taxable_income=Decimal("95000"),
                             total_deductions=Decimal("26410"), net_salary=Decimal("73590"), components_json={"employer": er}))
        await db.flush()
        await approve_payroll_run(db, run, hr.id)
        await db.commit()
        run_id, company_id, branch_id = run.id, company.id, branch.id

        emp_j, er_j = await _journals(db, "PAYROLL_APPROVED", run_id), await _journals(db, "EMPLOYER_CONTRIBUTIONS", run_id)
        assert len(emp_j) == 1 and len(er_j) == 1
        for j in (emp_j[0], er_j[0]):
            assert j.is_posted
            await _assert_balanced(db, j.id)
        assert await _balance(db, accts["SAL"].id) == Decimal("100000")
        assert await _balance(db, accts["NET"].id) + await _balance(db, accts["DED"].id) == Decimal("-100000")
        assert await _balance(db, accts["NET"].id) == Decimal("-73590") and await _balance(db, accts["DED"].id) == Decimal("-26410")
        assert await _balance(db, accts["ERX"].id) == Decimal("3710") == -await _balance(db, accts["ERP"].id)
        # replay: booked once, never twice
        again = await post_payroll_to_gl(db, run, hr.id)
        assert again.id == emp_j[0].id
        assert len(await _journals(db, "PAYROLL_APPROVED", run_id)) == 1 and len(await _journals(db, "EMPLOYER_CONTRIBUTIONS", run_id)) == 1
        assert await _balance(db, accts["SAL"].id) == Decimal("100000") and await _balance(db, accts["ERX"].id) == Decimal("3710")
        with pytest.raises(HTTPException) as e:                        # an approved run cannot be approved again
            await approve_payroll_run(db, run, hr.id)
        assert e.value.status_code == 422
        await db.rollback()
        line = (await db.execute(select(KePayrollLine).where(KePayrollLine.run_id == run_id))).scalar_one()
        assert (line.company_id, line.branch_id) == (company_id, branch_id)


@DB
@pytest.mark.asyncio
async def test_every_journal_balances_and_no_source_is_booked_twice():
    """Whole-database ledger invariants after the chain tests ran (the DB is disposable and task-owned)."""
    from app.db.session import AsyncSessionLocal
    from app.models.finance import JournalEntry, JournalLine, JournalStatus
    from app.services.finance_service import trial_balance

    _guard_db()
    async with AsyncSessionLocal() as db:
        total = (await db.execute(select(func.count()).select_from(JournalEntry))).scalar_one()
        unbalanced = (await db.execute(
            select(JournalEntry.id, func.sum(JournalLine.debit), func.sum(JournalLine.credit))
            .join(JournalLine, JournalLine.entry_id == JournalEntry.id).group_by(JournalEntry.id)
            .having(func.sum(JournalLine.debit) != func.sum(JournalLine.credit)))).all()
        assert unbalanced == [], f"unbalanced journals: {unbalanced}"
        empty = (await db.execute(select(func.count()).select_from(JournalEntry).where(
            ~select(JournalLine.id).where(JournalLine.entry_id == JournalEntry.id).exists()))).scalar_one()
        assert empty == 0
        dup = (await db.execute(
            select(JournalEntry.source_module, JournalEntry.source_event, JournalEntry.source_id, func.count())
            .where(JournalEntry.source_id.is_not(None), JournalEntry.status == JournalStatus.POSTED)
            .group_by(JournalEntry.source_module, JournalEntry.source_event, JournalEntry.source_id)
            .having(func.count() > 1))).all()
        assert dup == [], f"sources booked twice: {dup}"
        tb = await trial_balance(db)
        assert sum((r.total_debit for r in tb), ZERO) == sum((r.total_credit for r in tb), ZERO)
        if total == 0:
            pytest.skip("no journals in this database (run the chain tests in the same file run)")
