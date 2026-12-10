"use client";
// M56.S03.T001 scan a receipt or supplier invoice: OCR reads it, the values are quoted from the picture, a person checks and saves them.

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/context/AuthContext";
import { AccessDenied } from "@/components/PermissionGuard";
import { Button } from "@/components/ui/Button";
import { receiptOcrApi, OcrScan, OCR_KEYS } from "@/lib/receiptOcr";
import { tx, lx } from "@/lib/i18n/core";

const LABELS: Record<string, string> = lx(() => ({
  vendor: tx("Vendor"), document_no: tx("Document no."), date: tx("Date"), kra_pin: tx("KRA PIN"), etims_cu: "eTIMS CU no.",
  mpesa_codes: tx("M-Pesa codes"), subtotal: tx("Subtotal"), vat_rate: tx("VAT rate"), vat_amount: tx("VAT amount"), total: tx("Total"),
}));

function errText(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? d : (e as Error)?.message ?? String(e);
}

const show = (v: string | string[] | undefined) => (Array.isArray(v) ? v.join(", ") : v ?? "");

function Review({ scan, onSaved }: { scan: OcrScan; onSaved: (s: OcrScan) => void }) {
  const f = scan.fields ?? {};
  const saved = scan.reviewed_fields?.fields;
  const [vals, setVals] = useState<Record<string, string>>(() =>
    Object.fromEntries(OCR_KEYS.map((k) => [k, saved?.[k] ?? show(f[k]?.value)])));
  const [msg, setMsg] = useState("");
  const done = scan.review_status !== "DRAFT";
  async function save() {
    try { onSaved(await receiptOcrApi.review(scan.id, vals)); setMsg(""); } catch (e) { setMsg(errText(e)); }
  }
  return (
    <div className="glow-card p-5 space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-400">{scan.file_name} · {scan.engine}</p>
        <span className={`text-xs px-2 py-0.5 rounded ${done ? "bg-emerald-900 text-emerald-300" : "bg-amber-900 text-amber-300"}`}>
          {done ? tx("Reviewed") : tx("Draft – check every value")}
        </span>
      </div>
      {scan.is_duplicate && <p className="text-sm text-red-400">{tx("Same vendor, total and date as an earlier scan.")}</p>}
      <div className="grid md:grid-cols-2 gap-3">
        {OCR_KEYS.map((k) => (
          <label key={k} className="text-sm space-y-1">
            <span className="text-slate-400">{LABELS[k]}
              {f[k] && <span className="ml-2 text-[10px] text-slate-500">{f[k].source === "llm" ? tx("AI, found in the text") : tx("read from the picture")}</span>}
              {!f[k] && <span className="ml-2 text-[10px] text-amber-500">{tx("not read")}</span>}
            </span>
            <input value={vals[k]} disabled={done} onChange={(e) => setVals({ ...vals, [k]: e.target.value })}
              className="w-full rounded bg-slate-900 border border-slate-700 px-2 py-1 text-slate-200" />
          </label>
        ))}
      </div>
      {!!scan.line_items?.length && (
        <table className="w-full text-sm">
          <thead><tr className="text-slate-500 text-left">
            <th>{tx("Description")}</th><th>{tx("Qty")}</th><th>{tx("Unit price")}</th><th>{tx("Amount")}</th><th />
          </tr></thead>
          <tbody>{scan.line_items.map((l, i) => (
            <tr key={i} className="border-t border-slate-800">
              <td>{l.description}</td><td>{l.qty}</td><td>{l.unit_price}</td><td>{l.amount}</td>
              <td className={l.arithmetic_ok ? "text-emerald-400" : "text-red-400"}>{l.arithmetic_ok ? "✓" : tx("qty × price ≠ amount")}</td>
            </tr>))}
          </tbody>
        </table>
      )}
      {Object.entries(scan.checks ?? {}).map(([k, ok]) => (
        <p key={k} className={`text-xs ${ok ? "text-emerald-400" : "text-red-400"}`}>
          {ok ? "✓" : "✗"} {k === "subtotal_plus_vat_is_total" ? tx("Subtotal + VAT = total") : tx("VAT matches the rate")}
        </p>
      ))}
      {!!scan.rejected?.length && (
        <p className="text-xs text-slate-500">{tx("AI suggestions not found in the picture and dropped:")} {scan.rejected.map((r) => r.key).join(", ")}</p>
      )}
      {msg && <p className="text-sm text-red-400">{msg}</p>}
      {!done && <Button onClick={save}>{tx("Save reviewed values")}</Button>}
    </div>
  );
}

export default function ReceiptScanPage() {
  const { hasPermission, loading } = useAuth();
  const qc = useQueryClient();
  const [kind, setKind] = useState<OcrScan["doc_kind"]>("RECEIPT");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [current, setCurrent] = useState<OcrScan | null>(null);
  const allowed = ["finance.view", "procurement.view", "procurement.create", "inventory.view"].some((p) => hasPermission(p));
  const { data: scans = [] } = useQuery({ queryKey: ["ocr-scans"], queryFn: receiptOcrApi.list, enabled: allowed });
  if (loading) return null;
  if (!allowed) return <AccessDenied permission="finance.view / procurement.view" />;

  async function upload(file: File) {
    setBusy(true); setMsg("");
    try { setCurrent(await receiptOcrApi.scan(file, kind)); qc.invalidateQueries({ queryKey: ["ocr-scans"] }); }
    catch (e) { setMsg(errText(e)); }
    finally { setBusy(false); }
  }
  async function open(id: string) {
    try { setCurrent(await receiptOcrApi.get(id)); } catch (e) { setMsg(errText(e)); }
  }

  return (
    <div className="p-6 space-y-6 text-slate-200">
      <div>
        <h1 className="text-2xl font-bold text-white">{tx("Scan receipt or supplier invoice")}</h1>
        <p className="text-slate-500 text-sm mt-0.5">{tx("Only values printed on the picture are filled in. Nothing is posted until a person checks them.")}</p>
      </div>
      <div className="glow-card p-5 flex flex-wrap items-center gap-3">
        <select aria-label={tx("Document type")} value={kind} onChange={(e) => setKind(e.target.value as OcrScan["doc_kind"])}
          className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-sm">
          <option value="RECEIPT">{tx("Receipt")}</option>
          <option value="SUPPLIER_INVOICE">{tx("Supplier invoice")}</option>
        </select>
        <input type="file" aria-label={tx("Receipt or invoice picture")} accept="image/jpeg,image/png" capture="environment" disabled={busy}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(f); e.target.value = ""; }} className="text-sm" />
        {busy && <span className="text-sm text-slate-400">{tx("Reading the picture…")}</span>}
        {msg && <span className="text-sm text-red-400">{msg}</span>}
      </div>
      {current && <Review key={current.id + current.review_status} scan={current} onSaved={(s) => { setCurrent(s); qc.invalidateQueries({ queryKey: ["ocr-scans"] }); }} />}
      <div className="glow-card p-5">
        <h2 className="text-sm font-semibold text-white mb-2">{tx("Recent scans")}</h2>
        <table className="w-full text-sm">
          <tbody>{scans.map((s) => (
            <tr key={s.id} className="border-t border-slate-800 cursor-pointer hover:bg-white/[0.03]" onClick={() => open(s.id)}>
              <td className="py-1">{s.created_at.slice(0, 10)}</td><td>{s.extracted_vendor ?? "—"}</td>
              <td>{s.extracted_amount ?? "—"}</td><td>{s.review_status === "DRAFT" ? tx("Draft") : tx("Reviewed")}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
