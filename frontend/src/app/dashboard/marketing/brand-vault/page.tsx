"use client";
// M60 Brand Vault connector: approve Vault assets before they go live, request new assets, decide differences.
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { RequirePermission } from "@/components/PermissionGuard";
import { tx, lx } from "@/lib/i18n/core";

const P = "/api/v1/brand-vault";
type Json = Record<string, any>;
const box = "rounded-xl bg-[#131c2e] border border-slate-700/50 p-4 space-y-3";
const inp = "bg-[#0b1120] border border-slate-700 rounded-lg px-3 py-2 text-sm text-white";
const btn = "px-3 py-2 rounded-lg bg-indigo-600 text-sm text-white disabled:opacity-50";
const btn2 = "px-3 py-2 rounded-lg border border-slate-600 text-sm text-slate-200 disabled:opacity-50";
const TYPES: Record<string, string> = lx(() => ({
  image_needed: tx("Image needed"), label_design_needed: tx("Label design needed"), video_ad_needed: tx("Video / ad needed"),
  packshot_photo: tx("Packshot / photo"), packaging_artwork_update: tx("Packaging artwork update"), label_text_update: tx("Label text update"),
  label_translation: tx("Label translation EN/SW"), regulatory_mark_update: tx("Regulatory mark update"), pos_material: tx("POS material"),
  social_ad_creative: tx("Social / ad creative"), catalogue_layout: tx("Catalogue / price-list layout"), retire_assets: tx("Retire assets"),
  reprint: tx("Reprint request"),
}));

function errText(e: any): string {
  const d = e?.response?.data?.detail;
  return typeof d === "string" ? d : tx("Request failed.");
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const run = async (fn: () => Promise<any>, okText = tx("Done.")) => {
    setBusy(true); setMsg(null);
    try { const r = await fn(); setMsg({ ok: true, text: okText }); return r; }
    catch (e) { setMsg({ ok: false, text: errText(e) }); }
    finally { setBusy(false); }
  };
  const note = msg && <p role={msg.ok ? "status" : "alert"} className={`text-sm ${msg.ok ? "text-emerald-400" : "text-red-400"}`}>{msg.text}</p>;
  return { busy, run, note };
}

function useList(path: string, params?: Json) {
  const [rows, setRows] = useState<Json[]>([]);
  const key = JSON.stringify(params ?? {});
  const load = useCallback(() => apiClient.get(`${P}${path}`, { params: JSON.parse(key) }).then((r) => setRows(r.data)).catch(() => setRows([])), [path, key]);
  useEffect(() => { load(); }, [load]);
  return [rows, load] as const;
}

function Approvals() {
  const { hasPermission } = useAuth();
  const can = hasPermission("marketing.approve");
  const [status, setStatus] = useState("pending_approval");
  const [rows, load] = useList("/versions", { erp_status: status });
  const { busy, run, note } = useAction();
  const [reason, setReason] = useState("");
  return (
    <div className={box}>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-semibold">{tx("Assets from the Brand Vault")}</h2>
        <select aria-label={tx("Status")} className={inp} value={status} onChange={(e) => setStatus(e.target.value)}>
          {[["pending_approval", tx("Waiting for approval")], ["active", tx("Active")], ["superseded", tx("Replaced by a newer version")],
            ["rejected", tx("Rejected")], ["retired", tx("Retired")], ["checksum_failed", tx("Checksum failed")]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        {can && (
          <span data-testid="m52-marketing-approve" className="contents">
            <input aria-label={tx("Reason (needed to reject)")} placeholder={tx("Reason (needed to reject)")} className={inp} value={reason} onChange={(e) => setReason(e.target.value)} />
          </span>
        )}
      </div>
      {note}
      {rows.length === 0 && <p className="text-sm text-slate-400">{tx("Nothing here.")}</p>}
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
        {rows.map((v) => (
          <div key={v.id} className="rounded-lg border border-slate-700 p-3 space-y-2">
            {v.content_verified && v.mime?.startsWith("image/")
              // eslint-disable-next-line @next/next/no-img-element
              ? <img src={`/api/v1/brand-vault/versions/${v.id}/content`} alt={`${v.kind} ${v.sku ?? ""}`} className="h-40 w-full object-contain bg-black/30 rounded" />
              : <p className="text-xs text-slate-400">{v.content_verified ? tx("Preview not available for this file type.") : tx("The file is not verified yet.")}</p>}
            <p className="text-sm text-white">{v.sku ?? tx("Brand")} · {v.kind} · {tx("revision")} {v.revision}</p>
            <p className="text-xs text-slate-400 break-all">SHA-256 {v.sha256.slice(0, 16)}… · {v.vault_approver ? `${tx("approved in the Vault by")} ${v.vault_approver}` : ""}</p>
            {v.erp_decision_note && <p className="text-xs text-slate-300">{v.erp_decision_note}</p>}
            {v.erp_status === "pending_approval" && can && (
              <div className="flex gap-2">
                <button className={btn} disabled={busy} onClick={async () => { await run(() => apiClient.post(`${P}/versions/${v.id}/approve`, {}), tx("Approved. It is now active.")); load(); }}>{tx("Approve")}</button>
                <button className={btn2} disabled={busy || !reason.trim()} onClick={async () => { await run(() => apiClient.post(`${P}/versions/${v.id}/reject`, { note: reason }), tx("Rejected.")); load(); }}>{tx("Reject")}</button>
              </div>
            )}
            {v.erp_status === "pending_approval" && !can && <p className="text-xs text-amber-400">{tx("Only the responsible manager can approve.")}</p>}
          </div>
        ))}
      </div>
    </div>
  );
}

function Requests() {
  const { hasPermission } = useAuth();
  const can = hasPermission("marketing.edit");
  const [rows, load] = useList("/requests");
  const { busy, run, note } = useAction();
  const [f, setF] = useState({ type: "image_needed", sku: "", due_date: "", notes: "" });
  const [reason, setReason] = useState("");
  return (
    <div className="space-y-4">
      {can && (
        <form className={box} onSubmit={async (e) => { e.preventDefault(); await run(() => apiClient.post(`${P}/requests`, { ...f, due_date: f.due_date || null, sku: f.sku || null }), tx("Request sent to the Brand Vault.")); load(); }}>
          <h2 className="font-semibold">{tx("Ask the Brand Vault for an asset")}</h2>
          <div className="flex flex-wrap gap-2">
            <select aria-label={tx("Request type")} className={inp} value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>
              {Object.entries(TYPES).map(([k, l]) => <option key={k} value={k}>{tx(l)}</option>)}
            </select>
            <input aria-label="SKU" placeholder="SKU" className={inp} value={f.sku} onChange={(e) => setF({ ...f, sku: e.target.value })} />
            <input aria-label={tx("Due date")} type="date" className={inp} value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} />
            <input aria-label={tx("Notes")} placeholder={tx("Notes")} className={`${inp} flex-1 min-w-48`} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />
            <button className={btn} disabled={busy}>{tx("Send request")}</button>
          </div>
          {note}
        </form>
      )}
      <div className={box}>
        <h2 className="font-semibold">{tx("Requests")}</h2>
        <input aria-label={tx("Reason (needed to reject)")} placeholder={tx("Reason (needed to reject)")} className={inp} value={reason} onChange={(e) => setReason(e.target.value)} />
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead><tr className="text-slate-400"><th className="p-2">{tx("Type")}</th><th className="p-2">SKU</th><th className="p-2">{tx("Due date")}</th><th className="p-2">{tx("Requester")}</th><th className="p-2">{tx("Status")}</th><th className="p-2">{tx("Delivered asset")}</th><th className="p-2" /></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-slate-700/50">
                  <td className="p-2">{tx(TYPES[r.type] ?? r.type)}</td><td className="p-2">{r.sku}</td><td className="p-2">{r.due_date}</td><td className="p-2">{r.requester}</td>
                  <td className="p-2">{r.status}{r.push_pending ? ` (${tx("not yet sent")})` : ""}</td>
                  <td className="p-2">{r.delivered_version ? `${r.delivered_version.kind} r${r.delivered_version.revision} (${r.delivered_version.erp_status})` : ""}</td>
                  <td className="p-2 space-x-2 whitespace-nowrap">
                    {can && r.status === "delivered" && <>
                      <button className={btn} disabled={busy} onClick={async () => { await run(() => apiClient.post(`${P}/requests/${r.id}/accept`), tx("Accepted.")); load(); }}>{tx("Accept")}</button>
                      <button className={btn2} disabled={busy || !reason.trim()} onClick={async () => { await run(() => apiClient.post(`${P}/requests/${r.id}/reject`, { reason }), tx("Rejected.")); load(); }}>{tx("Reject")}</button>
                    </>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Differences() {
  const { hasPermission } = useAuth();
  const can = hasPermission("marketing.approve");
  const [rows, load] = useList("/differences");
  const { busy, run, note } = useAction();
  const [n, setN] = useState("");
  const decide = async (id: string, decision: string) => { await run(() => apiClient.post(`${P}/differences/${id}/decide`, { decision, note: n }), tx("Decision saved.")); load(); };
  return (
    <div className={box}>
      <h2 className="font-semibold">{tx("Differences between ERP, product cards and the Brand Vault")}</h2>
      <p className="text-sm text-slate-400">{tx("Nothing is changed automatically. Decide which side is right.")}</p>
      {can && (
        <span data-testid="m52-marketing-approve" className="contents">
          <input aria-label={tx("Note")} placeholder={tx("Note")} className={inp} value={n} onChange={(e) => setN(e.target.value)} />
        </span>
      )}
      {note}
      {rows.length === 0 && <p className="text-sm text-slate-400">{tx("No open differences.")}</p>}
      {rows.map((d) => (
        <div key={d.id} className="rounded-lg border border-slate-700 p-3 space-y-1">
          <p className="text-sm text-white">{d.kind} · {d.sku ?? "-"} · {d.source} · <span className={d.severity === "critical" ? "text-red-400" : "text-amber-400"}>{d.severity}</span></p>
          <pre className="text-xs text-slate-300 whitespace-pre-wrap">{JSON.stringify(d.details)}</pre>
          {can && (
            <div className="flex flex-wrap gap-2">
              <button className={btn2} disabled={busy} onClick={() => decide(d.id, "accept_erp")}>{tx("ERP is right")}</button>
              <button className={btn2} disabled={busy} onClick={() => decide(d.id, "accept_vault")}>{tx("Brand Vault is right")}</button>
              <button className={btn2} disabled={busy} onClick={() => decide(d.id, "fix_in_source")}>{tx("Will be fixed at the source")}</button>
              <button className={btn2} disabled={busy} onClick={() => decide(d.id, "dismiss")}>{tx("Dismiss")}</button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function Status() {
  const { hasPermission } = useAuth();
  const [s, setS] = useState<Json | null>(null);
  const { busy, run, note } = useAction();
  const load = useCallback(() => apiClient.get(`${P}/status`).then((r) => setS(r.data)).catch(() => setS(null)), []);
  useEffect(() => { load(); }, [load]);
  return (
    <div className={box}>
      <h2 className="font-semibold">{tx("Connection")}</h2>
      {!s ? <p className="text-sm text-slate-400">{tx("Loading...")}</p> : !s.configured
        ? <p role="alert" className="text-sm text-amber-400">{tx("The Brand Vault is not set up yet (Integrations > Provider keys > Brand Vault).")}</p>
        : <ul className="text-sm text-slate-300 space-y-1">
            <li>{tx("Waiting for approval")}: {s.pending_approval}</li><li>{tx("Active")}: {s.active}</li>
            <li>{tx("Checksum failed")}: {s.checksum_failed}</li><li>{tx("Open differences")}: {s.open_differences}</li>
            <li>{tx("Open requests")}: {s.open_requests}</li><li>{tx("Last successful sync")}: {s.last_ok_at ?? "-"}</li>
            {s.last_error && <li className="text-red-400">{s.last_error}</li>}
          </ul>}
      {hasPermission("marketing.edit") && <button className={btn} disabled={busy} onClick={async () => { await run(() => apiClient.post(`${P}/sync`), tx("Sync finished.")); load(); }}>{tx("Sync now")}</button>}
      {note}
    </div>
  );
}

export default function BrandVaultPage() {
  const [tab, setTab] = useState("approvals");
  const tabs: [string, string, JSX.Element][] = [["approvals", tx("Approvals"), <Approvals key="a" />], ["requests", tx("Requests"), <Requests key="r" />],
    ["differences", tx("Differences"), <Differences key="d" />], ["status", tx("Connection"), <Status key="s" />]];
  return (
    <RequirePermission permission="marketing.view">
      <div className="space-y-4">
        <div role="tablist" className="flex gap-2">
          {tabs.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? btn : btn2} onClick={() => setTab(k)}>{l}</button>)}
        </div>
        {tabs.find(([k]) => k === tab)?.[2]}
      </div>
    </RequirePermission>
  );
}
