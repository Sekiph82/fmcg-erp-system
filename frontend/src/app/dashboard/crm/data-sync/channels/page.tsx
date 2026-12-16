"use client";
// M60.G4 data-sync files and channels: Excel/CSV templates, exports and uploads with a validation report, Google Sheets and
// SFTP connections (the credential is write-only: it is stored encrypted and never shown again), binding a sync to a channel.
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

type Channel = { id: string; name: string; kind: "SHEETS" | "SFTP"; config: Record<string, string | number>; active: boolean; has_secret: boolean; last_test_ok: boolean | null; last_test_detail: string | null };
type Sync = { id: string; name: string; direction: string; target: string; source_kind: string };
type Report = { file_rows: number; missing_columns: string[]; unused_columns: string[]; run: { counts: Record<string, number>; errors: { row?: number; error: string }[]; diff: { key: string; action: string }[]; status: string } };
const G = "/api/v1/data-sync-io";
const inp = "border rounded px-2 py-1 text-xs";
const err = (e: unknown) => {
  const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  if (typeof d === "string") return d;
  if (d && typeof d === "object" && "message" in d) { const o = d as { message: string; missing_columns?: string[] }; return `${o.message} ${(o.missing_columns ?? []).join(", ")}`; }
  return tx("Something went wrong.");
};

async function download(url: string, name: string) {
  const r = await apiClient.get(url, { responseType: "blob" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(r.data as Blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

export default function DataSyncChannelsPage() {
  const [targets, setTargets] = useState<Record<string, { mode?: string }>>({});
  const [syncs, setSyncs] = useState<Sync[]>([]);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [target, setTarget] = useState("machines");
  const [syncId, setSyncId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [form, setForm] = useState({ name: "", kind: "SHEETS", spreadsheet_id: "", client_email: "", private_key: "", host: "", port: "22", username: "", remote_dir: "/", host_key_sha256: "", password: "", ssh_key: "" });
  const [bind, setBind] = useState({ channel_id: "", path: "", format: "csv" });
  const load = useCallback(() => {
    apiClient.get("/api/v1/data-sync").then((r) => { setTargets(r.data.targets); setSyncs(r.data.syncs); }).catch((e) => setMsg(err(e)));
    apiClient.get(`${G}/channels`).then((r) => setChannels(r.data)).catch((e) => setMsg(err(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  const fail = (e: unknown) => setMsg(err(e));
  const create = () => {
    const sheets = form.kind === "SHEETS";
    const config = sheets ? { spreadsheet_id: form.spreadsheet_id, client_email: form.client_email }
      : { host: form.host, port: Number(form.port) || 22, username: form.username, remote_dir: form.remote_dir, host_key_sha256: form.host_key_sha256 };
    const secret = sheets ? { private_key: form.private_key } : { password: form.password, private_key: form.ssh_key };
    apiClient.post(`${G}/channels`, { name: form.name, kind: form.kind, config, secret }).then(() => {
      setMsg(tx("Channel saved. Test the connection before using it."));
      setForm({ ...form, private_key: "", password: "", ssh_key: "" });
      load();
    }).catch(fail);
  };
  const test = (c: Channel) => apiClient.post(`${G}/channels/${c.id}/test`).then((r) => { setMsg(r.data.ok ? tx("Connection works: {detail}", { detail: r.data.detail }) : tx("Connection failed: {detail}", { detail: r.data.detail })); load(); }).catch(fail);
  const remove = (c: Channel) => apiClient.delete(`${G}/channels/${c.id}`).then(load).catch(fail);
  const upload = (dry: boolean) => {
    if (!file || !syncId) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("dry_run", String(dry));
    apiClient.post(`${G}/syncs/${syncId}/file-import`, fd).then((r) => { setReport(r.data); setMsg(dry ? tx("Dry run done: nothing was written.") : tx("Import done.")); }).catch((e) => { setReport(null); fail(e); });
  };
  const doBind = () => apiClient.put(`${G}/syncs/${syncId}/channel`, { channel_id: bind.channel_id || null, path: bind.path || null, format: bind.format }).then(() => setMsg(tx("Saved."))).catch(fail);
  const chanRun = (dry: boolean) => apiClient.post(`${G}/syncs/${syncId}/channel-run?dry_run=${dry}`).then((r) => setMsg(r.data.map((x: { status: string; counts: Record<string, number> }) => `${x.status}: ${Object.entries(x.counts).map(([k, v]) => `${v} ${k}`).join(" · ")}`).join(" | ") || tx("Nothing to do."))).catch(fail);
  const sel = syncs.find((s) => s.id === syncId);
  return (
    <div className="p-4 space-y-4 text-sm">
      <div className="flex items-center justify-between"><h2 className="text-lg font-semibold">{tx("Files and channels")}</h2><span className="flex gap-3"><Link className="text-xs underline" href="/dashboard/crm/data-sync/accountant">{tx("Accountant package")}</Link><Link className="text-xs underline" href="/dashboard/crm/data-sync">{tx("Back to data sync")}</Link></span></div>
      {msg && <p role="status" className="text-xs break-all">{msg}</p>}
      <section className="border rounded p-3 bg-white space-y-2"><h3 className="font-semibold">{tx("Excel / CSV files")}</h3>
        <div className="flex flex-wrap gap-2 items-center">
          <select aria-label={tx("Target")} className={inp} value={target} onChange={(e) => setTarget(e.target.value)}>{Object.keys(targets).filter((t) => !["custom_objects", "associations"].includes(t)).map((t) => <option key={t} value={t}>{t}</option>)}</select>
          <button className="border rounded px-2 py-1 text-xs" onClick={() => download(`${G}/targets/${target}/template?format=xlsx`, `${target}_template.xlsx`).catch(fail)}>{tx("Template (Excel)")}</button>
          <button className="border rounded px-2 py-1 text-xs" onClick={() => download(`${G}/targets/${target}/template?format=csv`, `${target}_template.csv`).catch(fail)}>{tx("Template (CSV)")}</button>
          <button className="border rounded px-2 py-1 text-xs" onClick={() => download(`${G}/targets/${target}/export?format=xlsx`, `${target}.xlsx`).catch(fail)}>{tx("Export (Excel)")}</button>
          <button className="border rounded px-2 py-1 text-xs" onClick={() => download(`${G}/targets/${target}/export?format=csv`, `${target}.csv`).catch(fail)}>{tx("Export (CSV)")}</button></div>
        <div className="flex flex-wrap gap-2 items-center">
          <select aria-label={tx("Sync")} className={inp} value={syncId} onChange={(e) => { setSyncId(e.target.value); setReport(null); }}><option value="">{tx("choose a sync")}</option>{syncs.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.direction} {s.target})</option>)}</select>
          <input aria-label={tx("File to import")} type="file" accept=".csv,.xlsx,.json" className="text-xs" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <button className="border rounded px-3 py-1 text-xs" disabled={!file || !syncId} onClick={() => upload(true)}>{tx("Check file (dry run)")}</button>
          <button className="bg-indigo-600 text-white rounded px-3 py-1 text-xs" disabled={!file || !syncId} onClick={() => upload(false)}>{tx("Import")}</button>
          {sel?.direction === "OUT" && <button className="border rounded px-2 py-1 text-xs" onClick={() => download(`${G}/syncs/${syncId}/file-export?format=xlsx`, `${sel.name}.xlsx`).catch(fail)}>{tx("Export this sync (Excel)")}</button>}</div>
        {report && <div className="text-xs space-y-1"><p>{tx("{n} rows in the file.", { n: report.file_rows })} {Object.entries(report.run.counts).map(([k, v]) => `${v} ${k}`).join(" · ")}</p>
          {report.unused_columns.length > 0 && <p className="text-gray-600">{tx("Columns not used: {cols}", { cols: report.unused_columns.join(", ") })}</p>}
          {report.run.errors.length > 0 && <ul className="text-red-700 list-disc ml-4">{report.run.errors.slice(0, 20).map((e, i) => <li key={i}>{e.row ? tx("row {row}: ", { row: e.row }) : ""}{e.error}</li>)}</ul>}</div>}</section>
      <section className="border rounded p-3 bg-white space-y-2"><h3 className="font-semibold">{tx("Connections (Google Sheets, SFTP)")}</h3>
        <ul className="text-xs space-y-1">{channels.map((c) => <li key={c.id} className="flex flex-wrap gap-2 items-center"><b>{c.name}</b><span>{c.kind}</span>
          <span>{c.last_test_ok === null ? tx("not tested") : c.last_test_ok ? tx("works") : tx("failed: {detail}", { detail: c.last_test_detail ?? "" })}</span>
          <button className="border rounded px-2" onClick={() => test(c)}>{tx("Test")}</button><button className="border rounded px-2" onClick={() => remove(c)}>{tx("Delete")}</button></li>)}
          {channels.length === 0 && <li className="text-gray-500">{tx("No connection yet. Enter the details below to activate one.")}</li>}</ul>
        <div className="flex flex-wrap gap-2">
          <input aria-label={tx("Connection name")} className={inp} placeholder={tx("name")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <select aria-label={tx("Kind")} className={inp} value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="SHEETS">{tx("Google Sheets")}</option><option value="SFTP">SFTP</option></select>
          {form.kind === "SHEETS" ? <>
            <input aria-label={tx("Spreadsheet id")} className={inp} placeholder={tx("spreadsheet id")} value={form.spreadsheet_id} onChange={(e) => setForm({ ...form, spreadsheet_id: e.target.value })} />
            <input aria-label={tx("Service account e-mail")} className={inp} placeholder={tx("service account e-mail")} value={form.client_email} onChange={(e) => setForm({ ...form, client_email: e.target.value })} />
            <textarea aria-label={tx("Service account private key")} className={`${inp} font-mono w-72`} rows={3} placeholder={tx("private key (PEM) or the key file's JSON")} value={form.private_key} onChange={(e) => setForm({ ...form, private_key: e.target.value })} /></> : <>
            <input aria-label={tx("Host")} className={inp} placeholder={tx("host")} value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} />
            <input aria-label={tx("Port")} className={`${inp} w-16`} value={form.port} onChange={(e) => setForm({ ...form, port: e.target.value })} />
            <input aria-label={tx("User")} className={inp} placeholder={tx("user")} value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} />
            <input aria-label={tx("Folder")} className={inp} placeholder={tx("folder, e.g. /inbox")} value={form.remote_dir} onChange={(e) => setForm({ ...form, remote_dir: e.target.value })} />
            <input aria-label={tx("Host key fingerprint")} className={`${inp} w-72`} placeholder={tx("host key fingerprint (SHA256:…), required")} value={form.host_key_sha256} onChange={(e) => setForm({ ...form, host_key_sha256: e.target.value })} />
            <input aria-label={tx("Password")} type="password" autoComplete="off" className={inp} placeholder={tx("password")} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            <textarea aria-label={tx("SSH private key")} className={`${inp} font-mono w-72`} rows={3} placeholder={tx("or an SSH private key")} value={form.ssh_key} onChange={(e) => setForm({ ...form, ssh_key: e.target.value })} /></>}
          <button className="bg-indigo-600 text-white rounded px-3 py-1 text-xs" onClick={create}>{tx("Save connection")}</button></div>
        <p className="text-xs text-gray-500">{tx("The key or password is stored encrypted and cannot be shown again.")}</p></section>
      <section className="border rounded p-3 bg-white space-y-2"><h3 className="font-semibold">{tx("Use a connection in a sync")}</h3>
        <div className="flex flex-wrap gap-2 items-center">
          <select aria-label={tx("Sync")} className={inp} value={syncId} onChange={(e) => setSyncId(e.target.value)}><option value="">{tx("choose a sync")}</option>{syncs.filter((s) => s.source_kind === "UPLOAD").map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
          <select aria-label={tx("Connection")} className={inp} value={bind.channel_id} onChange={(e) => setBind({ ...bind, channel_id: e.target.value })}><option value="">{tx("none (unbind)")}</option>{channels.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <input aria-label={tx("Sheet name or file pattern")} className={inp} placeholder={tx("sheet name, or file pattern like *.csv")} value={bind.path} onChange={(e) => setBind({ ...bind, path: e.target.value })} />
          <select aria-label={tx("File format")} className={inp} value={bind.format} onChange={(e) => setBind({ ...bind, format: e.target.value })}><option value="csv">CSV</option><option value="xlsx">{tx("Excel")}</option></select>
          <button className="border rounded px-3 py-1 text-xs" disabled={!syncId} onClick={doBind}>{tx("Save")}</button>
          <button className="border rounded px-3 py-1 text-xs" disabled={!syncId} onClick={() => chanRun(true)}>{tx("Dry run now")}</button>
          <button className="bg-indigo-600 text-white rounded px-3 py-1 text-xs" disabled={!syncId} onClick={() => chanRun(false)}>{tx("Run now")}</button></div></section>
    </div>
  );
}
