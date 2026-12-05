"use client";
// M56.S04.T001 Instagram comment-to-DM automations: keyword chips, two-person approval, send log, tracked-link stats, kill switch.

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { tx, lx } from "@/lib/i18n/core";

interface Ch { id: string; network: string; name: string; dm_reauth_required?: boolean }
interface Stats { sent: number; failed: number; pending: number; skipped: number; clicks: number; ctr: number; top_keywords: { keyword: string; count: number }[] }
interface Auto { id: string; channel_id: string; name: string; media_ids: string[]; keywords: string[]; whole_word: boolean; message: string;
  link_url: string | null; daily_cap: number; status: string; created_by: string; approved_by: string | null; stats?: Stats }
interface LogRow { id: string; commenter_name: string | null; comment_text: string | null; matched_keyword: string | null; status: string;
  error: string | null; clicks: number; lead_id: string | null; created_at: string | null }

const err = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail; return typeof d === "string" ? d : tx("Request failed."); };
const empty = () => ({ channel_id: "", name: "", keywords: [] as string[], kw: "", whole_word: true, message: tx("Hi {username}! Here is the link: {link}"),
  link_url: "", media: "", daily_cap: "200" });
const STATUS_TEXT: Record<string, string> = lx(() => ({ LIVE: tx("Live"), PENDING_APPROVAL: tx("Waiting for approval"), PAUSED: tx("Paused"),
  DRAFT: tx("Draft"), PENDING: tx("Waiting"), SENT: tx("Sent"), FAILED: tx("Failed"), SKIPPED_RATE_LIMIT: tx("Skipped: hourly limit"),
  SKIPPED_DAILY_CAP: tx("Skipped: daily cap"), SKIPPED_TOO_OLD: tx("Skipped: older than 7 days"), SKIPPED_OPTED_OUT: tx("Skipped: opted out"),
  SKIPPED_PAUSED: tx("Skipped: paused") }));
const STATUS_CLS: Record<string, string> = { LIVE: "bg-emerald-100 text-emerald-800", PENDING_APPROVAL: "bg-amber-100 text-amber-800",
  PAUSED: "bg-gray-200 text-gray-700", DRAFT: "bg-sky-100 text-sky-800" };

export function DMAutomations({ channels }: { channels: Ch[] }) {
  const ig = channels.filter((c) => c.network === "instagram");
  const [rows, setRows] = useState<Auto[]>([]);
  const [enabled, setEnabled] = useState(true);
  const [msg, setMsg] = useState<string | null>(null);
  const [f, setF] = useState(empty);
  const [editing, setEditing] = useState<string | null>(null);
  const [log, setLog] = useState<{ id: string; rows: LogRow[] } | null>(null);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    apiClient.get("/api/v1/social/automations").then((r) => { setRows(r.data.automations); setEnabled(r.data.enabled); }).catch((e) => setMsg(err(e)));
  }, [reload]);
  const load = () => setReload((n) => n + 1);
  const run = async (fn: () => Promise<unknown>, ok: string) => { setMsg(null); try { await fn(); setMsg(ok); } catch (e) { setMsg(err(e)); } load(); };
  const addKw = () => { const k = f.kw.trim(); if (k && !f.keywords.includes(k)) setF({ ...f, keywords: [...f.keywords, k], kw: "" }); else setF({ ...f, kw: "" }); };
  const body = () => ({ channel_id: f.channel_id, name: f.name, keywords: f.keywords, whole_word: f.whole_word, message: f.message,
    link_url: f.link_url || null, media_ids: f.media.split(",").map((m) => m.trim()).filter(Boolean), daily_cap: parseInt(f.daily_cap) || 200 });
  const edit = (a: Auto) => { setEditing(a.id); setF({ channel_id: a.channel_id, name: a.name, keywords: a.keywords, kw: "", whole_word: a.whole_word,
    message: a.message, link_url: a.link_url ?? "", media: a.media_ids.join(", "), daily_cap: String(a.daily_cap) }); };
  const act = (a: Auto, path: string, ok: string, payload?: unknown) => run(() => apiClient.post(`/api/v1/social/automations/${a.id}/${path}`, payload), ok);
  const showLog = async (a: Auto) => setLog({ id: a.id, rows: (await apiClient.get(`/api/v1/social/automations/${a.id}/log`)).data });
  const input = "border rounded px-2 py-1 text-xs";

  return (
    <section className="space-y-3">
      {!enabled && <p className="text-xs border rounded p-2 bg-amber-50 text-amber-900">{tx("Sending is switched off for this installation (Meta app review and activation pending). Matching comments are queued but no message is sent.")}</p>}
      {ig.filter((c) => c.dm_reauth_required).map((c) => (
        <p key={c.id} className="text-xs border rounded p-2 bg-red-50 text-red-800 flex items-center gap-2">
          {tx("Instagram token of {name} expired: replies are held until it is renewed.", { name: c.name })}
          <button className="border rounded px-2 py-0.5 bg-white" onClick={() => run(() => apiClient.post(`/api/v1/social/channels/${c.id}/dm-reauthorized`), tx("Held replies will be sent."))}>{tx("Token renewed")}</button>
        </p>))}
      {msg && <p role="status" className="text-xs border rounded p-2 bg-gray-50 text-gray-900">{msg}</p>}

      <form className="border rounded p-3 bg-white space-y-2" onSubmit={(e) => { e.preventDefault();
        run(() => (editing ? apiClient.put(`/api/v1/social/automations/${editing}`, body()) : apiClient.post("/api/v1/social/automations", body()))
          .then(() => { setF(empty()); setEditing(null); }), editing ? tx("Saved as a draft: it needs approval again.") : tx("Draft saved.")); }}>
        <h3 className="font-medium">{editing ? tx("Edit automation") : tx("New comment-to-DM automation")}</h3>
        <div className="flex flex-wrap gap-2">
          <select aria-label={tx("Instagram account")} className={input} value={f.channel_id} onChange={(e) => setF({ ...f, channel_id: e.target.value })} required>
            <option value="">{tx("Instagram account…")}</option>{ig.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <input className={input} placeholder={tx("Name")} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required maxLength={120} />
          <input className={`${input} w-64`} placeholder={tx("Post ids (blank = every own post)")} value={f.media} onChange={(e) => setF({ ...f, media: e.target.value })} />
          <label className="flex items-center gap-1 text-xs">{tx("Daily cap")}<input type="number" min={1} max={5000} className={`${input} w-20`} value={f.daily_cap} onChange={(e) => setF({ ...f, daily_cap: e.target.value })} /></label>
        </div>
        <div className="flex flex-wrap gap-1 items-center">
          {f.keywords.map((k) => <span key={k} className="text-xs bg-indigo-100 text-indigo-800 rounded px-2 py-0.5">{k}
            <button type="button" aria-label={tx("Remove")} className="ml-1" onClick={() => setF({ ...f, keywords: f.keywords.filter((x) => x !== k) })}>×</button></span>)}
          <input className={input} placeholder={tx("Keyword, then Enter")} value={f.kw} onChange={(e) => setF({ ...f, kw: e.target.value })}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addKw(); } }} />
          <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={f.whole_word} onChange={(e) => setF({ ...f, whole_word: e.target.checked })} />{tx("whole word only")}</label>
        </div>
        <textarea className={`${input} w-full`} rows={2} maxLength={1000} value={f.message} onChange={(e) => setF({ ...f, message: e.target.value })} required />
        <p className="text-[11px] text-gray-500">{tx("{username} becomes the commenter's name, {link} the tracked link.")}</p>
        <input className={`${input} w-full`} placeholder="https://…" pattern="https://.+" value={f.link_url} onChange={(e) => setF({ ...f, link_url: e.target.value })} />
        <div className="flex gap-2">
          <button className="text-xs px-3 py-1 rounded bg-indigo-600 text-white" disabled={!f.keywords.length}>{editing ? tx("Save") : tx("Save draft")}</button>
          {editing && <button type="button" className="text-xs px-3 py-1 rounded border" onClick={() => { setEditing(null); setF(empty()); }}>{tx("Cancel")}</button>}
        </div>
      </form>

      <div className="flex justify-end">
        <button className="text-xs px-3 py-1 rounded bg-red-600 text-white" onClick={() => window.confirm(tx("Pause every live automation now?")) &&
          run(async () => { const r = await apiClient.post("/api/v1/social/automations/kill-switch"); setMsg(tx("{n} automation(s) paused.", { n: r.data.paused })); }, tx("Paused."))}>{tx("Stop all automations")}</button>
      </div>

      {rows.map((a) => (
        <div key={a.id} className="border rounded p-3 bg-white space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <strong>{a.name}</strong>
            <span className={`text-[11px] rounded px-2 ${STATUS_CLS[a.status] ?? ""}`}>{STATUS_TEXT[a.status] ?? a.status}</span>
            {a.keywords.map((k) => <span key={k} className="text-[11px] bg-indigo-50 text-indigo-700 rounded px-1.5">{k}</span>)}
            <span className="text-[11px] text-gray-500">{tx("by {who}", { who: a.created_by })}{a.approved_by ? ` · ${tx("approved by {who}", { who: a.approved_by })}` : ""}</span>
          </div>
          <p className="text-xs text-gray-600 whitespace-pre-wrap">{a.message}</p>
          {a.stats && <p className="text-xs">{tx("Sent {sent} · skipped {skipped} · failed {failed} · waiting {pending} · clicks {clicks} ({ctr} %)",
            { sent: a.stats.sent, skipped: a.stats.skipped, failed: a.stats.failed, pending: a.stats.pending, clicks: a.stats.clicks, ctr: a.stats.ctr })}</p>}
          <div className="flex flex-wrap gap-1">
            {a.status === "DRAFT" && <button className="text-xs border rounded px-2" onClick={() => act(a, "submit", tx("Sent for approval."))}>{tx("Send for approval")}</button>}
            {a.status === "PENDING_APPROVAL" && <>
              <button className="text-xs border rounded px-2" onClick={() => act(a, "decide", tx("Approved: the automation is live."), { approve: true })}>{tx("Approve")}</button>
              <button className="text-xs border rounded px-2" onClick={() => act(a, "decide", tx("Rejected."), { approve: false })}>{tx("Reject")}</button></>}
            {a.status === "LIVE" && <button className="text-xs border rounded px-2" onClick={() => act(a, "pause", tx("Paused."))}>{tx("Pause")}</button>}
            {a.status === "PAUSED" && <button className="text-xs border rounded px-2" onClick={() => act(a, "resume", tx("Live again."))}>{tx("Resume")}</button>}
            <button className="text-xs border rounded px-2" onClick={() => edit(a)}>{tx("Edit")}</button>
            <button className="text-xs border rounded px-2" onClick={() => showLog(a).catch((e) => setMsg(err(e)))}>{tx("Log")}</button>
          </div>
          {log?.id === a.id && <table className="w-full text-xs mt-2"><tbody>
            {log.rows.map((r) => <tr key={r.id} className="border-t">
              <td className="py-0.5">{r.created_at?.slice(0, 16).replace("T", " ")}</td><td>{r.commenter_name ?? "—"}</td><td>{r.comment_text}</td>
              <td>{r.matched_keyword}</td><td>{STATUS_TEXT[r.status] ?? r.status}</td><td>{r.clicks}</td><td className="text-gray-500">{r.error}</td></tr>)}
            {!log.rows.length && <tr><td className="text-gray-500">{tx("No matching comments yet.")}</td></tr>}
          </tbody></table>}
        </div>))}
    </section>
  );
}
