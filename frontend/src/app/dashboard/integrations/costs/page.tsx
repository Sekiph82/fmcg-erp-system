"use client";
// Usage, API costs and sent-vs-acknowledged reconciliation per integration (M60 G1b).
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

interface UsageRow { connector: string; calls: number; runs: number; rows: number; bytes: number; errors: number }
interface CostRow { source: string; connector: string; currency: string; amount: string; basis: "actual" | "estimated" }
interface Unmetered { connector: string; label: string }
interface CostReport { days: number; by_source: CostRow[]; totals: Record<string, string>; unmetered: Unmetered[] }
interface ReconRow { connector: string; period_start: string; period_end: string; sent: number; acknowledged: number; difference: number; status: string }

const when = (v: string) => new Date(v).toLocaleString();
const kb = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`);
const get = async <T,>(path: string, days: number): Promise<T> => (await apiClient.get<T>(path, { params: { days } })).data;

export default function IntegrationCostsPage() {
  const qc = useQueryClient();
  const [days, setDays] = useState(30);
  const usage = useQuery({ queryKey: ["int-usage", days], queryFn: () => get<{ connectors: UsageRow[] }>("/api/v1/integrations/usage", days) });
  const costs = useQuery({ queryKey: ["int-costs", days], queryFn: () => get<CostReport>("/api/v1/integrations/costs", days) });
  const recon = useQuery({ queryKey: ["int-recon", days], queryFn: () => get<ReconRow[]>("/api/v1/integrations/reconciliation", days) });
  const run = useMutation({
    mutationFn: async () => (await apiClient.post("/api/v1/integrations/reconciliation/run", null, { params: { days: 1 } })).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["int-recon"] }),
  });
  const runErr = (run.error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  const failed = usage.isError || costs.isError || recon.isError;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-gray-900">{tx("Usage, costs and reconciliation")}</h2>
          <p className="text-xs text-gray-500">{tx("What each integration used, what it cost, and whether what we sent was acknowledged. Costs are never added across currencies.")}</p>
        </div>
        <label className="text-xs text-gray-600">
          {tx("Period")}{" "}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="border rounded px-2 py-1 text-sm">
            <option value={7}>{tx("Last 7 days")}</option>
            <option value={30}>{tx("Last 30 days")}</option>
            <option value={90}>{tx("Last 90 days")}</option>
          </select>
        </label>
      </div>
      {failed && <p role="alert" className="text-sm rounded px-3 py-2 bg-red-50 text-red-700">{tx("Could not load usage, costs or reconciliation.")}</p>}

      <section className="bg-white border rounded-xl p-4 space-y-2" aria-label={tx("Costs")}>
        <h3 className="font-semibold text-sm text-gray-900">{tx("API costs")}</h3>
        <div className="flex flex-wrap gap-2">
          {Object.entries(costs.data?.totals ?? {}).map(([cur, amt]) => (
            <span key={cur} className="text-sm rounded-full bg-blue-50 text-blue-800 px-3 py-1">{cur} {amt}</span>
          ))}
          {costs.data && Object.keys(costs.data.totals).length === 0 && <span className="text-sm text-gray-500">{tx("No costs recorded in this period.")}</span>}
        </div>
        {(costs.data?.by_source ?? []).length > 0 && (
          <table className="w-full text-xs">
            <thead><tr className="text-left text-gray-500"><th className="py-1">{tx("Source")}</th><th>{tx("Connector")}</th><th>{tx("Basis")}</th><th>{tx("Currency")}</th><th className="text-right">{tx("Amount")}</th></tr></thead>
            <tbody>
              {(costs.data?.by_source ?? []).map((r) => (
                <tr key={`${r.source}-${r.connector}-${r.currency}-${r.basis}`} className="border-t">
                  <td className="py-1">{r.source}</td><td>{r.connector}</td>
                  <td>{r.basis === "estimated" ? tx("ERP estimate") : tx("Provider figure")}</td>
                  <td>{r.currency}</td><td className="text-right tabular-nums">{r.amount}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {(costs.data?.unmetered ?? []).length > 0 && (
          <div className="text-xs text-gray-600">
            <p className="font-medium text-gray-700">{tx("Not metered")}</p>
            <p>{tx("The ERP records no cost for these connectors: they may be free or billed outside the ERP, so the totals above do not include them.")}</p>
            <p className="mt-1">{(costs.data?.unmetered ?? []).map((u) => u.label).join(", ")}</p>
          </div>
        )}
      </section>

      <section className="bg-white border rounded-xl p-4 space-y-2" aria-label={tx("Usage")}>
        <h3 className="font-semibold text-sm text-gray-900">{tx("Usage")}</h3>
        {(usage.data?.connectors ?? []).length === 0 ? <p className="text-sm text-gray-500">{tx("No usage recorded in this period.")}</p> : (
          <table className="w-full text-xs">
            <thead><tr className="text-left text-gray-500"><th className="py-1">{tx("Connector")}</th><th className="text-right">{tx("Runs")}</th><th className="text-right">{tx("Calls")}</th><th className="text-right">{tx("Rows")}</th><th className="text-right">{tx("Data")}</th><th className="text-right">{tx("Errors")}</th></tr></thead>
            <tbody>
              {(usage.data?.connectors ?? []).map((r) => (
                <tr key={r.connector} className="border-t">
                  <td className="py-1">{r.connector}</td><td className="text-right tabular-nums">{r.runs}</td><td className="text-right tabular-nums">{r.calls}</td><td className="text-right tabular-nums">{r.rows}</td>
                  <td className="text-right tabular-nums">{kb(r.bytes)}</td><td className={`text-right tabular-nums ${r.errors ? "text-red-700" : ""}`}>{r.errors}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="bg-white border rounded-xl p-4 space-y-2" aria-label={tx("Reconciliation")}>
        <div className="flex items-center justify-between gap-2">
          <h3 className="font-semibold text-sm text-gray-900">{tx("Sent vs acknowledged")}</h3>
          <button onClick={() => run.mutate()} disabled={run.isPending} className="text-xs rounded bg-blue-600 text-white px-3 py-1.5 disabled:opacity-50">
            {run.isPending ? tx("Checking…") : tx("Check now")}
          </button>
        </div>
        {typeof runErr === "string" && <p className="text-xs text-red-700">{runErr}</p>}
        {(recon.data ?? []).length === 0 ? <p className="text-sm text-gray-500">{tx("No reconciliation has been run in this period.")}</p> : (
          <table className="w-full text-xs">
            <thead><tr className="text-left text-gray-500"><th className="py-1">{tx("Connector")}</th><th>{tx("Period")}</th><th className="text-right">{tx("Sent")}</th><th className="text-right">{tx("Acknowledged")}</th><th className="text-right">{tx("Difference")}</th><th>{tx("Status")}</th></tr></thead>
            <tbody>
              {(recon.data ?? []).map((r, i) => (
                <tr key={`${r.connector}-${r.period_end}-${i}`} className="border-t">
                  <td className="py-1">{r.connector}</td><td>{when(r.period_start)} – {when(r.period_end)}</td>
                  <td className="text-right tabular-nums">{r.sent}</td><td className="text-right tabular-nums">{r.acknowledged}</td><td className="text-right tabular-nums">{r.difference}</td>
                  <td><span className={`rounded-full px-2 py-0.5 ${r.status === "MATCHED" ? "bg-emerald-100 text-emerald-800" : "bg-red-100 text-red-700"}`}>{r.status === "MATCHED" ? tx("Matched") : tx("Mismatch")}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
