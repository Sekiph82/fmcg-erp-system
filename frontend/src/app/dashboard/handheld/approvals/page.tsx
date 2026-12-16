"use client";
// M60 D2-D4 approval inbox for the responsible managers: warehouse manager (count, transfer), production manager (scrap),
// quality manager (sample draws), plant manager above the company's thresholds. Booking happens on the last approval.
import { useCallback, useEffect, useState } from "react";
import { RequirePermission } from "@/components/PermissionGuard";
import { Adjustment, stockAdjustmentsApi } from "@/lib/stockAdjustments";
import { tx } from "@/lib/i18n/core";

type Scope = "to_decide" | "mine";

export default function HandheldApprovalsPage() {
  const [scope, setScope] = useState<Scope>("to_decide");
  const [rows, setRows] = useState<Adjustment[]>([]);
  const [note, setNote] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(() => {
    setErr(null);
    stockAdjustmentsApi.list(scope).then(setRows).catch((e) => setErr(String(e.message ?? e)));
  }, [scope]);
  useEffect(load, [load]);

  const decide = async (a: Adjustment, approve: boolean) => {
    setBusy(a.id + approve); setErr(null);
    try { await stockAdjustmentsApi.decide(a.id, approve, note[a.id] ?? ""); load(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); load(); }
    finally { setBusy(null); }
  };
  const kindLabel = (a: Adjustment) => ({ COUNT: tx("Count"), TRANSFER: tx("Transfer"), SCRAP: tx("Scrap"), SAMPLE_DRAW: tx("QC sample"), LAB_SAMPLE: tx("Lab sample"), LAB_TRIAL: tx("Lab trial"), STABILITY: tx("Stability study") }[a.reason_code]);

  return (
    <RequirePermission permission="inventory.view">
      <div className="mx-auto max-w-xl space-y-3 p-3">
        <h1 className="text-xl font-bold text-gray-900">{tx("Stock adjustment approvals")}</h1>
        <div role="tablist" className="grid grid-cols-2 gap-2">
          {(["to_decide", "mine"] as Scope[]).map((s) => (
            <button key={s} role="tab" aria-selected={scope === s} onClick={() => setScope(s)}
              className={`min-h-11 rounded-lg border px-3 text-sm font-semibold ${scope === s ? "border-indigo-700 bg-indigo-700 text-white" : "border-gray-300 bg-white text-gray-800"}`}>
              {s === "to_decide" ? tx("To approve") : tx("My requests")}
            </button>
          ))}
        </div>
        {err && <p role="alert" className="rounded-lg bg-red-50 p-2 text-sm text-red-800">{err}</p>}
        {rows.length === 0 && <p className="text-sm text-gray-500">{tx("Nothing waiting.")}</p>}
        {rows.map((a) => (
          <div key={a.id} className="space-y-2 rounded-lg border bg-white p-3 shadow-sm" data-testid="adjustment">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold">{kindLabel(a)} · {a.number}</span>
              <span className="rounded-full bg-gray-100 px-2 py-0.5 text-xs">{a.status}{a.awaiting_role ? ` → ${a.awaiting_role}` : ""}</span>
            </div>
            <p className="text-sm"><b>{a.item_code}</b> {a.item_name} {a.lot_number ? `· ${tx("Lot")} ${a.lot_number}` : ""}</p>
            <p className="text-sm text-gray-700">
              {a.warehouse_code} {a.location_code ? `/ ${a.location_code}` : ""}{a.to_location_code ? ` → ${a.to_location_code}` : ""}
            </p>
            <p className="text-sm">
              {a.reason_code === "COUNT"
                ? tx("Book {book} {uom}, counted {counted} {uom}, difference {delta} {uom}", { book: a.book_quantity, counted: a.counted_quantity ?? "", delta: a.delta, uom: a.uom })
                : tx("{qty} {uom}", { qty: a.quantity, uom: a.uom })}
              {" · "}KES {a.value_kes}{a.level_required === 2 ? ` · ${tx("plant manager also approves")}` : ""}
            </p>
            <p className="text-sm text-gray-600">{a.reason}{a.reference ? ` (${a.reference})` : ""}{a.requested_by_name ? ` — ${a.requested_by_name}` : ""}</p>
            {a.rejected_reason && <p className="text-sm text-red-700">{a.rejected_reason}</p>}
            {a.error && <p className="text-sm text-red-700">{a.error}</p>}
            {scope === "to_decide" && (<>
              <input value={note[a.id] ?? ""} onChange={(e) => setNote({ ...note, [a.id]: e.target.value })} placeholder={tx("Note (required to reject)")} maxLength={500}
                className="min-h-11 w-full rounded-lg border border-gray-300 px-3 text-base" aria-label={tx("Note")} />
              <div className="grid grid-cols-2 gap-2">
                <button onClick={() => decide(a, true)} disabled={busy !== null} className="min-h-11 rounded-lg bg-green-700 px-3 text-sm font-semibold text-white disabled:opacity-40">{tx("Approve")}</button>
                <button onClick={() => decide(a, false)} disabled={busy !== null || !(note[a.id] ?? "").trim()} className="min-h-11 rounded-lg bg-red-700 px-3 text-sm font-semibold text-white disabled:opacity-40">{tx("Reject")}</button>
              </div>
            </>)}
          </div>
        ))}
      </div>
    </RequirePermission>
  );
}
