// M56.S01.T001 acceptance for the pdf-render sidecar (node --test). Synthetic POVU data only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { render, BadTemplate } from "../render.mjs";
import { open, pageTexts, qrOnPage, sha } from "./pdftools.mjs";

const TPL = new URL("../../../backend/app/document_templates/", import.meta.url);
const tpl = (n) => JSON.parse(readFileSync(new URL(`${n}.json`, TPL), "utf8"));
const GOLDEN = new URL("./golden.json", import.meta.url);
const QR = "https://etims.povu-demo.test/verify?inv=INV-POVU-0001";

const invoiceInputs = () => {
  const rows = Array.from({ length: 60 }, (_, i) => [String(i + 1), `POVU Safi dish soap 500 ml ${i + 1}`, "12", "120.00", "1,440.00"]);
  return { company_name: "POVU Demo Ltd", company_address: "Industrial Area, Nairobi\nKRA PIN P000000000X", title: "Tax invoice",
    invoice_number: "INV-POVU-0001", invoice_date: "2026-12-05", customer_label: "Bill to", customer: "Duka Safi\nKawangware Market",
    due_label: "Due", due_date: "2027-01-04", kra_pin: "", lines: JSON.stringify(rows),
    totals: "Subtotal KES 86,400.00\nVAT KES 13,824.00\nTotal KES 100,224.00", etims_qr: QR, footer: "Thank you for your business." };
};

test("golden 60-line invoice: %PDF, page breaks, every line once, QR decodes, per-page text hash", async () => {
  const pdf = await render(tpl("sales_invoice"), [invoiceInputs()]);
  assert.equal(pdf.subarray(0, 5).toString(), "%PDF-");
  const doc = await open(pdf);
  assert.ok(doc.numPages >= 2, `60 lines must break onto a second page (got ${doc.numPages})`);
  const pages = await pageTexts(doc), all = pages.join("\n");
  for (let i = 1; i <= 60; i++) assert.equal((all.match(new RegExp(`500 ml ${i}(?!\\d)`, "g")) || []).length, 1, `line ${i} printed once`);
  assert.ok(pages.at(-1).includes("Total KES 100,224.00"), "totals follow the table on the last page");
  assert.ok(pages[1].includes("Unit price"), "the table head repeats on the next page");
  assert.equal(await qrOnPage(doc, doc.numPages), QR);
  const hashes = pages.map(sha);
  if (process.env.GOLDEN_UPDATE || !existsSync(GOLDEN)) writeFileSync(GOLDEN, JSON.stringify({ sales_invoice_60: hashes }, null, 1) + "\n");
  assert.deepEqual(hashes, JSON.parse(readFileSync(GOLDEN, "utf8")).sales_invoice_60);
});

test("EN/SW/TR glyphs survive (ğ ş İ ı ç ö ü, Swahili text)", async () => {
  const inputs = { ...invoiceInputs(), title: "Vergi faturası", customer: "Şişli Dağıtım İç Ticaret\nGöğüş Ünü", footer: "Asante kwa biashara yako." };
  const texts = (await pageTexts(await open(await render(tpl("sales_invoice"), [inputs])))).join(" ");
  for (const w of ["Vergi faturası", "Şişli Dağıtım İç Ticaret", "Göğüş Ünü", "Asante kwa biashara yako."]) assert.ok(texts.includes(w), w);
});

test("delivery note and 80 mm POS receipt render", async () => {
  const dn = await render(tpl("delivery_note"), [{ company_name: "POVU Demo Ltd", title: "Delivery note", note_number: "SH-POVU-1",
    note_date: "2026-12-05", order_ref: "Order SO-1", customer_label: "Deliver to", customer: "Duka Safi",
    lines: JSON.stringify([["1", "POVU Safi dish soap 500 ml", "12", "PCS", "LOT-2612"]]), received_by: "Received by" }]);
  assert.ok((await pageTexts(await open(dn)))[0].includes("LOT-2612"));
  const rc = await render(tpl("pos_receipt"), [{ company_name: "POVU Demo Ltd", title: "Receipt", receipt_number: "POS-1",
    receipt_date: "2026-12-05 10:00", lines: JSON.stringify([["POVU Usafi floor cleaner 1 l", "2", "560.00"]]),
    totals: "Total KES 560.00", payment: "Paid KES 600.00 (CASH)\nChange KES 40.00", etims_qr: QR, footer: "Asante" }]);
  const d = await open(rc), p = await d.getPage(1), [, , w] = p.view;
  assert.equal(Math.round(w / 72 * 25.4), 80, "receipt is 80 mm wide");
  assert.equal(await qrOnPage(d, 1, 6), QR);
});

test("refused: unknown field type, PDF/URL base, remote image, non-string input", async () => {
  const t = tpl("delivery_note");
  await assert.rejects(render({ ...t, schemas: [[...t.schemas[0], { name: "x", type: "signature", position: { x: 0, y: 0 }, width: 5, height: 5 }]] }, [{}]), BadTemplate);
  await assert.rejects(render({ ...t, basePdf: "https://povu-demo.example.com/base.pdf" }, [{}]), BadTemplate);
  const img = { ...t, schemas: [[...t.schemas[0], { name: "logo", type: "image", position: { x: 0, y: 0 }, width: 5, height: 5 }]] };
  await assert.rejects(render(img, [{ logo: "http://169.254.169.254/latest/meta-data" }]), BadTemplate);
  await assert.rejects(render(t, [{ note_number: 5 }]), BadTemplate);
});

test("M56.S01.T002 built-ins: quote, PO, GRN, payslip and GS1 lot label render", async () => {
  const one = async (n, inputs) => (await pageTexts(await open(await render(tpl(n), [inputs])))).join(" ");
  assert.ok((await one("quote", { company_name: "POVU Demo Ltd", title: "Quotation", quote_number: "QT-POVU-1 v1",
    lines: JSON.stringify([["1", "POVU Safi dish soap 500 ml", "12", "120.00", "5", "1,368.00"]]), totals: "Total KES 1,586.88" })).includes("QT-POVU-1 v1"));
  assert.ok((await one("purchase_order", { company_name: "POVU Demo Ltd", title: "Purchase order", po_number: "PO-POVU-1",
    lines: JSON.stringify([["1", "POVU 500 ml bottle", "1000", "PCS", "12.00", "12,000.00"]]) })).includes("12,000.00"));
  assert.ok((await one("goods_receipt", { company_name: "POVU Demo Ltd", title: "Goods received note", grn_number: "GRN-POVU-1",
    lines: JSON.stringify([["1", "POVU 500 ml bottle", "1000", "990", "10", "PCS", "LOT-2612", "2028-12-01"]]) })).includes("LOT-2612"));
  assert.ok((await one("payslip", { company_name: "POVU Demo Ltd", title: "Payslip", employee: "Amina Wanjiru",
    lines: JSON.stringify([["Basic salary", "50,000.00"]]), net: "Net pay KES 41,000.00" })).includes("Net pay KES 41,000.00"));
  const lab = await open(await render(tpl("lot_label"), [{ company_name: "POVU Demo Ltd", product: "POVU Safi dish soap 500 ml",
    lot_text: "Lot: LOT-2612", gs1: "(01)06164000000010(10)LOT-2612(17)281201" }]));
  const [, , w, h] = (await lab.getPage(1)).view;
  assert.deepEqual([Math.round(w / 72 * 25.4), Math.round(h / 72 * 25.4)], [100, 60], "lot label is 100 x 60 mm");
  assert.ok((await pageTexts(lab))[0].includes("LOT-2612"));
});
