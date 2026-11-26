"use client";
// M52.S01.T004 reliability console: dead letters, safe replay and unknown-outcome reconciliation.
// Local-simulated and real provider traffic are shown as different badges; replay needs integrations.edit (server-enforced).
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

type DL = { id: string; source: string; kind: string; status: string; provider: string | null; mode: string; simulated: boolean;
  reference_type: string | null; reference_id: string | null; correlation_id: string | null; error_code: string | null;
  error_message: string | null; attempts: number; replay_count: number; last_failed_at: string | null; resolved_by: string | null;
  resolution_note: string | null; can_replay: boolean; payload?: unknown; events?: { action: string; actor: string | null; detail: string | null; at: string }[] };
type Sum = { egress_mode: string; mode_label: string; counts: { status: string; mode: string; count: number }[] };
const err = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail; return typeof d === "string" ? d : tx("Something went wrong."); };
const STATUSES = ["", "OPEN", "NEEDS_RECONCILIATION", "REPLAYING", "REPLAYED", "RECONCILED_DELIVERED", "DISCARDED"];

export default function ReliabilityPage() {
  const [items, setItems] = useState<DL[] | null>(null);
  const [sum, setSum] = useState<Sum | null>(null);
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<DL | null>(null);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    apiClient.get("/api/v1/reliability/dead-letters", { params: status ? { status } : {} }).then((r) => setItems(r.data.items)).catch((e) => setMsg(err(e)));
    apiClient.get("/api/v1/reliability/summary").then((r) => setSum(r.data)).catch(() => undefined);
  }, [status]);
  useEffect(() => { load(); }, [load]);
  const show = (id: string) => apiClient.get(`/api/v1/reliability/dead-letters/${id}`).then((r) => { setOpen(r.data); setNote(""); }).catch((e) => setMsg(err(e)));
  const act = async (path: string, body?: object) => {
    if (!open) return;
    setBusy(true);
    try { await apiClient.post(`/api/v1/reliability/dead-letters/${open.id}/${path}`, body); setMsg(tx("Done.")); await show(open.id); load(); }
    catch (e) { setMsg(err(e)); } finally { setBusy(false); }
  };
  const badge = (d: DL) => d.simulated
    ? <span className="px-2 py-0.5 rounded text-xs bg-amber-100 text-amber-800">{tx("Local simulated")}</span>
    : <span className="px-2 py-0.5 rounded text-xs bg-emerald-100 text-emerald-800">{tx("Real provider")}</span>;
  return (
    <div className="max-w-6xl mx-auto py-8 px-4 space-y-4">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("Reliability console")}</h1>
        <p className="text-sm text-gray-500 mt-1">{tx("Failed and unknown-outcome work from connectors and background jobs. Replay runs once; an unknown outcome is never re-sent until a person confirms what the provider received.")}</p>
        {sum && <p className="text-xs text-gray-600 mt-1">{tx("Provider traffic mode: {mode}", { mode: sum.mode_label === "REAL" ? tx("Real provider") : sum.mode_label === "OFF" ? tx("Off") : tx("Local simulated") })}</p>}
      </div>
      {msg && <p className="text-sm text-indigo-700" role="status">{msg}</p>}
      <label className="text-xs text-gray-600">{tx("Status")}{" "}
        <select className="border rounded px-2 py-1 text-xs" value={status} onChange={(e) => setStatus(e.target.value)}>
          {STATUSES.map((s) => <option key={s} value={s}>{s || tx("All")}</option>)}
        </select>
      </label>
      <div className="grid md:grid-cols-2 gap-4">
        <div className="bg-white rounded-2xl border border-gray-200 divide-y">
          {!items && <p className="p-4 text-sm">{tx("Loading…")}</p>}
          {items?.length === 0 && <p className="p-4 text-sm text-gray-500">{tx("Nothing here: no failed or unknown work.")}</p>}
          {items?.map((d) => (
            <button key={d.id} onClick={() => show(d.id)} className={`w-full text-left p-3 text-sm hover:bg-gray-50 ${open?.id === d.id ? "bg-indigo-50" : ""}`}>
              <div className="flex items-center gap-2"><b>{d.source}</b> {badge(d)}
                <span className="text-xs text-gray-500">{d.status}{d.kind === "UNKNOWN_OUTCOME" ? ` · ${tx("Unknown outcome")}` : ""}</span></div>
              <div className="text-xs text-gray-600 truncate">{d.error_message ?? ""}</div>
              <div className="text-xs text-gray-400">{tx("Attempts: {n}", { n: d.attempts })} · {d.last_failed_at?.slice(0, 19).replace("T", " ")}</div>
            </button>
          ))}
        </div>
        <div className="bg-white rounded-2xl border border-gray-200 p-4 text-sm space-y-3">
          {!open && <p className="text-gray-500">{tx("Select an item to inspect it.")}</p>}
          {open && (<>
            <div className="flex items-center gap-2"><b>{open.source}</b> {badge(open)} <span className="text-xs">{open.status}</span></div>
            <dl className="text-xs grid grid-cols-[8rem_1fr] gap-1">
              <dt>{tx("Correlation id")}</dt><dd className="font-mono break-all">{open.correlation_id ?? "—"}</dd>
              <dt>{tx("Reference")}</dt><dd className="font-mono break-all">{open.reference_type ?? ""} {open.reference_id ?? ""}</dd>
              <dt>{tx("Error")}</dt><dd>{open.error_code} {open.error_message}</dd>
              <dt>{tx("Replays")}</dt><dd>{open.replay_count}</dd>
              {open.resolution_note && (<><dt>{tx("Resolution note")}</dt><dd>{open.resolution_note}</dd></>)}
            </dl>
            <details><summary className="text-xs cursor-pointer">{tx("Payload (redacted)")}</summary>
              <pre className="text-xs bg-gray-50 p-2 rounded overflow-auto max-h-40">{JSON.stringify(open.payload ?? {}, null, 1)}</pre></details>
            <ol className="text-xs space-y-1">{open.events?.map((e, i) => <li key={i}>{e.at.slice(0, 19).replace("T", " ")} · {e.action}{e.actor ? ` · ${e.actor}` : ""}{e.detail ? ` — ${e.detail}` : ""}</li>)}</ol>
            {open.status === "NEEDS_RECONCILIATION" && <p className="text-xs text-amber-700">{tx("The outcome is unknown: check at the provider whether it arrived, then record what you found.")}</p>}
            <input className="border rounded px-2 py-1 text-xs w-full" placeholder={tx("Note (what you checked / why)")} value={note} onChange={(e) => setNote(e.target.value)} />
            <div className="flex flex-wrap gap-2">
              {open.status === "OPEN" && open.can_replay && <button disabled={busy} className="px-3 py-1 rounded bg-indigo-600 text-white text-xs" onClick={() => act("replay")}>{tx("Replay once")}</button>}
              {open.status === "NEEDS_RECONCILIATION" && <>
                <button disabled={busy || note.length < 3} className="px-3 py-1 rounded bg-emerald-600 text-white text-xs" onClick={() => act("reconcile", { delivered: true, note })}>{tx("It was delivered")}</button>
                <button disabled={busy || note.length < 3} className="px-3 py-1 rounded bg-amber-600 text-white text-xs" onClick={() => act("reconcile", { delivered: false, note })}>{tx("It was not delivered")}</button></>}
              {(open.status === "OPEN" || open.status === "NEEDS_RECONCILIATION") &&
                <button disabled={busy || note.length < 3} className="px-3 py-1 rounded border text-xs" onClick={() => act("discard", { note })}>{tx("Discard")}</button>}
            </div>
          </>)}
        </div>
      </div>
    </div>
  );
}
