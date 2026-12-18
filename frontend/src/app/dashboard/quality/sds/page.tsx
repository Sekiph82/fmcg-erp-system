"use client";
// M60 G7b: safety data sheet library per finished product / raw material: revisions (history kept), upload of the final PDF,
// review dates, and for a material the supplier SDS compared with our own record.
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { EntityPicker } from "@/components/EntityPicker";
import { RequirePermission } from "@/components/PermissionGuard";
import { useAuth } from "@/context/AuthContext";
import { ChainNav } from "@/components/formulab/ChainNav";
import { chainApi, errText, SdsCompare, SdsRow } from "@/lib/formulabChain";
import { tx } from "@/lib/i18n/core";

const SOURCES = ["formulab", "supplier", "internal"];

function Library() {
  const canEdit = useAuth().hasExactPermission("quality.edit");   // the SDS API takes the plain quality.edit (require_permission): a quality.edit_own_scope grant would get 403
  const [subject, setSubject] = useState<"product" | "material">("product");
  const [id, setId] = useState("");
  const [history, setHistory] = useState(false);
  const [rows, setRows] = useState<SdsRow[] | null>(null);
  const [cmp, setCmp] = useState<SdsCompare | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const blank = { source: "internal", language: "en", revision_date: "", revision_label: "", dangerous_goods: false, un_number: "", hazard_class: "", note: "" };
  const [f, setF] = useState(blank);

  const load = useCallback(() => {
    if (!id) { setRows(null); setCmp(null); return; }
    chainApi.sdsList(subject, id, history).then(setRows).catch((e) => setErr(errText(e)));
    if (subject === "material") chainApi.sdsCompare(id).then(setCmp).catch(() => setCmp(null)); else setCmp(null);
  }, [subject, id, history]);
  useEffect(() => { load(); }, [load]);

  const save = async () => {
    if (!file) return;
    setBusy(true);
    try {
      const doc = (await apiClient.post("/api/v1/documents/", { title: `SDS ${f.source} ${f.language} ${f.revision_date}`, category: "QC_DOCUMENT", document_type: "sds" })).data;
      const fd = new FormData();
      fd.append("file", file);
      await apiClient.post(`/api/v1/documents/${doc.id}/file`, fd);
      const body: Record<string, unknown> = { [`${subject}_id`]: id, source: f.source, language: f.language, revision_date: f.revision_date, document_id: doc.id,
        dangerous_goods: f.dangerous_goods };
      for (const k of ["revision_label", "un_number", "hazard_class", "note"] as const) if (f[k]) body[k] = f[k];
      await chainApi.sdsSave(body);
      setOpen(false); setFile(null); setF(blank); setErr(null); setMsg(tx("Safety data sheet saved as the current revision.")); load();
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const sweep = async () => {
    try { const r = await chainApi.sdsReviewSweep(); setErr(null); setMsg(tx("Review check done: {n} reminders sent.", { n: String(r.notified) })); } catch (e) { setErr(errText(e)); }
  };

  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-4 text-sm">
      <ChainNav />
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{tx("Safety data sheets")}</h1>
          <p className="text-gray-500 mt-1">{tx("The final SDS PDF of each finished product and raw material. A new revision replaces the current one; older revisions stay in the history. A review is due 3 years after the revision date.")}</p>
        </div>
        {canEdit && <button onClick={sweep} data-testid="m52-quality-edit" className="border border-indigo-700 text-indigo-700 rounded px-3 py-1.5">{tx("Send review reminders")}</button>}
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}
      {err && <p role="alert" className="text-red-700">{err}</p>}
      <div className="bg-white rounded-xl border p-4 grid gap-3 sm:grid-cols-[12rem_1fr_auto] items-end">
        <div>
          <label htmlFor="sds-subject" className="text-xs font-medium text-gray-600">{tx("Safety data sheet of")}</label>
          <select id="sds-subject" className="mt-1 w-full border rounded-lg px-3 py-2" value={subject} onChange={(e) => { setSubject(e.target.value as "product" | "material"); setId(""); }}>
            <option value="product">{tx("Finished product")}</option>
            <option value="material">{tx("Raw material")}</option>
          </select>
        </div>
        <div><span className="text-xs font-medium text-gray-600">{subject === "product" ? tx("Product") : tx("Material")}</span><EntityPicker key={subject} kind={subject} label={subject === "product" ? tx("Product") : tx("Material")} value={id} onChange={setId} /></div>
        <label className="flex items-center gap-2 pb-2"><input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} />{tx("Show history")}</label>
      </div>
      {id && rows && (
        <div className="bg-white rounded-xl border overflow-x-auto" data-testid="sds-table">
          <table className="w-full">
            <thead className="bg-gray-50 text-xs uppercase text-gray-500"><tr>
              {[tx("Revision"), tx("Source"), tx("Language"), tx("Revision date"), tx("Review due"), tx("Status"), tx("File"), tx("Dangerous goods")].map((h) => <th key={h} className="px-3 py-2 text-left font-medium">{h}</th>)}
            </tr></thead>
            <tbody className="divide-y">
              {rows.length === 0 && <tr><td colSpan={8} className="px-3 py-6 text-center text-gray-500">{tx("No safety data sheet registered yet.")}</td></tr>}
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="px-3 py-2">{r.revision_no}{r.revision_label ? ` (${r.revision_label})` : ""}</td>
                  <td className="px-3 py-2">{r.source}</td><td className="px-3 py-2">{r.language}</td><td className="px-3 py-2">{r.revision_date}</td>
                  <td className="px-3 py-2">{r.review_due_date}{r.review_overdue && <span className="ml-2 px-2 rounded bg-red-100 text-red-800 text-xs">{tx("Review overdue")}</span>}</td>
                  <td className="px-3 py-2"><span className={`px-2 rounded text-xs ${r.status === "current" ? "bg-green-100 text-green-800" : "bg-gray-100 text-gray-700"}`}>{r.status === "current" ? tx("Current") : tx("Superseded")}</span></td>
                  <td className="px-3 py-2 break-all">{r.file_name || "—"}</td>
                  <td className="px-3 py-2">{r.dangerous_goods ? `${tx("Yes")} ${[r.un_number, r.hazard_class].filter(Boolean).join(" / ")}` : tx("No")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {id && canEdit && <button onClick={() => { setErr(null); setOpen(true); }} className="bg-indigo-700 text-white rounded-lg px-4 py-2">{tx("Add a revision")}</button>}
      {cmp && (
        <section className="bg-white rounded-xl border p-4 space-y-2" aria-labelledby="sds-cmp" data-testid="sds-compare">
          <h2 id="sds-cmp" className="font-semibold text-gray-800">{tx("Supplier SDS compared with our record")}</h2>
          {cmp.flags.includes("no_supplier_sds") && <p className="text-amber-700">{tx("No supplier SDS registered for this material.")}</p>}
          {cmp.flags.includes("no_internal_record") && <p className="text-amber-700">{tx("No internal SDS record to compare with.")}</p>}
          {cmp.comparisons.map((c) => (
            <div key={c.language} className="border rounded-lg p-3">
              <div className="flex flex-wrap gap-3"><b>{c.language}</b><span>{tx("Supplier revision")}: {c.supplier_revision_date}</span><span>{tx("Our revision")}: {c.our_revision_date ?? "—"}</span>
                {c.flags.map((x) => <span key={x} className="px-2 rounded bg-amber-100 text-amber-800 text-xs">{x.replace(/_/g, " ")}</span>)}</div>
              {c.differences.map((d) => <p key={d.field} className="text-xs mt-1">{d.field}: {tx("supplier")} <b>{JSON.stringify(d.supplier)}</b> / {tx("ours")} <b>{JSON.stringify(d.ours)}</b></p>)}
            </div>
          ))}
        </section>
      )}
      {open && (
        <div role="dialog" aria-modal="true" aria-label={tx("Add a revision")} className="fixed inset-0 z-50 flex overflow-y-auto p-2 bg-black/40">
          <div className="bg-white rounded-xl shadow-xl w-full max-w-lg p-6 space-y-3 m-auto">
            <h2 className="font-semibold text-gray-800">{tx("Add a revision")}</h2>
            <div className="grid grid-cols-2 gap-3">
              <div><label htmlFor="sds-source" className="text-xs font-medium text-gray-600">{tx("Source")}</label>
                <select id="sds-source" className="mt-1 w-full border rounded-lg px-3 py-2" value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })}>
                  {SOURCES.filter((s) => subject === "product" || s !== "formulab").map((s) => <option key={s}>{s}</option>)}</select></div>
              <div><label htmlFor="sds-lang" className="text-xs font-medium text-gray-600">{tx("Language")}</label>
                <input id="sds-lang" className="mt-1 w-full border rounded-lg px-3 py-2" maxLength={10} value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })} /></div>
              <div><label htmlFor="sds-date" className="text-xs font-medium text-gray-600">{tx("Revision date")}</label>
                <input id="sds-date" type="date" className="mt-1 w-full border rounded-lg px-3 py-2" value={f.revision_date} onChange={(e) => setF({ ...f, revision_date: e.target.value })} /></div>
              <div><label htmlFor="sds-label" className="text-xs font-medium text-gray-600">{tx("Issuer's revision number")}</label>
                <input id="sds-label" className="mt-1 w-full border rounded-lg px-3 py-2" value={f.revision_label} onChange={(e) => setF({ ...f, revision_label: e.target.value })} /></div>
              <div><label htmlFor="sds-un" className="text-xs font-medium text-gray-600">{tx("UN number")}</label>
                <input id="sds-un" className="mt-1 w-full border rounded-lg px-3 py-2" value={f.un_number} onChange={(e) => setF({ ...f, un_number: e.target.value })} /></div>
              <div><label htmlFor="sds-hc" className="text-xs font-medium text-gray-600">{tx("Hazard class")}</label>
                <input id="sds-hc" className="mt-1 w-full border rounded-lg px-3 py-2" value={f.hazard_class} onChange={(e) => setF({ ...f, hazard_class: e.target.value })} /></div>
            </div>
            <label className="flex items-center gap-2"><input type="checkbox" checked={f.dangerous_goods} onChange={(e) => setF({ ...f, dangerous_goods: e.target.checked })} />{tx("Dangerous goods")}</label>
            <div><label htmlFor="sds-file" className="text-xs font-medium text-gray-600">{tx("Final SDS file (PDF)")}</label>
              <input id="sds-file" type="file" accept="application/pdf" className="mt-1 w-full text-sm" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></div>
            {err && <p role="alert" className="text-red-700">{err}</p>}
            <div className="flex gap-2 justify-end">
              <button onClick={() => setOpen(false)} className="px-4 py-2 border rounded-lg">{tx("Cancel")}</button>
              <button onClick={save} disabled={busy || !file || !f.revision_date} className="px-4 py-2 bg-indigo-700 text-white rounded-lg disabled:opacity-50">{busy ? tx("Saving…") : tx("Save")}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function SdsPage() {
  return <RequirePermission permission="quality.view"><Library /></RequirePermission>;
}
