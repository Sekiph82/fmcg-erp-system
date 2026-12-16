"""M56.S01.T001: ERP records -> pdfme inputs -> PDF from the internal pdf-render sidecar (services/pdf-render).

Templates are pdfme JSON only (no SQL, no code, no remote images). The template used is the company's newest APPROVED one for
the doc type and locale (then English), else the built-in one in app/document_templates/. A DRAFT is never used for a record;
approval needs a second person. The eTIMS QR content comes from the invoice's eTIMS submission (etims_connector), never invented:
without it the QR field is left out.
"""
from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import provider_http
from app.core.config import settings
from app.models.document_template import DocumentTemplate

BUILTIN_DIR = Path(__file__).resolve().parent.parent / "document_templates"
RENDERABLE = {"SALES_INVOICE": "sales_invoice", "DELIVERY_NOTE": "delivery_note", "POS_RECEIPT": "pos_receipt", "QUOTE": "quote",
              "PO": "purchase_order", "GRN": "goods_receipt", "PAYSLIP": "payslip", "LOT_LABEL": "lot_label",
              "CRATE_LABEL": "crate_label"}
HEADS = {"SALES_INVOICE": "head_invoice", "DELIVERY_NOTE": "head_delivery", "POS_RECEIPT": "head_receipt", "QUOTE": "head_quote",
         "PO": "head_po", "GRN": "head_grn", "PAYSLIP": "head_payslip"}
LOCALES = ("en", "sw", "tr")

LABELS = {
    "en": {"SALES_INVOICE": "Tax invoice", "DELIVERY_NOTE": "Delivery note", "POS_RECEIPT": "Receipt", "bill_to": "Bill to",
           "deliver_to": "Deliver to", "due": "Due", "subtotal": "Subtotal", "vat": "VAT", "total": "Total", "paid": "Paid",
           "change": "Change", "thanks": "Thank you for your business.", "received_by": "Received by (name, signature, date)",
           "head_invoice": ["#", "Item", "Qty", "Unit price", "Amount"], "head_delivery": ["#", "Item", "Qty", "Unit", "Lot"],
           "head_receipt": ["Item", "Qty", "Amount"], "kra_pin": "KRA PIN", "order": "Order", "discount": "Discount", "on": "on"},
    "sw": {"SALES_INVOICE": "Ankara ya kodi", "DELIVERY_NOTE": "Hati ya kupokea mzigo", "POS_RECEIPT": "Risiti", "bill_to": "Mnunuzi",
           "deliver_to": "Peleka kwa", "due": "Tarehe ya kulipa", "subtotal": "Jumla ndogo", "vat": "VAT", "total": "Jumla",
           "paid": "Imelipwa", "change": "Chenji", "thanks": "Asante kwa biashara yako.",
           "received_by": "Imepokelewa na (jina, sahihi, tarehe)",
           "head_invoice": ["#", "Bidhaa", "Idadi", "Bei ya kipimo", "Kiasi"], "head_delivery": ["#", "Bidhaa", "Idadi", "Kipimo", "Kundi"],
           "head_receipt": ["Bidhaa", "Idadi", "Kiasi"], "kra_pin": "PIN ya KRA", "order": "Oda", "discount": "Punguzo", "on": "juu ya"},
    "tr": {"SALES_INVOICE": "Vergi faturası", "DELIVERY_NOTE": "İrsaliye", "POS_RECEIPT": "Fiş", "bill_to": "Fatura adresi",
           "deliver_to": "Teslim adresi", "due": "Vade", "subtotal": "Ara toplam", "vat": "KDV", "total": "Toplam", "paid": "Ödenen",
           "change": "Para üstü", "thanks": "Teşekkür ederiz.", "received_by": "Teslim alan (ad, imza, tarih)",
           "head_invoice": ["#", "Ürün", "Miktar", "Birim fiyat", "Tutar"], "head_delivery": ["#", "Ürün", "Miktar", "Birim", "Parti"],
           "head_receipt": ["Ürün", "Miktar", "Tutar"], "kra_pin": "KRA PIN", "order": "Sipariş", "discount": "İndirim", "on": "matrah"},
}

EXTRA_LABELS = {'en': {'QUOTE': 'Quotation', 'PO': 'Purchase order', 'GRN': 'Goods received note', 'PAYSLIP': 'Payslip', 'LOT_LABEL': 'Lot label', 'valid_until': 'Valid until', 'supplier': 'Supplier', 'expected': 'Expected', 'warehouse': 'Warehouse', 'employee': 'Employee', 'net': 'Net pay', 'lot': 'Lot', 'expiry': 'Expiry', 'made': 'Made', 'period': 'Period', 'head_quote': ['#', 'Item', 'Qty', 'Unit price', 'Disc %', 'Amount'], 'head_po': ['#', 'Item', 'Qty', 'Unit', 'Unit price', 'Amount'], 'head_grn': ['#', 'Item', 'Received', 'Accepted', 'Rejected', 'Unit', 'Lot', 'Expiry'], 'head_payslip': ['Item', 'Amount (KES)'], 'pay_rows': ['Basic salary', 'Housing allowance', 'Transport allowance', 'Other allowances', 'Overtime', 'Gross pay', 'PAYE', 'SHIF', 'NSSF', 'Housing levy', 'Other deductions', 'Total deductions']}, 'sw': {'QUOTE': 'Nukuu ya bei', 'PO': 'Agizo la ununuzi', 'GRN': 'Hati ya kupokea bidhaa', 'PAYSLIP': 'Hati ya mshahara', 'LOT_LABEL': 'Lebo ya kundi', 'valid_until': 'Halali hadi', 'supplier': 'Msambazaji', 'expected': 'Inatarajiwa', 'warehouse': 'Ghala', 'employee': 'Mfanyakazi', 'net': 'Mshahara halisi', 'lot': 'Kundi', 'expiry': 'Mwisho wa matumizi', 'made': 'Imetengenezwa', 'period': 'Kipindi', 'head_quote': ['#', 'Bidhaa', 'Idadi', 'Bei ya kipimo', 'Punguzo %', 'Kiasi'], 'head_po': ['#', 'Bidhaa', 'Idadi', 'Kipimo', 'Bei ya kipimo', 'Kiasi'], 'head_grn': ['#', 'Bidhaa', 'Imepokelewa', 'Imekubaliwa', 'Imekataliwa', 'Kipimo', 'Kundi', 'Mwisho'], 'head_payslip': ['Kipengele', 'Kiasi (KES)'], 'pay_rows': ['Mshahara wa msingi', 'Posho ya nyumba', 'Posho ya usafiri', 'Posho nyingine', 'Saa za ziada', 'Mshahara jumla', 'PAYE', 'SHIF', 'NSSF', 'Ushuru wa nyumba', 'Makato mengine', 'Jumla ya makato']}, 'tr': {'QUOTE': 'Teklif', 'PO': 'Satın alma siparişi', 'GRN': 'Mal kabul fişi', 'PAYSLIP': 'Maaş bordrosu', 'LOT_LABEL': 'Parti etiketi', 'valid_until': 'Geçerlilik', 'supplier': 'Tedarikçi', 'expected': 'Beklenen', 'warehouse': 'Depo', 'employee': 'Çalışan', 'net': 'Net ödeme', 'lot': 'Parti', 'expiry': 'Son kullanma', 'made': 'Üretim', 'period': 'Dönem', 'head_quote': ['#', 'Ürün', 'Miktar', 'Birim fiyat', 'İnd. %', 'Tutar'], 'head_po': ['#', 'Ürün', 'Miktar', 'Birim', 'Birim fiyat', 'Tutar'], 'head_grn': ['#', 'Ürün', 'Gelen', 'Kabul', 'Red', 'Birim', 'Parti', 'SKT'], 'head_payslip': ['Kalem', 'Tutar (KES)'], 'pay_rows': ['Temel maaş', 'Konut yardımı', 'Ulaşım yardımı', 'Diğer yardımlar', 'Fazla mesai', 'Brüt maaş', 'PAYE', 'SHIF', 'NSSF', 'Konut vergisi', 'Diğer kesintiler', 'Toplam kesinti']}}
for _loc, _extra in EXTRA_LABELS.items():
    LABELS[_loc].update(_extra)


class TemplateError(ValueError):
    """Refused with a message for the user (status in .status)."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def money(v, currency: str = "KES") -> str:
    return f"{currency} {Decimal(v or 0):,.2f}"


def num(v) -> str:
    d = Decimal(v or 0)
    return f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,.3f}".rstrip("0")


def builtin(doc_type: str) -> dict:
    return json.loads((BUILTIN_DIR / f"{RENDERABLE[doc_type]}.json").read_text(encoding="utf-8"))


async def _sds_note(db, shipment_id) -> str:
    """M60 INT-120: dangerous-goods SDS references on the delivery note (empty when none)."""
    from app.services.sds_service import sds_note_for_shipment
    return await sds_note_for_shipment(db, shipment_id)


async def active_template(db: AsyncSession, doc_type: str, locale: str) -> tuple[dict, bool]:
    """(template JSON, is_builtin). RLS keeps this to the active company's own rows."""
    for loc in dict.fromkeys((locale, "en")):
        row = (await db.execute(select(DocumentTemplate).where(
            DocumentTemplate.doc_type == doc_type, DocumentTemplate.locale == loc, DocumentTemplate.status == "APPROVED")
            .order_by(DocumentTemplate.version.desc()).limit(1))).scalar_one_or_none()
        if row is not None:
            return copy.deepcopy(row.template_json), False
    return builtin(doc_type), True


async def create_draft(db: AsyncSession, user, doc_type: str, locale: str, name: str, template_json: dict,
                       sample_inputs: list | None = None) -> DocumentTemplate:
    if doc_type not in RENDERABLE:
        raise TemplateError(f"{doc_type} templates are not available yet", 422)
    if locale not in LOCALES:
        raise TemplateError("locale must be en, sw or tr", 422)
    await validate_remote(template_json)
    version = (await db.execute(select(func.coalesce(func.max(DocumentTemplate.version), 0)).where(
        DocumentTemplate.doc_type == doc_type, DocumentTemplate.locale == locale))).scalar_one() + 1
    row = DocumentTemplate(doc_type=doc_type, locale=locale, version=version, status="DRAFT", name=name[:120],
                           template_json=template_json, sample_inputs=sample_inputs, created_by_id=user.id)
    db.add(row)
    await db.flush()
    return row


async def approve(db: AsyncSession, user, template_id: uuid.UUID) -> DocumentTemplate:
    row = (await db.execute(select(DocumentTemplate).where(DocumentTemplate.id == template_id)
                            .with_for_update())).scalar_one_or_none()
    if row is None:
        raise TemplateError("Template not found", 404)
    if row.status != "DRAFT":
        raise TemplateError("Only a draft can be approved")
    if row.created_by_id == user.id:
        raise TemplateError("A template must be approved by someone other than the person who drafted it")
    await validate_remote(row.template_json)
    for old in (await db.execute(select(DocumentTemplate).where(
            DocumentTemplate.doc_type == row.doc_type, DocumentTemplate.locale == row.locale,
            DocumentTemplate.status == "APPROVED"))).scalars():
        old.status = "RETIRED"
    row.status, row.approved_by_id, row.approved_at = "APPROVED", user.id, datetime.now(timezone.utc)
    await db.flush()
    return row


async def _call(path: str, body: dict) -> bytes:
    async with provider_http.internal_client(settings.PDF_RENDER_URL, timeout=60.0) as c:
        r = await c.post(path, json=body)
    if r.status_code == 422:
        raise TemplateError(f"Template refused by the renderer: {r.json().get('detail', '')}"[:300], 422)
    if r.status_code != 200:
        raise TemplateError(f"PDF renderer answered {r.status_code}", 502)
    return r.content


async def validate_remote(template_json: dict) -> None:
    if not isinstance(template_json, dict) or not isinstance(template_json.get("schemas"), list):
        raise TemplateError("template_json must be a pdfme template", 422)
    await _call("/validate", {"template": template_json})


async def _company(db: AsyncSession):
    from app.models.company import Company
    cid = (await db.execute(text("SELECT nullif(current_setting('app.company_id', true), '')::uuid"))).scalar()
    q = select(Company).where(Company.id == cid) if cid else select(Company).order_by(Company.is_default.desc()).limit(1)
    return (await db.execute(q)).scalar_one_or_none()


def _localize_builtin(tpl: dict, doc_type: str, L: dict) -> None:
    key = HEADS.get(doc_type)
    for s in tpl["schemas"][0]:
        if key and s.get("type") == "table":
            s["head"] = L[key]


def _drop_empty_qr(tpl: dict, inputs: dict) -> None:
    for page in tpl["schemas"]:
        page[:] = [s for s in page if not (s.get("type") in ("qrcode", "gs1datamatrix") and not inputs.get(s["name"]))]


async def build_inputs(db: AsyncSession, doc_type: str, record_id: uuid.UUID, L: dict) -> dict:
    co = await _company(db)
    head = {"company_name": co.name if co else "", "company_address": "\n".join(x for x in (
        co.address if co else "", f"{L['kra_pin']} {co.tax_pin}" if co and co.tax_pin else "") if x), "title": L[doc_type]}
    if doc_type == "SALES_INVOICE":
        from app.models.sales import Invoice, InvoiceLine
        from app.models.tax_regulatory import ETimsSubmission
        inv = (await db.execute(select(Invoice).where(Invoice.id == record_id).options(
            selectinload(Invoice.customer), selectinload(Invoice.lines).selectinload(InvoiceLine.product)))).scalar_one_or_none()
        if inv is None:
            raise TemplateError("Invoice not found", 404)
        cur = inv.currency or "KES"
        rows = [[str(i), (ln.description or (ln.product.name if ln.product else "")), num(ln.quantity), f"{Decimal(ln.unit_price or 0):,.2f}",
                 f"{Decimal(ln.line_total or 0):,.2f}"] for i, ln in enumerate(inv.lines, 1)]
        sub = (await db.execute(select(ETimsSubmission.invoice_qr_data).where(ETimsSubmission.invoice_id == inv.id))).scalar_one_or_none()
        c = inv.customer
        return {**head, "invoice_number": inv.invoice_no, "invoice_date": inv.invoice_date.isoformat(), "customer_label": L["bill_to"],
                "customer": "\n".join(x for x in (c.name, c.address or "", f"{L['kra_pin']} {c.tax_id}" if c.tax_id else "") if x),
                "due_label": L["due"], "due_date": inv.due_date.isoformat(), "kra_pin": "",
                "lines": json.dumps(rows, ensure_ascii=False),
                "totals": f"{L['subtotal']} {money(inv.subtotal, cur)}\n{L['vat']} {money(inv.tax_amount, cur)}\n{L['total']} {money(inv.total_amount, cur)}",
                "etims_qr": sub or "", "footer": L["thanks"]}
    if doc_type == "DELIVERY_NOTE":
        from app.models.sales import SalesOrder, Shipment, ShipmentLine
        sh = (await db.execute(select(Shipment).where(Shipment.id == record_id).options(
            selectinload(Shipment.so).selectinload(SalesOrder.customer),
            selectinload(Shipment.lines).selectinload(ShipmentLine.product),
            selectinload(Shipment.lines).selectinload(ShipmentLine.lot)))).scalar_one_or_none()
        if sh is None:
            raise TemplateError("Shipment not found", 404)
        c = sh.so.customer
        rows = [[str(i), ln.product.name if ln.product else "", num(ln.quantity), ln.unit or "",
                 (ln.lot.lot_number if ln.lot else "")] for i, ln in enumerate(sh.lines, 1)]
        return {**head, "note_number": sh.shipment_no, "note_date": (sh.dispatched_date or sh.scheduled_date).isoformat(),
                "order_ref": f"{L['order']} {sh.so.order_no}", "customer_label": L["deliver_to"],
                "customer": "\n".join(x for x in (c.name, c.delivery_address or c.address or "", c.phone or "") if x),
                "lines": json.dumps(rows, ensure_ascii=False), "received_by": L["received_by"],
                "sds_note": await _sds_note(db, sh.id)}
    if doc_type == "POS_RECEIPT":
        from app.models.pos import POSSale, POSSaleLine
        s = (await db.execute(select(POSSale).where(POSSale.id == record_id).options(
            selectinload(POSSale.lines).selectinload(POSSaleLine.product), selectinload(POSSale.payments)))).scalar_one_or_none()
        if s is None:
            raise TemplateError("Sale not found", 404)
        # M56.S02.T002: line discounts, VAT per rate, every tender, eTIMS receipt number + QR, receipt barcode
        rows, vat = [], {}
        for ln in s.lines:
            gross = Decimal(ln.unit_price) * Decimal(ln.qty)
            disc = gross * Decimal(ln.discount_pct or 0) / 100 + Decimal(ln.discount_amount or 0)
            rows.append([ln.product.name if ln.product else "", num(ln.qty), f"{gross:,.2f}"])
            if disc > 0:
                rows.append([f"  {L['discount']} {num(ln.discount_pct)}%" if ln.discount_pct else f"  {L['discount']}", "", f"-{disc:,.2f}"])
            base, b0 = gross - disc, vat.get(num(ln.tax_rate), (Decimal(0), Decimal(0)))
            vat[num(ln.tax_rate)] = (b0[0] + base, b0[1] + base * Decimal(ln.tax_rate) / 100)
        vat_rows = "\n".join(f"{L['vat']} {r}% {L['on']} {money(b)}: {money(t)}" for r, (b, t) in sorted(vat.items()))
        tenders = "\n".join(f"{p.method} {money(p.amount)}" + (f" ({p.reference})" if p.reference else "") for p in s.payments) \
            or f"{L['paid']} {money(s.amount_paid)}"
        return {**head, "receipt_number": s.sale_no, "receipt_date": (s.created_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M"),
                "lines": json.dumps(rows, ensure_ascii=False),
                "totals": f"{L['subtotal']} {money(s.subtotal)}\n{L['discount']} -{money(s.discount_total)}\n{vat_rows}\n"
                          f"{L['total']} {money(s.sale_total)}",
                "payment": tenders + (f"\n{L['change']} {money(s.change_given)}" if s.change_given else ""),
                "etims_qr": s.etims_qr or "", "etims_no": f"eTIMS {s.etims_receipt_no}" if s.etims_receipt_no else "",
                "receipt_barcode": s.sale_no, "footer": L["thanks"]}
    if doc_type == "QUOTE":
        from app.models.quotation import Quotation, QuotationLine
        q = (await db.execute(select(Quotation).where(Quotation.id == record_id).options(
            selectinload(Quotation.customer), selectinload(Quotation.lines).selectinload(QuotationLine.product)))).scalar_one_or_none()
        if q is None:
            raise TemplateError("Quotation not found", 404)
        cur = q.currency or "KES"
        rows = [[str(i), ln.description or (ln.product.name if ln.product else ""), num(ln.qty), f"{Decimal(ln.unit_price or 0):,.2f}",
                 num(ln.discount_pct), f"{Decimal(ln.line_total or 0):,.2f}"] for i, ln in enumerate(sorted(q.lines, key=lambda x: x.line_no or 0), 1)]
        c = q.customer
        return {**head, "quote_number": f"{q.quote_no} v{q.version}", "quote_date": q.quote_date.isoformat(),
                "valid_until": f"{L['valid_until']} {q.valid_until.isoformat()}" if q.valid_until else "", "customer_label": L["bill_to"],
                "customer": "\n".join(x for x in (c.name, c.address or "") if x) if c else "", "lines": json.dumps(rows, ensure_ascii=False),
                "totals": f"{L['subtotal']} {money(q.total_amount, cur)}\n{L['vat']} {money(q.tax_amount, cur)}\n{L['total']} {money(q.grand_total, cur)}",
                "footer": L["thanks"]}
    if doc_type in ("PO", "GRN"):
        from app.models.procurement import GoodsReceipt, GRNLine, POLine, PurchaseOrder
        if doc_type == "PO":
            po = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == record_id).options(
                selectinload(PurchaseOrder.supplier), selectinload(PurchaseOrder.lines).selectinload(POLine.product),
                selectinload(PurchaseOrder.lines).selectinload(POLine.material)))).scalar_one_or_none()
            if po is None:
                raise TemplateError("Purchase order not found", 404)
            cur, sub, vat, rows = po.currency or "KES", Decimal(0), Decimal(0), []
            for i, ln in enumerate(sorted(po.lines, key=lambda x: x.line_no or 0), 1):
                amt = Decimal(ln.ordered_quantity or 0) * Decimal(ln.unit_price or 0)
                sub += amt
                vat += amt * Decimal(ln.tax_rate or 0) / 100
                item = ln.description or (ln.product.name if ln.product else ln.material.name if ln.material else "")
                rows.append([str(i), item, num(ln.ordered_quantity), ln.unit or "", f"{Decimal(ln.unit_price or 0):,.2f}", f"{amt:,.2f}"])
            return {**head, "po_number": po.po_no, "po_date": po.order_date.isoformat(),
                    "expected_date": f"{L['expected']} {po.expected_delivery_date.isoformat()}" if po.expected_delivery_date else "",
                    "supplier_label": L["supplier"], "supplier": po.supplier.name if po.supplier else "",
                    "lines": json.dumps(rows, ensure_ascii=False),
                    "totals": f"{L['subtotal']} {money(sub, cur)}\n{L['vat']} {money(vat, cur)}\n{L['total']} {money(sub + vat, cur)}",
                    "footer": ""}
        g = (await db.execute(select(GoodsReceipt).where(GoodsReceipt.id == record_id).options(
            selectinload(GoodsReceipt.po).selectinload(PurchaseOrder.supplier), selectinload(GoodsReceipt.warehouse),
            selectinload(GoodsReceipt.received_by), selectinload(GoodsReceipt.lines).selectinload(GRNLine.product),
            selectinload(GoodsReceipt.lines).selectinload(GRNLine.material)))).scalar_one_or_none()
        if g is None:
            raise TemplateError("Goods receipt not found", 404)
        rows = [[str(i), ln.product.name if ln.product else ln.material.name if ln.material else "", num(ln.received_quantity),
                 num(ln.accepted_quantity), num(ln.rejected_quantity), ln.unit or "", ln.lot_number or "",
                 ln.expiry_date.isoformat() if ln.expiry_date else ""] for i, ln in enumerate(g.lines, 1)]
        return {**head, "grn_number": g.grn_no, "grn_date": g.received_date.isoformat(), "po_ref": g.po.po_no if g.po else "",
                "supplier_label": L["supplier"], "supplier": g.po.supplier.name if g.po and g.po.supplier else "",
                "warehouse": f"{L['warehouse']}: {g.warehouse.name}" if g.warehouse else "", "lines": json.dumps(rows, ensure_ascii=False),
                "received_by": f"{L['received_by']}: {g.received_by.full_name}" if g.received_by else L["received_by"]}
    if doc_type == "PAYSLIP":
        from app.models.payroll_ke import Payslip
        ps = (await db.execute(select(Payslip).where(Payslip.id == record_id).options(
            selectinload(Payslip.payroll_line), selectinload(Payslip.employee), selectinload(Payslip.run)))).scalar_one_or_none()
        if ps is None or ps.payroll_line is None:
            raise TemplateError("Payslip not found", 404)
        ln, e, r = ps.payroll_line, ps.employee, ps.run
        vals = [ln.basic_salary, ln.housing_allowance, ln.transport_allowance, ln.other_allowances, ln.overtime_pay, ln.gross_salary,
                ln.paye_amount, ln.nhif_amount, ln.nssf_employee, ln.housing_levy, ln.other_deductions, ln.total_deductions]
        rows = [[name, f"{Decimal(v or 0):,.2f}"] for name, v in zip(L["pay_rows"], vals)]
        return {**head, "payslip_number": r.run_no if r else "", "period": f"{L['period']} {r.period_year}-{r.period_month:02d}" if r else "",
                "employee_label": L["employee"], "employee": f"{e.full_name}\n{e.employee_code} · {e.department}" if e else "",
                "lines": json.dumps(rows, ensure_ascii=False), "net": f"{L['net']} {money(ln.net_salary)}", "footer": ""}
    if doc_type == "LOT_LABEL":
        from app.models.gs1 import ProductGS1Config
        from app.models.inventory import Lot
        from app.models.master import Material, Product
        lot = (await db.execute(select(Lot).where(Lot.id == record_id))).scalar_one_or_none()
        if lot is None:
            raise TemplateError("Lot not found", 404)
        prod = await db.get(Product, lot.product_id) if lot.product_id else None
        mat = await db.get(Material, lot.material_id) if getattr(lot, "material_id", None) else None
        gtin = (await db.execute(select(ProductGS1Config.gtin).where(ProductGS1Config.product_id == lot.product_id))).scalar_one_or_none() \
            if lot.product_id else None
        gs1 = f"(01){gtin.zfill(14)}(10){lot.lot_number}" + (f"(17){lot.expiry_date:%y%m%d}" if lot.expiry_date else "") if gtin else ""
        lines = [f"{L['lot']}: {lot.lot_number}"]
        if lot.manufacture_date:
            lines.append(f"{L['made']}: {lot.manufacture_date.isoformat()}")
        if lot.expiry_date:
            lines.append(f"{L['expiry']}: {lot.expiry_date.isoformat()}")
        return {"company_name": head["company_name"], "product": prod.name if prod else mat.name if mat else "",
                "lot_text": "\n".join(lines), "gs1": gs1}
    raise TemplateError(f"{doc_type} cannot be rendered yet", 422)


CRATE_LABELS = {"en": {"CRATE_LABEL": "Crate label", "stop": "Stop", "crate": "Crate", "no_trip": "No trip yet"},
                "sw": {"CRATE_LABEL": "Lebo ya kreti", "stop": "Kituo", "crate": "Kreti", "no_trip": "Bado haina safari"},
                "tr": {"CRATE_LABEL": "Kasa etiketi", "stop": "Durak", "crate": "Kasa", "no_trip": "Henüz sefer yok"}}
for _loc, _extra in CRATE_LABELS.items():
    LABELS[_loc].update(_extra)


async def crate_label_inputs(db: AsyncSession, shipment_id: uuid.UUID, L: dict) -> list[dict]:
    """M56.S02.T003 one label page per crate of the shipment: route (trip) + stop, k/n, customer and address, order, Code 128."""
    from app.models.delivery import DeliveryTrip, ShipmentCrate, TripOrder
    from app.models.sales import SalesOrder, Shipment
    sh = (await db.execute(select(Shipment).where(Shipment.id == shipment_id).options(
        selectinload(Shipment.so).selectinload(SalesOrder.customer)))).scalar_one_or_none()
    if sh is None:
        raise TemplateError("Shipment not found", 404)
    crates = (await db.execute(select(ShipmentCrate).where(ShipmentCrate.shipment_id == shipment_id)
                               .order_by(ShipmentCrate.seq))).scalars().all()
    if not crates:
        raise TemplateError("Pack the shipment into crates first", 409)
    stop = (await db.execute(select(DeliveryTrip.trip_no, TripOrder.delivery_sequence).join(TripOrder, TripOrder.trip_id == DeliveryTrip.id)
                             .where(TripOrder.shipment_id == shipment_id).order_by(DeliveryTrip.trip_date.desc()).limit(1))).first()
    route = f"{stop[0]} · {L['stop']} {stop[1]}" if stop else L["no_trip"]
    co = await _company(db)
    c = sh.so.customer
    cust = "\n".join(x for x in (c.name, c.delivery_address or c.address or "", c.phone or "") if x)
    n = len(crates)
    return [{"route_code": route, "crate_of": f"{k.seq}/{n}", "customer": cust,
             "order_ref": f"{L['order']} {sh.so.order_no} · {sh.shipment_no}", "crate_code": k.code,
             "crate_text": f"{L['crate']} {k.code}", "company_name": co.name if co else ""} for k in crates]


async def render_record(db: AsyncSession, doc_type: str, record_id: uuid.UUID, locale: str = "en") -> bytes:
    if doc_type not in RENDERABLE:
        raise TemplateError(f"{doc_type} cannot be rendered yet", 422)
    locale = locale if locale in LOCALES else "en"
    L = LABELS[locale]
    pages = await crate_label_inputs(db, record_id, L) if doc_type == "CRATE_LABEL" else [await build_inputs(db, doc_type, record_id, L)]
    tpl, is_builtin = await active_template(db, doc_type, locale)
    if is_builtin:
        _localize_builtin(tpl, doc_type, L)
    _drop_empty_qr(tpl, pages[0])
    names = {s["name"] for p in tpl["schemas"] for s in p}
    return await _call("/render", {"template": tpl, "inputs": [{k: v for k, v in i.items() if k in names} for i in pages]})


def sample_inputs(doc_type: str, locale: str = "en") -> dict:
    """Synthetic POVU values for the designer preview (never a real record)."""
    L = LABELS[locale if locale in LOCALES else "en"]
    head = {"company_name": "POVU Demo Ltd", "company_address": f"Industrial Area, Nairobi\n{L['kra_pin']} P000000000X",
            "title": L.get(doc_type, doc_type)}
    rows3 = [["1", "POVU Safi dish soap 500 ml", "12", "120.00", "1,440.00"], ["2", "POVU Usafi floor cleaner 1 l", "6", "280.00", "1,680.00"]]
    samples = {
        "SALES_INVOICE": {"invoice_number": "INV-POVU-0001", "invoice_date": "2026-12-05", "customer_label": L["bill_to"],
                          "customer": "Duka Safi\nKawangware Market", "due_label": L["due"], "due_date": "2027-01-04", "kra_pin": "",
                          "lines": json.dumps(rows3, ensure_ascii=False),
                          "totals": f"{L['subtotal']} KES 3,120.00\n{L['vat']} KES 499.20\n{L['total']} KES 3,619.20",
                          "etims_qr": "https://etims.povu-demo.test/verify?inv=INV-POVU-0001", "footer": L["thanks"]},
        "DELIVERY_NOTE": {"note_number": "SH-POVU-0001", "note_date": "2026-12-05", "order_ref": f"{L['order']} SO-POVU-0001",
                          "customer_label": L["deliver_to"], "customer": "Duka Safi\nKawangware Market",
                          "lines": json.dumps([["1", "POVU Safi dish soap 500 ml", "12", "PCS", "LOT-2612"]], ensure_ascii=False),
                          "received_by": L["received_by"]},
        "POS_RECEIPT": {"receipt_number": "POS-POVU-0001", "receipt_date": "2026-12-05 10:00",
                        "lines": json.dumps([["POVU Usafi floor cleaner 1 l", "2", "500.00"], [f"  {L['discount']} 10%", "", "-50.00"]],
                                            ensure_ascii=False),
                        "totals": f"{L['subtotal']} KES 500.00\n{L['discount']} -KES 50.00\n{L['vat']} 16% {L['on']} KES 450.00: KES 72.00\n"
                                  f"{L['total']} KES 522.00",
                        "payment": f"CASH KES 600.00\n{L['change']} KES 78.00",
                        "etims_qr": "https://etims.povu-demo.test/verify?inv=POS-POVU-0001", "etims_no": "eTIMS KRA-POS-POVU-0001",
                        "receipt_barcode": "POS-POVU-0001", "footer": L["thanks"]},
        "QUOTE": {"quote_number": "QT-POVU-0001 v1", "quote_date": "2026-12-05", "valid_until": f"{L['valid_until']} 2027-01-04",
                  "customer_label": L["bill_to"], "customer": "Duka Safi\nKawangware Market",
                  "lines": json.dumps([["1", "POVU Safi dish soap 500 ml", "12", "120.00", "5", "1,368.00"]], ensure_ascii=False),
                  "totals": f"{L['subtotal']} KES 1,368.00\n{L['vat']} KES 218.88\n{L['total']} KES 1,586.88", "footer": L["thanks"]},
        "PO": {"po_number": "PO-POVU-0001", "po_date": "2026-12-05", "expected_date": f"{L['expected']} 2026-12-12",
               "supplier_label": L["supplier"], "supplier": "POVU Packaging Supplies",
               "lines": json.dumps([["1", "POVU 500 ml bottle", "1000", "PCS", "12.00", "12,000.00"]], ensure_ascii=False),
               "totals": f"{L['subtotal']} KES 12,000.00\n{L['vat']} KES 1,920.00\n{L['total']} KES 13,920.00", "footer": ""},
        "GRN": {"grn_number": "GRN-POVU-0001", "grn_date": "2026-12-12", "po_ref": "PO-POVU-0001", "supplier_label": L["supplier"],
                "supplier": "POVU Packaging Supplies", "warehouse": f"{L['warehouse']}: Nairobi Main",
                "lines": json.dumps([["1", "POVU 500 ml bottle", "1000", "990", "10", "PCS", "LOT-2612", "2028-12-01"]], ensure_ascii=False),
                "received_by": L["received_by"]},
        "PAYSLIP": {"payslip_number": "PR-POVU-2026-11", "period": f"{L['period']} 2026-11", "employee_label": L["employee"],
                    "employee": "Amina Wanjiru\nEMP-POVU-001 · Operations",
                    "lines": json.dumps([[n, "0.00"] for n in L["pay_rows"]], ensure_ascii=False), "net": f"{L['net']} KES 0.00", "footer": ""},
        "CRATE_LABEL": {"route_code": f"TRIP-POVU-0001 · {L['stop']} 3", "crate_of": "1/3", "customer": "Duka Safi\nKawangware Market",
                        "order_ref": f"{L['order']} SO-POVU-0001 · SH-POVU-0001", "crate_code": "SH-POVU-0001-01",
                        "crate_text": f"{L['crate']} SH-POVU-0001-01"},
        "LOT_LABEL": {"product": "POVU Safi dish soap 500 ml", "lot_text": f"{L['lot']}: LOT-2612\n{L['expiry']}: 2028-12-01",
                      "gs1": "(01)06164000000010(10)LOT-2612(17)281201"},
    }
    return {**head, **samples.get(doc_type, {})}


async def preview(doc_type: str, template_json: dict, locale: str = "en", inputs: dict | None = None) -> bytes:
    """Render a (possibly unsaved) template with sample inputs. Fields without a sample keep their own default content."""
    if doc_type not in RENDERABLE:
        raise TemplateError(f"{doc_type} templates are not available yet", 422)
    await validate_remote(template_json)
    names = {s.get("name") for p in template_json["schemas"] for s in p}
    data = {k: v for k, v in {**sample_inputs(doc_type, locale), **(inputs or {})}.items() if k in names and isinstance(v, str)}
    return await _call("/render", {"template": template_json, "inputs": [data]})
