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
RENDERABLE = {"SALES_INVOICE": "sales_invoice", "DELIVERY_NOTE": "delivery_note", "POS_RECEIPT": "pos_receipt"}
LOCALES = ("en", "sw", "tr")

LABELS = {
    "en": {"SALES_INVOICE": "Tax invoice", "DELIVERY_NOTE": "Delivery note", "POS_RECEIPT": "Receipt", "bill_to": "Bill to",
           "deliver_to": "Deliver to", "due": "Due", "subtotal": "Subtotal", "vat": "VAT", "total": "Total", "paid": "Paid",
           "change": "Change", "thanks": "Thank you for your business.", "received_by": "Received by (name, signature, date)",
           "head_invoice": ["#", "Item", "Qty", "Unit price", "Amount"], "head_delivery": ["#", "Item", "Qty", "Unit", "Lot"],
           "head_receipt": ["Item", "Qty", "Amount"], "kra_pin": "KRA PIN", "order": "Order"},
    "sw": {"SALES_INVOICE": "Ankara ya kodi", "DELIVERY_NOTE": "Hati ya kupokea mzigo", "POS_RECEIPT": "Risiti", "bill_to": "Mnunuzi",
           "deliver_to": "Peleka kwa", "due": "Tarehe ya kulipa", "subtotal": "Jumla ndogo", "vat": "VAT", "total": "Jumla",
           "paid": "Imelipwa", "change": "Chenji", "thanks": "Asante kwa biashara yako.",
           "received_by": "Imepokelewa na (jina, sahihi, tarehe)",
           "head_invoice": ["#", "Bidhaa", "Idadi", "Bei ya kipimo", "Kiasi"], "head_delivery": ["#", "Bidhaa", "Idadi", "Kipimo", "Kundi"],
           "head_receipt": ["Bidhaa", "Idadi", "Kiasi"], "kra_pin": "PIN ya KRA", "order": "Oda"},
    "tr": {"SALES_INVOICE": "Vergi faturası", "DELIVERY_NOTE": "İrsaliye", "POS_RECEIPT": "Fiş", "bill_to": "Fatura adresi",
           "deliver_to": "Teslim adresi", "due": "Vade", "subtotal": "Ara toplam", "vat": "KDV", "total": "Toplam", "paid": "Ödenen",
           "change": "Para üstü", "thanks": "Teşekkür ederiz.", "received_by": "Teslim alan (ad, imza, tarih)",
           "head_invoice": ["#", "Ürün", "Miktar", "Birim fiyat", "Tutar"], "head_delivery": ["#", "Ürün", "Miktar", "Birim", "Parti"],
           "head_receipt": ["Ürün", "Miktar", "Tutar"], "kra_pin": "KRA PIN", "order": "Sipariş"},
}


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
    key = {"SALES_INVOICE": "head_invoice", "DELIVERY_NOTE": "head_delivery", "POS_RECEIPT": "head_receipt"}[doc_type]
    for s in tpl["schemas"][0]:
        if s.get("type") == "table":
            s["head"] = L[key]


def _drop_empty_qr(tpl: dict, inputs: dict) -> None:
    for page in tpl["schemas"]:
        page[:] = [s for s in page if not (s.get("type") == "qrcode" and not inputs.get(s["name"]))]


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
                "lines": json.dumps(rows, ensure_ascii=False), "received_by": L["received_by"]}
    if doc_type == "POS_RECEIPT":
        from app.models.pos import POSSale, POSSaleLine
        s = (await db.execute(select(POSSale).where(POSSale.id == record_id).options(
            selectinload(POSSale.lines).selectinload(POSSaleLine.product)))).scalar_one_or_none()
        if s is None:
            raise TemplateError("Sale not found", 404)
        rows = [[ln.product.name if ln.product else "", num(ln.qty), f"{Decimal(ln.line_total or 0):,.2f}"] for ln in s.lines]
        pay = f"{L['paid']} {money(s.amount_paid)} ({s.payment_method.value if hasattr(s.payment_method, 'value') else s.payment_method})"
        return {**head, "receipt_number": s.sale_no, "receipt_date": (s.created_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M"),
                "lines": json.dumps(rows, ensure_ascii=False),
                "totals": f"{L['subtotal']} {money(s.subtotal)}\n{L['vat']} {money(s.tax_total)}\n{L['total']} {money(s.sale_total)}",
                "payment": pay + (f"\n{L['change']} {money(s.change_given)}" if s.change_given else ""),
                "etims_qr": "", "footer": L["thanks"]}
    raise TemplateError(f"{doc_type} cannot be rendered yet", 422)


async def render_record(db: AsyncSession, doc_type: str, record_id: uuid.UUID, locale: str = "en") -> bytes:
    if doc_type not in RENDERABLE:
        raise TemplateError(f"{doc_type} cannot be rendered yet", 422)
    locale = locale if locale in LOCALES else "en"
    L = LABELS[locale]
    inputs = await build_inputs(db, doc_type, record_id, L)
    tpl, is_builtin = await active_template(db, doc_type, locale)
    if is_builtin:
        _localize_builtin(tpl, doc_type, L)
    _drop_empty_qr(tpl, inputs)
    names = {s["name"] for p in tpl["schemas"] for s in p}
    return await _call("/render", {"template": tpl, "inputs": [{k: v for k, v in inputs.items() if k in names}]})
