"use client";
// M60 G7b: where the ERP and FormuLab disagree: feed lag, formula drift, price proposal and crosswalk conflicts. Report and alarm only;
// nothing is changed automatically. "Run now" re-checks at once (the worker also runs it every few minutes).
import { useCallback, useEffect, useState } from "react";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { ChainNav } from "@/components/formulab/ChainNav";
import { chainApi, errText, Finding } from "@/lib/formulabChain";
import { tx } from "@/lib/i18n/core";

const KINDS: Record<string, () => string> = {
  feed_lag: () => tx("FormuLab is behind on the change feed"),
  formula_drift: () => tx("Recipe differs from the FormuLab release"),
  price_proposal_conflict: () => tx("Price proposal conflicts with the ERP price"),
  crosswalk_conflict: () => tx("Crosswalk conflict"),
};

function Dashboard() {
  const [status, setStatus] = useState("open");
  const [rows, setRows] = useState<Finding[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => { chainApi.findings(status).then(setRows).catch((e) => setErr(errText(e))); }, [status]);
  useEffect(() => { load(); }, [load]);

  const run = async () => {
    setBusy(true);
    try { const r = await chainApi.runReconciliation(); setErr(null); setMsg(tx("Check done: {open} open, {n} new alarms, {c} cleared.", { open: String(r.open), n: String(r.new_alarms), c: String(r.cleared) })); load(); }
    catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const ack = async (f: Finding) => {
    try { await chainApi.acknowledge(f.id); setErr(null); setMsg(tx("Finding acknowledged.")); load(); } catch (e) { setErr(errText(e)); }
  };
  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-4 text-sm">
      <ChainNav />
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{tx("FormuLab reconciliation")}</h1>
          <p className="text-gray-500 mt-1">{tx("The ERP wins prices, suppliers and stock; FormuLab wins formula content. A mismatch is reported and alarmed once; it is never fixed automatically.")}</p>
        </div>
        <PermissionGuard permission="integrations.edit"><button onClick={run} disabled={busy} className="bg-indigo-700 text-white rounded px-4 py-2 disabled:opacity-50">{busy ? tx("Checking…") : tx("Run check now")}</button></PermissionGuard>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}
      {err && <p role="alert" className="text-red-700">{err}</p>}
      <div><label htmlFor="rc-status" className="text-xs font-medium text-gray-600">{tx("Show")}</label>
        <select id="rc-status" className="ml-2 border rounded px-2 py-1.5" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="open">{tx("Open")}</option><option value="acknowledged">{tx("Acknowledged")}</option><option value="cleared">{tx("Cleared")}</option><option value="all">{tx("All")}</option></select></div>
      {rows && rows.length === 0 && <p className="text-gray-500" data-testid="no-findings">{tx("No findings: the ERP and FormuLab agree.")}</p>}
      {rows && rows.length > 0 && (
        <div className="bg-white rounded-xl border overflow-x-auto"><table className="w-full" data-testid="findings">
          <thead className="bg-gray-50 text-xs uppercase text-gray-500"><tr>{[tx("Finding"), tx("Record"), tx("Rule"), tx("First seen"), tx("Status"), ""].map((h, i) => <th key={i} className="px-3 py-2 text-left font-medium">{h}</th>)}</tr></thead>
          <tbody className="divide-y">{rows.map((f) => (
            <tr key={f.id}><td className="px-3 py-2">{(KINDS[f.kind] ?? (() => f.kind))()}</td>
              <td className="px-3 py-2 font-mono text-xs break-all">{f.record_type} {f.record_id.slice(0, 8)}</td>
              <td className="px-3 py-2">{String(f.detail.rule ?? "")}</td><td className="px-3 py-2">{new Date(f.first_seen_at).toLocaleString()}</td>
              <td className="px-3 py-2"><span className={`px-2 rounded text-xs ${f.status === "open" ? "bg-red-100 text-red-800" : "bg-gray-100 text-gray-700"}`}>{f.status === "open" ? tx("Open") : f.status === "acknowledged" ? tx("Acknowledged") : tx("Cleared")}</span></td>
              <td className="px-3 py-2">{f.status === "open" && <PermissionGuard permission="integrations.edit"><button onClick={() => ack(f)} className="border border-indigo-700 text-indigo-700 rounded px-3 py-1">{tx("Acknowledge")}</button></PermissionGuard>}</td></tr>))}</tbody></table></div>
      )}
    </div>
  );
}

export default function ReconciliationPage() {
  return <RequirePermission permission="integrations.view"><Dashboard /></RequirePermission>;
}
