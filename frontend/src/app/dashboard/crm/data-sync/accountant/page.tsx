"use client";
// M60.G4 accountant package: download the finance documents an outside accountant needs (Excel or CSV zip), or schedule the same
// package and deliver it by e-mail attachment and/or an SFTP drop folder.
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

type Job = { id: string; name: string; file_format: string; datasets: string[]; period: string; frequency: string; delivery: { emails?: string[]; channel_id?: string }; active: boolean; next_run_at: string | null; last_run_at: string | null; last_status: string | null; last_detail: string | null; last_period: string | null };
type Meta = { datasets: Record<string, string[]>; periods: string[]; frequencies: string[]; formats: string[] };
type Channel = { id: string; name: string; kind: string };
const G = "/api/v1/accountant-export";
const inp = "border rounded px-2 py-1 text-xs";
const err = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail; return typeof d === "string" ? d : tx("Something went wrong."); };

export default function AccountantPackagePage() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const today = new Date().toISOString().slice(0, 10);
  const [dl, setDl] = useState({ date_from: today.slice(0, 8) + "01", date_to: today, format: "xlsx" });
  const [pick, setPick] = useState<string[]>([]);
  const [form, setForm] = useState({ name: "", file_format: "xlsx", period: "previous_month", frequency: "monthly", emails: "", channel_id: "" });
  const load = useCallback(() => {
    apiClient.get(`${G}/datasets`).then((r) => setMeta(r.data)).catch((e) => setMsg(err(e)));
    apiClient.get(`${G}/jobs`).then((r) => setJobs(r.data)).catch(() => setJobs([]));
    apiClient.get("/api/v1/data-sync-io/channels").then((r) => setChannels(r.data.filter((c: Channel) => c.kind === "SFTP"))).catch(() => setChannels([]));
  }, []);
  useEffect(() => { load(); }, [load]);
  const download = async () => {
    try {
      const r = await apiClient.get(`${G}/download`, { params: { ...dl, datasets: pick.join(",") || undefined }, responseType: "blob" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(r.data as Blob);
      a.download = `povu_accountant_${dl.date_from}_${dl.date_to}.${dl.format}`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { setMsg(err(e)); }
  };
  const create = () => apiClient.post(`${G}/jobs`, { name: form.name, file_format: form.file_format, period: form.period, frequency: form.frequency, datasets: pick,
    delivery: { emails: form.emails.split(",").map((x) => x.trim()).filter(Boolean), channel_id: form.channel_id || null } }).then(() => { setMsg(tx("Package saved.")); load(); }).catch((e) => setMsg(err(e)));
  const run = (j: Job, deliver: boolean) => apiClient.post(`${G}/jobs/${j.id}/run?deliver=${deliver}`).then((r) => { setMsg(`${r.data.status}: ${r.data.detail}`); load(); }).catch((e) => setMsg(err(e)));
  const remove = (j: Job) => apiClient.delete(`${G}/jobs/${j.id}`).then(load).catch((e) => setMsg(err(e)));
  if (!meta) return <p className="p-4 text-sm">{msg ?? tx("Loading…")}</p>;
  return (
    <div className="p-4 space-y-4 text-sm">
      <div className="flex items-center justify-between"><h2 className="text-lg font-semibold">{tx("Accountant package")}</h2><Link className="text-xs underline" href="/dashboard/crm/data-sync/channels">{tx("Files and channels")}</Link></div>
      {msg && <p role="status" className="text-xs break-all">{msg}</p>}
      <section className="border rounded p-3 bg-white space-y-2"><h3 className="font-semibold">{tx("What the package holds")}</h3>
        <div className="flex flex-wrap gap-3 text-xs">{Object.keys(meta.datasets).map((d) => <label key={d} className="flex gap-1 items-center"><input type="checkbox" checked={pick.includes(d)} onChange={(e) => setPick(e.target.checked ? [...pick, d] : pick.filter((x) => x !== d))} />{d}</label>)}</div>
        <p className="text-xs text-gray-500">{tx("Nothing ticked means all of them. Drafts are never included.")}</p></section>
      <section className="border rounded p-3 bg-white space-y-2"><h3 className="font-semibold">{tx("Download now")}</h3>
        <div className="flex flex-wrap gap-2 items-center">
          <input aria-label={tx("From")} type="date" className={inp} value={dl.date_from} onChange={(e) => setDl({ ...dl, date_from: e.target.value })} />
          <input aria-label={tx("To")} type="date" className={inp} value={dl.date_to} onChange={(e) => setDl({ ...dl, date_to: e.target.value })} />
          <select aria-label={tx("File format")} className={inp} value={dl.format} onChange={(e) => setDl({ ...dl, format: e.target.value })}><option value="xlsx">{tx("Excel")}</option><option value="zip">{tx("CSV (zip)")}</option></select>
          <button className="bg-indigo-600 text-white rounded px-3 py-1 text-xs" onClick={download}>{tx("Download")}</button></div></section>
      <section className="border rounded p-3 bg-white space-y-2"><h3 className="font-semibold">{tx("Scheduled packages")}</h3>
        <ul className="text-xs space-y-1">{jobs.map((j) => <li key={j.id} className="flex flex-wrap gap-2 items-center"><b>{j.name}</b><span>{j.frequency} · {j.period} · {j.file_format}</span>
          <span>{j.last_status ? `${j.last_status}: ${j.last_detail ?? ""}` : tx("not run yet")}</span>
          <button className="border rounded px-2" onClick={() => run(j, false)}>{tx("Check only")}</button><button className="border rounded px-2" onClick={() => run(j, true)}>{tx("Run and send now")}</button><button className="border rounded px-2" onClick={() => remove(j)}>{tx("Delete")}</button></li>)}
          {jobs.length === 0 && <li className="text-gray-500">{tx("No scheduled package yet.")}</li>}</ul>
        <div className="flex flex-wrap gap-2">
          <input aria-label={tx("Package name")} className={inp} placeholder={tx("name")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <select aria-label={tx("File format")} className={inp} value={form.file_format} onChange={(e) => setForm({ ...form, file_format: e.target.value })}><option value="xlsx">{tx("Excel")}</option><option value="zip">{tx("CSV (zip)")}</option></select>
          <select aria-label={tx("Period")} className={inp} value={form.period} onChange={(e) => setForm({ ...form, period: e.target.value })}>{meta.periods.map((p) => <option key={p} value={p}>{p.replace(/_/g, " ")}</option>)}</select>
          <select aria-label={tx("How often")} className={inp} value={form.frequency} onChange={(e) => setForm({ ...form, frequency: e.target.value })}>{meta.frequencies.map((p) => <option key={p} value={p}>{p}</option>)}</select>
          <input aria-label={tx("E-mail recipients")} className={`${inp} w-64`} placeholder={tx("e-mail addresses, comma separated")} value={form.emails} onChange={(e) => setForm({ ...form, emails: e.target.value })} />
          <select aria-label={tx("SFTP drop")} className={inp} value={form.channel_id} onChange={(e) => setForm({ ...form, channel_id: e.target.value })}><option value="">{tx("no SFTP drop")}</option>{channels.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <button className="bg-indigo-600 text-white rounded px-3 py-1 text-xs" onClick={create}>{tx("Save package")}</button></div></section>
    </div>
  );
}
