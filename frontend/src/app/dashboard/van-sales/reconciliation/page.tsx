"use client";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { vanSalesApi, RECON_STATUS_COLORS } from "@/lib/van_sales";
import { tx } from "@/lib/i18n/core";
import { RequirePermission } from "@/components/PermissionGuard";
import { apiClient } from "@/lib/api";

// a van's driver sees their own van's stock and closes their day without a sales right (the API limits them to their own van); supervisors and logistics load vans and approve day ends
export default function ReconciliationPage() {
  return <RequirePermission permission="sales.view|self.van_driver|field.supervise|logistics.edit"><ReconciliationPageScreen /></RequirePermission>;
}

function ReconciliationPageScreen() {
  const qc = useQueryClient();
  const today = new Date().toISOString().split("T")[0];
  const [selectedVanId, setSelectedVanId] = useState("");

  const { data: vans = [] } = useQuery({ queryKey: ["vans"], queryFn: () => vanSalesApi.listVans() });
  const { data: recons = [], refetch } = useQuery({
    queryKey: ["recons", selectedVanId],
    queryFn: () => vanSalesApi.listReconciliations(selectedVanId),
    enabled: !!selectedVanId,
  });

  // day end (owner 2026-12-07): the driver counts what is left on the van and the cash; sold = loaded - remaining
  const { data: stock = [] } = useQuery({ queryKey: ["van-stock", selectedVanId], queryFn: () => vanSalesApi.getStock(selectedVanId), enabled: !!selectedVanId });
  const { data: names = [] } = useQuery({
    queryKey: ["van-stock-names", selectedVanId], enabled: !!selectedVanId,
    queryFn: () => apiClient.get<{ id: string; label: string }[]>(`/api/v1/van-sales/vans/${selectedVanId}/pick/product`, { params: { limit: 50 } }).then((r) => r.data),
  });
  const book: Record<string, number> = {};
  for (const r of stock) book[r.item_id] = (book[r.item_id] ?? 0) + Number(r.quantity);
  const [counted, setCounted] = useState<Record<string, string>>({});
  const [cash, setCash] = useState("");
  const [err, setErr] = useState("");
  const submitMut = useMutation({
    mutationFn: () => vanSalesApi.createReconciliation(selectedVanId, {
      route_date: today, notes: "End of day reconciliation",
      closing_stock: Object.fromEntries(Object.keys(book).map((k) => [k, counted[k] === undefined || counted[k] === "" ? book[k] : Number(counted[k])])),
      ...(cash !== "" ? { cash_counted: Number(cash) } : {}),
    }),
    onSuccess: () => { setErr(""); refetch(); },
    onError: (e: any) => setErr(String(e?.response?.data?.detail ?? e?.message ?? e)),
  });

  const approveMut = useMutation({
    mutationFn: (id: string) => vanSalesApi.approveReconciliation(id),
    onSuccess: () => { setErr(""); refetch(); },
    onError: (e: any) => setErr(String(e?.response?.data?.detail ?? e?.message ?? e)),
  });

  const todayRecon = recons.find((r) => r.route_date === today);

  return (
    <div className="p-6 space-y-5 text-slate-200">
      <div>
        <h1 className="text-xl font-bold text-white">{tx("Daily Reconciliation")}</h1>
        <p className="text-slate-500 text-sm mt-0.5">{tx("End-of-day stock and payment close-out")}</p>
      </div>

      <div>
        <label className="text-xs text-slate-400 mb-1 block">{tx("Select Van")}</label>
        <select value={selectedVanId} onChange={(e) => setSelectedVanId(e.target.value)}
          className="bg-[#0d1829] border border-white/[0.08] rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-indigo-500 w-64">
          <option value="">{tx("Select van…")}</option>
          {vans.map((v) => <option key={v.id} value={v.id}>{v.van_code} — {v.plate_number ?? tx("no plate")}</option>)}
        </select>
      </div>

      {selectedVanId && (
        <>
          {/* Today's reconciliation */}
          <div className="glow-card p-5">
            <div className="flex items-center justify-between mb-4">
              <h2 className="text-sm font-semibold text-white">{tx("Today —")} {today}</h2>
              {!todayRecon && (
                <button onClick={() => submitMut.mutate()} disabled={submitMut.isPending}
                  className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium disabled:opacity-50">
                  {submitMut.isPending ? tx("Submitting…") : tx("Submit Close-Out")}
                </button>
              )}
              {todayRecon && todayRecon.status === "SUBMITTED" && (
                <button onClick={() => approveMut.mutate(todayRecon.id)} disabled={approveMut.isPending}
                  className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium disabled:opacity-50">
                  {approveMut.isPending ? tx("Approving…") : tx("Approve")}
                </button>
              )}
            </div>

            {todayRecon ? (
              <div className="space-y-3">
                <div className="flex items-center gap-2 mb-2">
                  <span className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${RECON_STATUS_COLORS[todayRecon.status]}`}>{todayRecon.status}</span>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  {[
                    { label: tx("Total Sales"), value: todayRecon.total_sales, color: "text-emerald-400" },
                    { label: tx("Cash"), value: todayRecon.total_cash, color: "text-white" },
                    { label: tx("M-Pesa"), value: todayRecon.total_mpesa, color: "text-blue-400" },
                    { label: tx("Returns"), value: todayRecon.total_returns, color: "text-red-400" },
                    { label: tx("Credit"), value: todayRecon.total_credit, color: "text-white" },
                    { label: tx("Cash due"), value: todayRecon.cash_due, color: "text-white" },
                    ...(todayRecon.cash_counted != null ? [{ label: tx("Cash counted"), value: todayRecon.cash_counted, color: "text-white" },
                      { label: tx("Cash difference"), value: todayRecon.cash_variance, color: Number(todayRecon.cash_variance) < 0 ? "text-red-400" : "text-emerald-400" }] : []),
                  ].map((c) => (
                    <div key={c.label} className="rounded-lg bg-white/[0.03] p-3">
                      <p className="text-[10px] text-slate-500 mb-1">{c.label}</p>
                      <p className={`text-lg font-bold ${c.color}`}>KES {((c.value ?? 0) as number).toLocaleString()}</p>
                    </div>
                  ))}
                </div>
                {Object.keys(todayRecon.discrepancy ?? {}).length > 0 && (
                  <p className="text-xs text-red-400">{tx("Missing stock:")} {Object.entries(todayRecon.discrepancy ?? {}).map(([k, q]) => `${names.find((n) => n.id === k)?.label ?? k.slice(0, 8)} ${q}`).join(", ")}</p>)}
                {todayRecon.journal_entry_id && <p className="text-xs text-slate-400">{tx("Posted to accounting; remaining stock returned to the warehouse.")}</p>}
              </div>
            ) : (
              <div className="space-y-3">
                <p className="text-slate-500 text-sm">{tx("Count what is left on the van and the cash, then submit.")}</p>
                <table className="text-sm">
                  <thead><tr className="text-left text-slate-500 text-xs"><th className="pr-4">{tx("Product")}</th><th className="pr-4">{tx("On the books")}</th><th>{tx("Counted")}</th></tr></thead>
                  <tbody>
                    {Object.entries(book).map(([k, q]) => {
                      const name = names.find((n) => n.id === k)?.label ?? k.slice(0, 8);
                      return (
                        <tr key={k}><td className="pr-4">{name}</td><td className="pr-4">{q}</td>
                          <td><input type="number" min={0} step="any" aria-label={`${tx("Counted")} ${name}`} value={counted[k] ?? String(q)}
                            onChange={(e) => setCounted({ ...counted, [k]: e.target.value })}
                            className="bg-[#0d1829] border border-white/[0.08] rounded px-2 py-1 w-24 text-white" /></td></tr>);
                    })}
                  </tbody>
                </table>
                <label className="text-xs text-slate-400 block">{tx("Cash counted (KES)")}
                  <input type="number" min={0} step="any" value={cash} onChange={(e) => setCash(e.target.value)}
                    className="ml-2 bg-[#0d1829] border border-white/[0.08] rounded px-2 py-1 w-32 text-white" /></label>
              </div>
            )}
            {err && <p role="alert" className="text-xs text-red-400 mt-2">{err}</p>}
          </div>

          {/* History */}
          <div className="glow-card p-5">
            <h2 className="text-sm font-semibold text-white mb-4">{tx("History")}</h2>
            <div className="space-y-2">
              {recons.map((r) => (
                <div key={r.id} className="flex items-center justify-between p-3 rounded-lg bg-white/[0.025]">
                  <div>
                    <p className="text-sm text-white">{r.route_date}</p>
                    <p className="text-xs text-slate-500">{tx("Sales: KES")} {(r.total_sales ?? 0).toLocaleString()} {tx("· Cash: KES")} {(r.total_cash ?? 0).toLocaleString()}</p>
                  </div>
                  <span className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${RECON_STATUS_COLORS[r.status]}`}>{r.status}</span>
                </div>
              ))}
              {recons.length === 0 && <p className="text-slate-600 text-sm text-center py-4">{tx("No reconciliation history")}</p>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
