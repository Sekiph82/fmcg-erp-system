"""M56.S03.T001 receipt / supplier-invoice OCR → grounded field extraction → DRAFT for human review (never posted).

Every value stored is quoted from the OCR text: the rule-based reader only copies OCR tokens, and the optional LLM pass (the
ERP's own ai_provider) is checked value by value against the OCR text; anything not found there is dropped and listed as
rejected. A blank or hostile picture gives "no text", never a guess. Kenyan fields: KRA PIN, eTIMS CU number, VAT rate/amount
(16 %), M-Pesa transaction codes. The picture stays in memory; nothing is written to disk.
"""
from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services import ocr_engine

MONEY = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{3})*(?:\.\d{2})|(?<![\d.,])\d+\.\d{2}(?![\d])")
PIN = re.compile(r"\b[AP]\d{9}[A-Z]\b")
CU = re.compile(r"\bCU\s*(?:No\.?|Number|#)?\s*[:.]?\s*([A-Z0-9]{8,30})\b", re.I)
DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b")
DOC_NO = re.compile(r"\b[A-Z]{2,6}(?:-[A-Z0-9]{2,12}){1,3}\b")
MPESA_TOKEN = re.compile(r"\b[A-Z0-9]{10}\b")
QTY = re.compile(r"^\d{1,3}(?:,\d{3})*(?:\.\d+)?$")
# subtotal / VAT / total labels in the three UI languages (the same words the ERP's own documents print)
SUBTOTAL = ("subtotal", "sub total", "jumla ndogo", "ara toplam")
VAT = ("vat", "kodi", "kdv")
TOTAL = ("total", "jumla", "toplam", "genel toplam")
_sems: dict = defaultdict(lambda: asyncio.Semaphore(max(1, settings.OCR_MAX_CONCURRENT_PER_COMPANY)))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def _money(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None


def _field(value, line: dict, conf=None, source: str = "ocr") -> dict:
    return {"value": value, "confidence": conf if conf is not None else line.get("score"), "box": line.get("box"), "source": source,
            "quote": line["text"]}


def rows(lines: list[dict]) -> list[list[dict]]:
    """Group OCR boxes into visual rows (same baseline), left to right."""
    boxed = [l for l in lines if l.get("box")]
    boxed.sort(key=lambda l: (l["box"][1] + l["box"][3]) / 2)
    out: list[list[dict]] = []
    for l in boxed:
        yc, h = (l["box"][1] + l["box"][3]) / 2, max(1.0, l["box"][3] - l["box"][1])
        if out:
            last = out[-1]
            lyc = sum((x["box"][1] + x["box"][3]) / 2 for x in last) / len(last)
            if abs(yc - lyc) < h * 0.5:
                last.append(l)
                continue
        out.append([l])
    return [sorted(r, key=lambda x: x["box"][0]) for r in out]


def _items(rws: list[list[dict]]) -> list[dict]:
    """A table row: [#] description qty unit-price amount, with the last two cells money."""
    items = []
    for r in rws:
        cells = [c["text"].strip() for c in r]
        if len(cells) < 4 or not MONEY.fullmatch(cells[-1]) or not MONEY.fullmatch(cells[-2]) or not QTY.match(cells[-3]):
            continue
        desc_cells = [c for c in r[:-3] if not re.fullmatch(r"\d{1,3}", c["text"].strip())]
        if not desc_cells:
            continue
        desc = " ".join(c["text"].strip() for c in desc_cells)
        qty, price, amount = _money(cells[-3]), _money(cells[-2]), _money(cells[-1])
        items.append({"description": desc, "qty": cells[-3], "unit_price": cells[-2], "amount": cells[-1],
                      "confidence": min(c.get("score") or 0 for c in r), "box": [min(c["box"][0] for c in r), min(c["box"][1] for c in r),
                                                                               max(c["box"][2] for c in r), max(c["box"][3] for c in r)],
                      "arithmetic_ok": qty is not None and price is not None and amount is not None and abs(qty * price - amount) <= Decimal("0.05")})
    return items


def _label_amount(lines: list[dict], labels: tuple, exclude: tuple = ()) -> tuple[dict, str] | None:
    for l in lines:
        t = _norm(l["text"])
        if any(t.startswith(x) or f" {x} " in f" {t} " for x in labels) and not any(x in t for x in exclude):
            m = MONEY.findall(l["text"])
            if m:
                return l, m[-1]
    return None


def extract_rules(lines: list[dict]) -> dict:
    """Rule-based reader: only copies OCR tokens. → {fields, line_items, checks}"""
    f: dict = {}
    if not lines:
        return {"fields": f, "line_items": [], "checks": {}}
    top = sorted([l for l in lines if l.get("box")] or lines, key=lambda l: (l.get("box") or [0, 0])[1])
    f["vendor"] = _field(top[0]["text"].strip(), top[0])
    for l in lines:
        t = l["text"]
        if "kra_pin" not in f and (m := PIN.search(t)):
            f["kra_pin"] = _field(m.group(0), l)
        if "etims_cu" not in f and (m := CU.search(t)):
            f["etims_cu"] = _field(m.group(1), l)
        if "date" not in f and (m := DATE.search(t)):
            f["date"] = _field(m.group(1), l)
        if "document_no" not in f and (m := DOC_NO.search(t)) and not m.group(0).startswith(("KRA", "CU")):
            f["document_no"] = _field(m.group(0), l)
        if re.search(r"m-?pesa", t, re.I):
            for tok in MPESA_TOKEN.findall(t):
                if sum(ch.isdigit() for ch in tok) >= 2 and sum(ch.isalpha() for ch in tok) >= 3 and not tok.startswith("KRA"):
                    f.setdefault("mpesa_codes", {"value": [], "confidence": l.get("score"), "box": l.get("box"), "source": "ocr",
                                                 "quote": t})["value"].append(tok)
    if (r := _label_amount(lines, SUBTOTAL)):
        f["subtotal"] = _field(r[1], r[0])
    if (r := _label_amount(lines, VAT, exclude=SUBTOTAL)):
        f["vat_amount"] = _field(r[1], r[0])
        if (m := re.search(r"(\d{1,2}(?:\.\d+)?)\s?%", r[0]["text"])):
            f["vat_rate"] = _field(m.group(1) + "%", r[0])
    if (r := _label_amount(lines, TOTAL, exclude=SUBTOTAL)):
        f["total"] = _field(r[1], r[0])
    items = _items(rows(lines))
    checks = {}
    sub, vat, tot = (_money(f[k]["value"]) if k in f else None for k in ("subtotal", "vat_amount", "total"))
    if items and sub is not None:
        checks["lines_add_up_to_subtotal"] = abs(sum(_money(i["amount"]) for i in items) - sub) <= Decimal("0.05")
    if None not in (sub, vat, tot):
        checks["subtotal_plus_vat_is_total"] = abs(sub + vat - tot) <= Decimal("0.05")
    if sub is not None and vat is not None and "vat_rate" in f:
        rate = _money(f["vat_rate"]["value"].rstrip("%"))
        checks["vat_matches_rate"] = rate is not None and abs(sub * rate / 100 - vat) <= Decimal("0.05")
    return {"fields": f, "line_items": items, "checks": checks}


LLM_KEYS = ("vendor", "document_no", "date", "kra_pin", "etims_cu", "subtotal", "vat_amount", "total")


async def extract_llm(lines: list[dict], found: dict) -> tuple[dict, list[dict]]:
    """Ask the ERP's own LLM for the fields the rules did not find; keep only values quoted from the OCR text."""
    from app.services.ai_provider import MockProvider, get_ai_provider
    missing = [k for k in LLM_KEYS if k not in found]
    if not settings.OCR_LLM_EXTRACTION or not missing or not lines:
        return {}, []
    provider = get_ai_provider()
    if isinstance(provider, MockProvider):
        return {}, []
    body = "\n".join(l["text"] for l in lines)[:6000]
    try:
        obj, _ = await provider.generate_structured_output(
            "Fields of a Kenyan receipt or supplier invoice. Copy each value EXACTLY as it appears in the OCR text below, or null "
            f"when it is not there. Never compute or guess. Keys: {', '.join(missing)}.\n\nOCR text:\n{body}",
            system="You extract fields from OCR text. You only quote text that is present.", schema_hint="{" + ", ".join(f'"{k}": string|null' for k in missing) + "}")
    except Exception:
        return {}, []
    kept, rejected = {}, []
    corpus = _norm(body)
    for k in missing:
        v = obj.get(k) if isinstance(obj, dict) else None
        if v in (None, "", []):
            continue
        quote = next((l for l in lines if _norm(str(v)) and _norm(str(v)) in _norm(l["text"])), None)
        if quote is None or _norm(str(v)) not in corpus:
            rejected.append({"field": k, "value": str(v)[:120], "reason": "not in the OCR text"})
            continue
        kept[k] = _field(str(v).strip(), quote, source="llm")
    return kept, rejected


async def _company_key(db: AsyncSession) -> str:
    return str((await db.execute(sql_text("SELECT current_setting('app.company_id', true)"))).scalar() or "default")


async def scan(db: AsyncSession, user, data: bytes, kind: str, file_name: str | None):
    """Picture → OCR (worker thread, per-company concurrency cap) → grounded fields → DRAFT record."""
    from app.models.receipt_ocr import OCRStatus, ReceiptOCRRecord
    async with _sems[await _company_key(db)]:
        try:
            lines = await ocr_engine.read_async(data)
        except ocr_engine.OcrError:
            raise
        except Exception as e:
            raise ocr_engine.OcrError(503, f"Text recognition is not available ({type(e).__name__}).")
    if not lines:
        raise ocr_engine.OcrError(422, "No text could be read from this picture; nothing was extracted.")
    res = extract_rules(lines)
    llm, rejected = await extract_llm(lines, res["fields"])
    fields = {**llm, **res["fields"]}
    total = _money(fields["total"]["value"]) if "total" in fields else None
    vat = _money(fields["vat_amount"]["value"]) if "vat_amount" in fields else None
    scores = [l["score"] for l in lines if l.get("score") is not None]
    st = ocr_engine.status()
    rec = ReceiptOCRRecord(
        submitted_by=getattr(user, "username", None), user_id=str(user.id), image_url=f"upload:{(file_name or 'picture')[:200]}",
        file_name=(file_name or None) and file_name[:300], mime_type="image/png" if data.startswith(b"\x89PNG") else "image/jpeg",
        extracted_date=fields["date"]["value"] if "date" in fields else None,
        extracted_vendor=(fields["vendor"]["value"][:300] if "vendor" in fields else None), extracted_amount=total,
        extracted_currency="KES" if "kes" in _norm(" ".join(l["text"] for l in lines)) else None, extracted_tax_amount=vat,
        raw_extracted_text="\n".join(l["text"] for l in lines)[:20000],
        confidence_score=int(round(100 * min(scores))) if scores else None, status=OCRStatus.PROCESSED,
        processing_notes=f"{st['engine']} OCR, {len(lines)} text boxes; DRAFT for review, nothing posted",
        processed_at=datetime.now(timezone.utc).replace(tzinfo=None),
        doc_kind=kind, engine=str(st.get("detail") or st["engine"])[:60], fields=fields, line_items=res["line_items"],
        checks=res["checks"], rejected=rejected, ocr_lines=lines[:2000], review_status="DRAFT")
    db.add(rec)
    await db.flush()
    return rec


def reviewed(rec, user, fields: dict, line_items: list | None):
    """A person confirms or corrects the values; the record stays a draft for posting elsewhere (never posted here)."""
    if rec.review_status != "DRAFT":
        raise ocr_engine.OcrError(409, "This scan is already reviewed.")
    rec.reviewed_fields = {"fields": fields, "line_items": line_items if line_items is not None else rec.line_items}
    rec.review_status, rec.reviewed_by, rec.reviewed_at = "REVIEWED", getattr(user, "username", None), datetime.now(timezone.utc)
    if fields.get("total"):
        rec.extracted_amount = _money(str(fields["total"]))
    if fields.get("vendor"):
        rec.extracted_vendor = str(fields["vendor"])[:300]
    if fields.get("date"):
        rec.extracted_date = str(fields["date"])[:20]
