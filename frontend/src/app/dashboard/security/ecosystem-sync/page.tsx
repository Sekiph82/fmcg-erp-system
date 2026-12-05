"use client";
// M57.S03.T009 staff UI: FormuLab/PackLab sync health (feed lag per service account, client versions, dead letters) and the
// specialists' pending proposals (supplier price, BOM draft, crosswalk) with four-eyes decisions (the proposer never decides).
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import { RequirePermission } from "@/components/PermissionGuard";
import { useAuth } from "@/context/AuthContext";
import { tx, lx, txApi } from "@/lib/i18n/core";

type Account = { id: string; name: string; app: string; client_id: string; is_active: boolean; last_seen_at: string | null;
  client_version: string | null; last_feed_sequence: number | null; last_feed_at: string | null; lag: number | null };
type Device = { id: string; name: string; app: string; username: string | null; last_seen_at: string | null; client_version: string | null };
type DeadLetter = { command_id: string; type: string; received_at: string; error: string | null };
type Health = { head_sequence: number; unnumbered_events: number; accounts: Account[];
  devices: Device[]; commands_7d: Record<string, number>; dead_letters: DeadLetter[]; pending_proposals: number };
type Proposal = { command_id: string; type: string; payload: Record<string, unknown>; issued_by_subject: string; issued_by_name?: string | null; received_at: string | null };

const APPS: Record<string, string> = { formulab: "FormuLab", packlab: "PackLab" };   // product names, not translated
const when = (v: string | null) => (v ? new Date(v).toLocaleString() : "—");
const err = (e: unknown) => {
  const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  if (typeof d === "string") return txApi(d);
  const m = (d as { message?: string } | undefined)?.message;
  return m ? txApi(m) : tx("Something went wrong.");
};
const TYPES: Record<string, string> = lx(() => ({
  "supplier_price.propose": tx("Supplier price"), "bom.propose_draft": tx("BOM draft"), "crosswalk.link": tx("Crosswalk"),
}));

function summary(p: Proposal): string {
  const x = p.payload as Record<string, unknown>;
  if (p.type === "crosswalk.link") {
    const erp = (x.erp ?? {}) as Record<string, string>;
    return `${x.entity}: ${erp.code ?? "?"} ↔ ${x.system}:${x.external_id}`;
  }
  if (p.type === "supplier_price.propose") {
    const price = (x.price ?? {}) as Record<string, string>;
    const per = (x.per ?? {}) as Record<string, string>;
    return `${price.amount ?? "?"} ${price.currency ?? ""} / ${per.value ?? ""} ${per.unit ?? ""}${x.effective_from ? ` @ ${x.effective_from}` : ""}`;
  }
  return JSON.stringify(x).slice(0, 140);
}

function SyncHealth() {
  const { hasPermission } = useAuth();
  const canSeeProposals = hasPermission("products.view");   // GET /ecosystem-proposals needs products.view
  const canSeeHealth = hasPermission("users.view");          // sync health is for administrators; deciders only need the proposals
  const [h, setH] = useState<Health | null>(null);
  const [props, setProps] = useState<Proposal[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const load = useCallback(() => {
    if (canSeeHealth) apiClient.get("/api/v1/identity/sync-health").then((r) => setH(r.data)).catch((e) => setMsg(err(e)));
    if (canSeeProposals) apiClient.get("/api/v1/ecosystem-proposals", { params: { status: "pending" } }).then((r) => setProps(r.data)).catch(() => setProps([]));
  }, [canSeeProposals, canSeeHealth]);
  useEffect(() => { load(); }, [load]);
  const decide = (p: Proposal, approve: boolean) =>
    apiClient.post(`/api/v1/ecosystem-proposals/${p.command_id}/decide`, { approve, note: notes[p.command_id] ?? "" })
      .then(() => { setMsg(approve ? tx("Proposal approved.") : tx("Proposal rejected.")); load(); })
      .catch((e) => setMsg(err(e)));

  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-5 text-sm">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("FormuLab and PackLab sync health")}</h1>
        <p className="text-gray-500 mt-1">{tx("How far each specialist server has read the change feed, which client versions connect, commands that failed, and proposals waiting for an ERP decision.")}{" "}
          <Link className="underline" href="/dashboard/security/ecosystem-access">{tx("Service accounts and desktops")}</Link></p>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}

      {h && (
        <section className="grid grid-cols-2 md:grid-cols-4 gap-3" data-testid="sync-kpis">
          <div className="bg-white rounded-xl border p-3"><p className="text-xs text-gray-500">{tx("Feed head (sequence)")}</p><p className="text-xl font-bold">{h.head_sequence}</p></div>
          <div className="bg-white rounded-xl border p-3"><p className="text-xs text-gray-500">{tx("Changes not yet numbered")}</p><p className="text-xl font-bold">{h.unnumbered_events}</p></div>
          <div className="bg-white rounded-xl border p-3"><p className="text-xs text-gray-500">{tx("Dead letters")}</p><p className={`text-xl font-bold ${h.dead_letters.length ? "text-red-700" : ""}`}>{h.dead_letters.length}</p></div>
          <div className="bg-white rounded-xl border p-3"><p className="text-xs text-gray-500">{tx("Pending proposals")}</p><p className="text-xl font-bold">{h.pending_proposals}</p></div>
        </section>
      )}

      <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="sync-accounts">
        <h2 className="font-semibold">{tx("Service accounts: feed position")}</h2>
        <div className="overflow-x-auto"><table className="text-xs w-full"><thead><tr className="text-left">
          <th>{tx("Name")}</th><th>{tx("App")}</th><th>{tx("Client version")}</th><th>{tx("Last seen")}</th><th>{tx("Last read sequence")}</th><th>{tx("Lag")}</th></tr></thead>
          <tbody>{(h?.accounts ?? []).map((a) => <tr key={a.id} className="border-t">
            <td className="py-1">{a.name}{!a.is_active && <span className="text-red-700"> ({tx("Disabled")})</span>}</td><td>{APPS[a.app] ?? a.app}</td>
            <td className="font-mono">{a.client_version ?? "—"}</td><td>{when(a.last_seen_at)}</td>
            <td>{a.last_feed_sequence ?? "—"} <span className="text-gray-500">{when(a.last_feed_at)}</span></td>
            <td className={a.lag && a.lag > 0 ? "text-amber-700 font-semibold" : ""}>{a.lag ?? "—"}</td></tr>)}</tbody></table></div>
      </section>

      <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="sync-devices">
        <h2 className="font-semibold">{tx("Desktops: client versions")}</h2>
        {(h?.devices ?? []).length === 0 && <p className="text-gray-500 text-xs">{tx("No desktop registered yet.")}</p>}
        <ul className="divide-y text-xs">{(h?.devices ?? []).map((d) => <li key={d.id} className="py-1 flex flex-wrap gap-2">
          <b>{d.name}</b><span>{APPS[d.app] ?? d.app}</span><span>{d.username ?? "—"}</span><span className="font-mono">{d.client_version ?? "—"}</span>
          <span className="text-gray-500">{tx("last seen {when}", { when: when(d.last_seen_at) })}</span></li>)}</ul>
      </section>

      <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="sync-dead-letters">
        <h2 className="font-semibold">{tx("Dead letters (commands that failed unexpectedly)")}</h2>
        {h && <p className="text-xs text-gray-500">{tx("Commands in the last 7 days")}: {Object.entries(h.commands_7d).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"}</p>}
        {(h?.dead_letters ?? []).length === 0 ? <p className="text-gray-500 text-xs">{tx("No dead letters.")}</p> :
          <ul className="divide-y text-xs">{h!.dead_letters.map((d) => <li key={d.command_id} className="py-1"><b>{d.type}</b> · {when(d.received_at)} · <span className="font-mono">{d.command_id}</span> {d.error && <span className="text-red-700">{d.error}</span>}</li>)}</ul>}
      </section>

      {canSeeProposals && <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="pending-proposals">
        <h2 data-testid="m52-products-view" className="font-semibold">{tx("Pending specialist proposals")}</h2>
        <p className="text-xs text-gray-500">{tx("A proposal changes nothing until a person with the right decides it; the person who proposed it cannot decide it.")}</p>
        {props.length === 0 && <p className="text-gray-500 text-xs">{tx("No proposal is waiting.")}</p>}
        <ul className="divide-y">{props.map((p) => <li key={p.command_id} className="py-2 space-y-1">
          <div className="flex flex-wrap gap-2 items-center"><b>{TYPES[p.type] ?? p.type}</b><span className="font-mono text-xs">{summary(p)}</span>
            <span className="text-xs text-gray-500">{tx("proposed by {who} at {when}", { who: p.issued_by_name || p.issued_by_subject, when: when(p.received_at) })}</span></div>
          <div className="flex flex-wrap gap-2 items-center">
            <input aria-label={tx("Decision note")} className="border rounded px-2 py-1 text-xs flex-1" placeholder={tx("Decision note (optional)")}
              value={notes[p.command_id] ?? ""} onChange={(e) => setNotes({ ...notes, [p.command_id]: e.target.value })} />
            <button className="bg-emerald-700 text-white rounded px-3 py-1 text-xs" onClick={() => decide(p, true)}>{tx("Approve")}</button>
            <button className="border border-red-700 text-red-700 rounded px-3 py-1 text-xs" onClick={() => decide(p, false)}>{tx("Reject")}</button>
          </div></li>)}</ul>
      </section>}
    </div>
  );
}

export default function EcosystemSyncPage() {
  // products.view: a buyer with procurement.create decides FormuLab price proposals here without user-administration rights
  return <RequirePermission permission="products.view"><SyncHealth /></RequirePermission>;
}
