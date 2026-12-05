"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { posApi, POSSale, POSPaymentMethod, fmtKES } from "@/lib/pos";
import { Button } from "@/components/ui/Button";
import { tx, getLocale } from "@/lib/i18n/core";
import { printReceipt } from "@/lib/pos";
import { BarcodeScanButton } from "@/components/BarcodeScanButton";

function fmtDate(d: string) {
  return new Date(d).toLocaleString("en-KE", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function MethodBadge({ m }: { m: POSPaymentMethod }) {
  const cls: Record<POSPaymentMethod, string> = {
    CASH:  "bg-green-100 text-green-700",
    MPESA: "bg-blue-100 text-blue-700",
    CARD:  "bg-purple-100 text-purple-700",
    SPLIT: "bg-yellow-100 text-yellow-700",
  };
  return <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${cls[m]}`}>{m}</span>;
}

export default function POSSalesPage() {
  const qc = useQueryClient();
  const [selected, setSelected] = useState<POSSale | null>(null);
  const [retQty, setRetQty] = useState<Record<string, string>>({});
  const [mailTo, setMailTo] = useState("");
  const [receiptMsg, setReceiptMsg] = useState("");
  const [lookup, setLookup] = useState("");
  const [lookupMsg, setLookupMsg] = useState("");
  const mailMut = useMutation({
    mutationFn: (id: string) => posApi.emailReceipt(id, mailTo, getLocale()),
    onSuccess: (r) => setReceiptMsg(`${tx("Receipt sent to")} ${r.sent_to}`),
    onError: (e) => setReceiptMsg((e as Error).message),
  });

  const { data: sales = [], isLoading } = useQuery({
    queryKey: ["pos-sales"],
    queryFn: posApi.listSales,
  });

  const voidMut = useMutation({
    mutationFn: (id: string) => posApi.voidSale(id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["pos-sales"] }); setSelected(null); },
  });

  // M56.S02.T001: return some or all lines of a completed sale (restock + GL reversal on the server)
  const returnMut = useMutation({
    mutationFn: (sale: POSSale) => {
      const lines = sale.lines
        .map(l => ({ line_id: l.id, qty: parseFloat(retQty[l.id] ?? "") || 0 }))
        .filter(l => l.qty > 0);
      return posApi.returnSale(sale.id, lines.length ? lines : undefined);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["pos-sales"] }); setSelected(null); setRetQty({}); },
  });
  const canReturn = (s: POSSale) => s.status === "COMPLETED" && s.sale_type !== "RETURN"
    && s.lines.some(l => Number(l.returned_qty) < Number(l.qty));

  const totals = {
    count: sales.length,
    total: sales.reduce((s, r) => s + r.sale_total, 0),
    voided: sales.filter(r => r.status === "VOIDED").length,
  };

  function openReceipt(code: string) {
    const hit = sales.find(x => x.sale_no === code.trim());
    setLookupMsg(hit ? "" : `${tx("No sale with receipt number")} ${code.trim()}`);
    if (hit) { setSelected(hit); setLookup(""); }
  }

  return (
    <div className="p-6 space-y-6 max-w-7xl mx-auto">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{tx("Sales History")}</h1>
          <p className="text-sm text-gray-500">{tx("All POS transactions")}</p>
        </div>
      </div>

      {/* the receipt barcode carries the sale number: a scanner (keyboard wedge or camera) opens that sale for reprint or return */}
      <div className="flex gap-2 items-center">
        <input value={lookup} onChange={e => setLookup(e.target.value)} placeholder={tx("Scan or type receipt number")}
          aria-label={tx("Scan or type receipt number")} className="flex-1 border rounded px-3 py-2 text-sm font-mono"
          onKeyDown={e => { if (e.key === "Enter") openReceipt(lookup); }} />
        <BarcodeScanButton onScan={openReceipt} label={tx("Camera")} />
        {lookupMsg && <span className="text-xs text-red-600">{lookupMsg}</span>}
      </div>

      <div className="grid grid-cols-3 gap-4">
        <div className="bg-white rounded-xl border p-4">
          <div className="text-xs text-gray-500 font-medium">{tx("Total Sales")}</div>
          <div className="text-2xl font-bold text-gray-900">{totals.count}</div>
        </div>
        <div className="bg-white rounded-xl border p-4">
          <div className="text-xs text-gray-500 font-medium">{tx("Revenue")}</div>
          <div className="text-2xl font-bold text-gray-900">{fmtKES(totals.total)}</div>
        </div>
        <div className="bg-white rounded-xl border p-4">
          <div className="text-xs text-gray-500 font-medium">{tx("Voided")}</div>
          <div className="text-2xl font-bold text-red-600">{totals.voided}</div>
        </div>
      </div>

      <div className="bg-white rounded-xl border shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-8 text-center text-gray-400">{tx("Loading sales…")}</div>
        ) : sales.length === 0 ? (
          <div className="p-8 text-center text-gray-400">{tx("No sales recorded yet.")}</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 border-b">
                <tr>
                  {[tx("Sale #"), tx("Cashier"), tx("Customer"), tx("Method"), tx("Items"), tx("Total"), tx("Status"), tx("Date"), ""].map(h => (
                    <th key={h} className="px-4 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {sales.map(s => (
                  <tr key={s.id} className="hover:bg-gray-50">
                    <td className="px-4 py-3 font-mono font-medium text-gray-900">
                      {s.sale_no}
                      {s.sale_type === "RETURN" && <span className="ml-1 text-xs font-semibold px-1.5 py-0.5 rounded bg-orange-100 text-orange-700">{tx("RETURN")}</span>}
                    </td>
                    <td className="px-4 py-3 text-gray-700">{s.cashier_name ?? "—"}</td>
                    <td className="px-4 py-3 text-gray-700">{s.customer_name ?? "—"}</td>
                    <td className="px-4 py-3"><MethodBadge m={s.payment_method} /></td>
                    <td className="px-4 py-3 text-gray-600">{s.lines.length}</td>
                    <td className="px-4 py-3 font-semibold text-gray-900">{fmtKES(s.sale_total)}</td>
                    <td className="px-4 py-3">
                      {s.status === "VOIDED"
                        ? <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-red-100 text-red-700">VOIDED</span>
                        : <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-green-100 text-green-700">COMPLETED</span>
                      }
                    </td>
                    <td className="px-4 py-3 text-xs text-gray-500">{fmtDate(s.created_at)}</td>
                    <td className="px-4 py-3">
                      <button onClick={() => setSelected(s)}
                        className="text-xs px-2 py-1 rounded bg-blue-50 text-blue-700 hover:bg-blue-100">
                        {tx("View")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {selected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" onClick={() => setSelected(null)}>
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-lg p-6 space-y-4" onClick={e => e.stopPropagation()}>
            <div className="flex justify-between items-start">
              <h2 className="text-lg font-bold">{selected.sale_no}</h2>
              <button onClick={() => setSelected(null)} className="text-gray-400 hover:text-gray-600 text-xl">✕</button>
            </div>
            <div className="grid grid-cols-2 gap-2 text-sm text-gray-600 bg-gray-50 rounded-lg p-3">
              <div><span className="font-medium">{tx("Cashier:")}</span> {selected.cashier_name ?? "—"}</div>
              <div><span className="font-medium">{tx("Payment:")}</span> <MethodBadge m={selected.payment_method} /></div>
              <div><span className="font-medium">{tx("Amount paid:")}</span> {selected.amount_paid != null ? fmtKES(selected.amount_paid) : "—"}</div>
              <div><span className="font-medium">{tx("Change:")}</span> {selected.change_given != null ? fmtKES(selected.change_given) : "—"}</div>
              {selected.mpesa_ref && <div className="col-span-2"><span className="font-medium">{tx("M-Pesa ref:")}</span> {selected.mpesa_ref}</div>}
            </div>
            <table className="w-full text-sm">
              <thead><tr className="border-b"><th className="text-left py-1">{tx("Product")}</th><th className="text-right py-1">{tx("Qty")}</th><th className="text-right py-1">{tx("Total")}</th>{canReturn(selected) && <th className="text-right py-1">{tx("Return qty")}</th>}</tr></thead>
              <tbody>
                {selected.lines.map(l => (
                  <tr key={l.id} className="border-b border-gray-50">
                    <td className="py-1.5">{l.product_name ?? l.product_id}</td>
                    <td className="py-1.5 text-right">{l.qty}</td>
                    <td className="py-1.5 text-right font-medium">{fmtKES(l.line_total)}</td>
                    {canReturn(selected) && (
                      <td className="py-1.5 text-right">
                        {Number(l.returned_qty) >= Number(l.qty)
                          ? <span className="text-xs text-gray-400">{tx("Returned")}</span>
                          : <input type="number" min={0} max={Number(l.qty) - Number(l.returned_qty)} step={1}
                              aria-label={tx("Return qty")} value={retQty[l.id] ?? ""}
                              onChange={e => setRetQty(q => ({ ...q, [l.id]: e.target.value }))}
                              className="w-16 border rounded px-1 py-0.5 text-xs text-right" />}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="flex justify-between font-bold text-lg border-t pt-2">
              <span>{tx("Total")}</span><span>{fmtKES(selected.sale_total)}</span>
            </div>
            {selected.status === "COMPLETED" && selected.sale_type !== "RETURN" && (
              <div className="flex flex-wrap gap-2 items-center border-t pt-3">
                <Button variant="secondary" onClick={() => { setReceiptMsg(""); printReceipt(selected.id).catch(e => setReceiptMsg((e as Error).message)); }}>
                  {tx("Print receipt")}
                </Button>
                <input type="email" value={mailTo} onChange={e => setMailTo(e.target.value)} placeholder={tx("Customer e-mail")}
                  aria-label={tx("Customer e-mail")} className="flex-1 min-w-0 border rounded px-2 py-1.5 text-sm" />
                <Button variant="secondary" disabled={!mailTo.includes("@") || mailMut.isPending} onClick={() => mailMut.mutate(selected.id)}>
                  {tx("E-mail receipt")}
                </Button>
                {selected.etims_receipt_no && <span className="text-xs text-gray-500">eTIMS {selected.etims_receipt_no}</span>}
                {receiptMsg && <p className="w-full text-xs text-gray-600">{receiptMsg}</p>}
              </div>
            )}
            {(voidMut.isError || returnMut.isError) && (
              <p className="text-xs text-red-600">{((voidMut.error ?? returnMut.error) as Error).message}</p>
            )}
            <div className="flex justify-end gap-2 pt-2">
              {canReturn(selected) && (
                <Button variant="secondary" onClick={() => returnMut.mutate(selected)} disabled={returnMut.isPending}
                  title={tx("Empty quantities return the whole sale")}>
                  {returnMut.isPending ? tx("Returning…") : tx("Return")}
                </Button>
              )}
              {selected.status === "COMPLETED" && selected.sale_type !== "RETURN" && selected.lines.every(l => !Number(l.returned_qty)) && (
                <Button variant="danger" onClick={() => voidMut.mutate(selected.id)} disabled={voidMut.isPending}>
                  {voidMut.isPending ? tx("Voiding…") : tx("Void Sale")}
                </Button>
              )}
              <Button variant="secondary" onClick={() => setSelected(null)}>{tx("Close")}</Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
