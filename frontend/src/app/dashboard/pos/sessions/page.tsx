"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { posApi, POSReport, POSSessionStatus, fmtKES } from "@/lib/pos";
import { tx } from "@/lib/i18n/core";
import { useAuth } from "@/context/AuthContext";
import { Button } from "@/components/ui/Button";

function fmtDate(d: string | null) {
  if (!d) return "—";
  return new Date(d).toLocaleString("en-KE", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function StatusBadge({ s }: { s: POSSessionStatus }) {
  return s === "OPEN"
    ? <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-green-100 text-green-700">OPEN</span>
    : <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-gray-100 text-gray-600">CLOSED</span>;
}

// M56.S02.T002: X/Z cash-up reports; a variance over the limit waits for a second person's approval
function ReportCard({ r, canApprove }: { r: POSReport; canApprove: boolean }) {
  const qc = useQueryClient();
  const approve = useMutation({
    mutationFn: () => posApi.approveCashup(r.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["pos-reports"] }),
  });
  const t = r.totals;
  return (
    <div className="border rounded-lg p-3 text-sm space-y-2">
      <div className="flex items-center gap-2">
        <span className="font-mono font-semibold">{r.report_no}</span>
        <span className="text-xs px-2 py-0.5 rounded-full bg-gray-100">{r.kind === "X" ? tx("X report") : tx("Z report")}</span>
        <span className={`text-xs px-2 py-0.5 rounded-full ${r.status === "PENDING_APPROVAL" ? "bg-amber-100 text-amber-700" : "bg-green-100 text-green-700"}`}>
          {r.status === "PENDING_APPROVAL" ? tx("Waiting for approval") : r.status === "APPROVED" ? tx("Approved") : tx("Final")}
        </span>
        {r.variance !== null && <span className="text-xs text-gray-500">{tx("Variance")} {fmtKES(Number(r.variance))}</span>}
        {canApprove && r.status === "PENDING_APPROVAL" && (
          <Button className="ml-auto" onClick={() => approve.mutate()} disabled={approve.isPending}>{tx("Approve cash-up")}</Button>
        )}
      </div>
      <div className="text-xs text-gray-600">
        {tx("Sales")} {t.sales_count} · {tx("Returns")} {t.returns_count} · {tx("Voids")} {t.voids_count} · {tx("Discounts")} {fmtKES(Number(t.discounts))} · {tx("VAT")} {fmtKES(Number(t.vat))}
        {" "}· {tx("Cash drops")} {fmtKES(Number(t.drops))} · {tx("Paid-outs")} {fmtKES(Number(t.payouts))}
      </div>
      <table className="w-full text-xs">
        <thead><tr className="text-gray-500">{[tx("Tender"), tx("Sales"), tx("Returns"), tx("Expected"), tx("Counted"), tx("Variance")].map(h => <th key={h} className="text-left">{h}</th>)}</tr></thead>
        <tbody>
          {(["CASH", "MPESA", "CARD"] as const).map(m => (
            <tr key={m}>
              <td>{m}</td><td>{fmtKES(Number(t.tenders[m].sales))}</td><td>{fmtKES(Number(t.tenders[m].refunds))}</td>
              <td>{fmtKES(Number(t.tenders[m].expected))}</td>
              <td>{t.tenders[m].counted != null ? fmtKES(Number(t.tenders[m].counted)) : "—"}</td>
              <td>{t.tenders[m].variance != null ? fmtKES(Number(t.tenders[m].variance)) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {approve.isError && <p className="text-xs text-red-600">{(approve.error as Error).message}</p>}
    </div>
  );
}

function SessionReports({ id, open, canApprove }: { id: string; open: boolean; canApprove: boolean }) {
  const qc = useQueryClient();
  const { data: reports = [], error } = useQuery({ queryKey: ["pos-reports", id], queryFn: () => posApi.sessionReports(id) });
  const x = useMutation({ mutationFn: () => posApi.xReport(id), onSuccess: () => qc.invalidateQueries({ queryKey: ["pos-reports"] }) });
  return (
    <div className="space-y-2">
      {open && canApprove && <Button variant="secondary" onClick={() => x.mutate()} disabled={x.isPending}>{tx("Take X report")}</Button>}
      {error && <p className="text-xs text-red-600">{(error as Error).message}</p>}
      {x.isError && <p className="text-xs text-red-600">{(x.error as Error).message}</p>}
      {reports.length === 0 && !error && <p className="text-xs text-gray-400">{tx("No cash-up reports yet.")}</p>}
      {reports.map(r => <ReportCard key={r.id} r={r} canApprove={canApprove} />)}
    </div>
  );
}

export default function POSSessionsPage() {
  const { hasPermission } = useAuth();
  const canApprove = hasPermission("pos.cashup_approve");
  const [selected, setSelected] = useState<string | null>(null);
  const { data: pending = [] } = useQuery({
    queryKey: ["pos-reports", "pending"], queryFn: () => posApi.pendingCashups(), enabled: canApprove,
  });
  const { data: sessions = [], isLoading } = useQuery({
    queryKey: ["pos-sessions"],
    queryFn: () => posApi.listSessions(),
  });

  const open   = sessions.filter(s => s.status === "OPEN").length;
  const closed = sessions.filter(s => s.status === "CLOSED").length;

  return (
    <div className="p-6 space-y-6 max-w-7xl mx-auto">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("POS Sessions")}</h1>
        <p className="text-sm text-gray-500">{tx("Register open/close history")}</p>
      </div>

      <div className="grid grid-cols-3 gap-4">
        <div className="bg-white rounded-xl border p-4">
          <div className="text-xs text-gray-500 font-medium">{tx("Total Sessions")}</div>
          <div className="text-2xl font-bold text-gray-900">{sessions.length}</div>
        </div>
        <div className="bg-white rounded-xl border p-4">
          <div className="text-xs text-gray-500 font-medium">{tx("Open")}</div>
          <div className="text-2xl font-bold text-green-600">{open}</div>
        </div>
        <div className="bg-white rounded-xl border p-4">
          <div className="text-xs text-gray-500 font-medium">{tx("Closed")}</div>
          <div className="text-2xl font-bold text-gray-600">{closed}</div>
        </div>
      </div>

      {canApprove && pending.length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl p-4 space-y-2">
          <h2 className="font-semibold text-amber-800">{tx("Cash-ups waiting for approval")}</h2>
          {pending.map(r => <ReportCard key={r.id} r={r} canApprove />)}
        </div>
      )}

      <div className="bg-white rounded-xl border shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-8 text-center text-gray-400">{tx("Loading sessions…")}</div>
        ) : sessions.length === 0 ? (
          <div className="p-8 text-center text-gray-400">{tx("No sessions recorded.")}</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 border-b">
                <tr>
                  {[tx("Session #"), tx("Register"), tx("Cashier"), tx("Status"), tx("Opening Float"), tx("Total Sales"), tx("Transactions"), tx("Opened"), tx("Closed")].map(h => (
                    <th key={h} className="px-4 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {sessions.map(s => (
                  <tr key={s.id} onClick={() => setSelected(selected === s.id ? null : s.id)}
                    className={`cursor-pointer hover:bg-gray-50 ${selected === s.id ? "bg-blue-50" : ""}`}>
                    <td className="px-4 py-3 font-mono font-medium text-gray-900">{s.session_no}</td>
                    <td className="px-4 py-3 text-gray-700">{s.register_id}</td>
                    <td className="px-4 py-3 text-gray-700">{s.cashier_name ?? "—"}</td>
                    <td className="px-4 py-3"><StatusBadge s={s.status} /></td>
                    <td className="px-4 py-3">{fmtKES(s.opening_float)}</td>
                    <td className="px-4 py-3 font-semibold">{fmtKES(s.total_sales)}</td>
                    <td className="px-4 py-3">{s.total_transactions}</td>
                    <td className="px-4 py-3 text-xs text-gray-500">{fmtDate(s.opened_at)}</td>
                    <td className="px-4 py-3 text-xs text-gray-500">{fmtDate(s.closed_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {selected && (
        <div className="bg-white rounded-xl border shadow-sm p-4">
          <SessionReports id={selected} open={sessions.find(s => s.id === selected)?.status === "OPEN"} canApprove={canApprove} />
        </div>
      )}
    </div>
  );
}
