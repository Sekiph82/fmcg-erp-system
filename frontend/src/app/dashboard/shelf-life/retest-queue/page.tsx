"use client";
import { EntityPicker } from "@/components/EntityPicker";
import { useEffect, useState } from "react";
import { shelfLifeApi, RetestRequest, RetestStatus } from "@/lib/shelfLife";
import { chainApi, errText, LotCoa } from "@/lib/formulabChain";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { ChainNav } from "@/components/formulab/ChainNav";
import { tx } from "@/lib/i18n/core";

const STATUS_BG: Record<RetestStatus, string> = {
  pending:    "bg-gray-100 text-gray-700",
  requested:  "bg-blue-100 text-blue-700",
  in_progress:"bg-amber-100 text-amber-700",
  passed:     "bg-green-100 text-green-700",
  failed:     "bg-red-100 text-red-700",
  cancelled:  "bg-gray-100 text-gray-500",
};

function RetestQueue() {
  const [queue, setQueue] = useState<RetestRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [showResult, setShowResult] = useState<RetestRequest | null>(null);
  const [saving, setSaving] = useState(false);

  const [form, setForm] = useState({ lot_id: "", reason: "", scheduled_date: "" });
  const [resultForm, setResultForm] = useState({ result_passed: true, result_notes: "", new_expiry_date: "", new_retest_date: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [lotId, setLotId] = useState("");
  const [coas, setCoas] = useState<LotCoa[] | null>(null);
  const [showCoa, setShowCoa] = useState(false);
  const blankCoa = { coa_number: "", issued_date: "", retest_date: "", expiry_date: "", notes: "" };
  const [coaForm, setCoaForm] = useState(blankCoa);
  const [rows, setRows] = useState([{ attribute: "", value: "", unit: "", spec_min: "", spec_max: "" }]);

  const load = () => {
    setLoading(true);
    shelfLifeApi.listRetestQueue().then(setQueue).catch(console.error).finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, []);
  const loadCoa = (id: string) => { setLotId(id); setCoas(null); if (id) chainApi.lotCoa(id).then(setCoas).catch((e) => setErr(errText(e))); };

  const handleCreate = async () => {
    if (!form.lot_id || !form.reason) return;
    setSaving(true);
    try {
      await shelfLifeApi.createRetestRequest({
        lot_id: form.lot_id,
        reason: form.reason,
        scheduled_date: form.scheduled_date || undefined,
      });
      setShowCreate(false);
      setForm({ lot_id: "", reason: "", scheduled_date: "" });
      load();
    } finally { setSaving(false); }
  };

  const handleResult = async () => {
    if (!showResult) return;
    setSaving(true);
    try {
      await shelfLifeApi.recordRetestResult(showResult.id, {
        result_passed: resultForm.result_passed,
        result_notes: resultForm.result_notes || undefined,
        new_expiry_date: resultForm.new_expiry_date || undefined,
        new_retest_date: resultForm.result_passed ? resultForm.new_retest_date : undefined,
      });
      setShowResult(null); setErr(null);
      setMsg(resultForm.result_passed ? tx("Retest passed: the lot is released with its new retest date.") : tx("Retest failed: the lot stays blocked."));
      load();
    } catch (e) { setErr(errText(e)); } finally { setSaving(false); }
  };

  const sweep = async () => {
    try {
      const r = await chainApi.retestSweep();
      setErr(null); setMsg(tx("Retest sweep done: {n} lots quarantined, {w} warned.", { n: String(r.quarantined.length), w: String(r.warned) })); load();
    } catch (e) { setErr(errText(e)); }
  };
  const saveCoa = async () => {
    setSaving(true);
    try {
      const results = rows.filter((r) => r.attribute && r.value).map((r) => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== "")));
      await chainApi.saveCoa(lotId, { ...Object.fromEntries(Object.entries(coaForm).filter(([, v]) => v !== "")), results });
      setShowCoa(false); setCoaForm(blankCoa); setRows([{ attribute: "", value: "", unit: "", spec_min: "", spec_max: "" }]);
      setErr(null); setMsg(tx("Certificate of analysis saved.")); loadCoa(lotId);
    } catch (e) { setErr(errText(e)); } finally { setSaving(false); }
  };

  return (
    <div className="p-6 space-y-6">
      <ChainNav />
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-gray-900">{tx("Lot CoA and retest queue")}</h1>
          <p className="text-sm text-gray-500">{queue.length} {tx("lots awaiting retest or in-progress")}</p>
        </div>
        <div className="flex gap-2">
          <button onClick={sweep} className="px-4 py-2 text-sm border border-blue-600 text-blue-700 rounded-lg hover:bg-blue-50">
            {tx("Run retest sweep now")}
          </button>
          <button onClick={() => setShowCreate(true)}
            className="px-4 py-2 text-sm bg-blue-600 text-white rounded-lg hover:bg-blue-700">
            {tx("+ Create Retest Request")}
          </button>
        </div>
      </div>
      {msg && <p role="status" className="text-sm text-indigo-700">{msg}</p>}
      {err && <p role="alert" className="text-sm text-red-700">{err}</p>}

      <section className="bg-white rounded-xl border border-gray-200 p-4 space-y-3" aria-labelledby="coa-h">
        <h2 id="coa-h" className="font-semibold text-gray-800">{tx("Supplier certificate of analysis per lot")}</h2>
        <p className="text-sm text-gray-500">{tx("The CoA states the retest date. When that date is reached the lot is quarantined automatically and a QC retest task opens.")}</p>
        <span className="text-xs font-medium text-gray-600">{tx("Lot")}</span><EntityPicker kind="lot" label={tx("Lot")} value={lotId} onChange={loadCoa} />
        {lotId && coas && coas.length === 0 && <p className="text-sm text-gray-500">{tx("No certificate captured for this lot yet.")}</p>}
        {coas?.map((c) => (
          <div key={c.id} className="border rounded-lg p-3 text-sm space-y-1" data-testid="coa-row">
            <div className="flex flex-wrap gap-3"><b>{c.coa_number || tx("(no number)")}</b>
              <span>{tx("Issued")}: {c.issued_date || "—"}</span><span>{tx("Retest date")}: <b>{c.retest_date || "—"}</b></span><span>{tx("Expiry")}: {c.expiry_date || "—"}</span></div>
            {c.results.length > 0 && <ul className="flex flex-wrap gap-2">{c.results.map((r) => (
              <li key={r.attribute} className={`px-2 py-0.5 rounded text-xs ${r.in_spec === false ? "bg-red-100 text-red-800" : "bg-green-100 text-green-800"}`}>
                {r.attribute}: {r.value}{r.unit ? ` ${r.unit}` : ""}{r.spec_min || r.spec_max ? ` (${r.spec_min ?? ""}–${r.spec_max ?? ""})` : ""}</li>))}</ul>}
          </div>
        ))}
        {lotId && <PermissionGuard permission="shelf_life.create"><button onClick={() => setShowCoa(true)}
          className="px-3 py-1.5 text-sm bg-indigo-700 text-white rounded-lg">{tx("Capture certificate of analysis")}</button></PermissionGuard>}
      </section>

      <div className="bg-white rounded-xl border border-gray-200 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-gray-50 text-xs uppercase text-gray-500">
            <tr>
              {[tx("Request #"),tx("Lot ID"),tx("Status"),tx("Reason"),tx("Scheduled Date"),tx("Assigned To"),tx("Action")].map(h => (
                <th key={h} className="px-4 py-3 text-left font-medium">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {loading ? (
              <tr><td colSpan={7} className="px-4 py-8 text-center text-gray-400">{tx("Loading…")}</td></tr>
            ) : queue.length === 0 ? (
              <tr><td colSpan={7} className="px-4 py-8 text-center text-gray-400">{tx("No lots in retest queue")}</td></tr>
            ) : queue.map(r => (
              <tr key={r.id} className="hover:bg-gray-50">
                <td className="px-4 py-3 font-mono text-xs font-medium text-blue-700">{r.request_number}</td>
                <td className="px-4 py-3 font-mono text-xs">{r.lot_id.slice(0,12)}…</td>
                <td className="px-4 py-3">
                  <span className={`px-2 py-0.5 rounded text-xs ${STATUS_BG[r.status]}`}>{r.status}</span>
                </td>
                <td className="px-4 py-3 text-gray-600 max-w-xs truncate">{r.reason}</td>
                <td className="px-4 py-3">{r.scheduled_date || "—"}</td>
                <td className="px-4 py-3 text-gray-400">{r.assigned_to_id ? r.assigned_to_id.slice(0,8) : "—"}</td>
                <td className="px-4 py-3">
                  {["requested","in_progress"].includes(r.status) && (
                    <button onClick={() => { setErr(null); setResultForm({ result_passed: true, result_notes: "", new_expiry_date: "", new_retest_date: "" }); setShowResult(r); }}
                      className="px-3 py-1 text-xs bg-green-600 text-white rounded hover:bg-green-700">
                      {tx("Record Result")}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Create Modal */}
      {showCreate && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl w-full max-w-md p-6 space-y-4">
            <h3 className="font-semibold text-gray-800">{tx("New Retest Request")}</h3>
            <div>
              <label className="text-xs font-medium text-gray-600">{tx("Lot")}</label>
              <EntityPicker kind="lot" label={tx("Lot")} value={form.lot_id} onChange={(id) => setForm((f) => ({ ...f, lot_id: id }))} />
            </div>
            <div>
              <label className="text-xs font-medium text-gray-600">{tx("Reason")}</label>
              <textarea rows={3} className="mt-1 w-full border rounded-lg px-3 py-2 text-sm"
                value={form.reason} onChange={e => setForm(f => ({ ...f, reason: e.target.value }))} />
            </div>
            <div>
              <label className="text-xs font-medium text-gray-600">{tx("Scheduled Date")}</label>
              <input type="date" className="mt-1 w-full border rounded-lg px-3 py-2 text-sm"
                value={form.scheduled_date} onChange={e => setForm(f => ({ ...f, scheduled_date: e.target.value }))} />
            </div>
            <div className="flex gap-2 justify-end">
              <button onClick={() => setShowCreate(false)} className="px-4 py-2 text-sm border rounded-lg">{tx("Cancel")}</button>
              <button onClick={handleCreate} disabled={saving}
                className="px-4 py-2 text-sm bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50">
                {saving ? tx("Creating…") : tx("Create")}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Result Modal */}
      {showResult && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl w-full max-w-md p-6 space-y-4">
            <h3 className="font-semibold text-gray-800">{tx("Record Retest Result —")} {showResult.request_number}</h3>
            <div className="flex gap-4">
              {[true, false].map(p => (
                <label key={String(p)} className="flex items-center gap-2 cursor-pointer">
                  <input type="radio" name="result" checked={resultForm.result_passed === p}
                    onChange={() => setResultForm(f => ({ ...f, result_passed: p }))} />
                  <span className={`text-sm font-medium ${p ? "text-green-700" : "text-red-700"}`}>
                    {p ? tx("Passed") : tx("Failed")}
                  </span>
                </label>
              ))}
            </div>
            <div>
              <label className="text-xs font-medium text-gray-600">{tx("Result Notes")}</label>
              <textarea rows={3} className="mt-1 w-full border rounded-lg px-3 py-2 text-sm"
                value={resultForm.result_notes}
                onChange={e => setResultForm(f => ({ ...f, result_notes: e.target.value }))} />
            </div>
            {resultForm.result_passed && (
              <>
                <div>
                  <label htmlFor="new-retest" className="text-xs font-medium text-gray-600">{tx("New retest date (required, in the future)")}</label>
                  <input id="new-retest" type="date" className="mt-1 w-full border rounded-lg px-3 py-2 text-sm"
                    value={resultForm.new_retest_date}
                    onChange={e => setResultForm(f => ({ ...f, new_retest_date: e.target.value }))} />
                </div>
                <div>
                  <label htmlFor="new-expiry" className="text-xs font-medium text-gray-600">{tx("New Expiry Date (if extended)")}</label>
                  <input id="new-expiry" type="date" className="mt-1 w-full border rounded-lg px-3 py-2 text-sm"
                    value={resultForm.new_expiry_date}
                    onChange={e => setResultForm(f => ({ ...f, new_expiry_date: e.target.value }))} />
                </div>
              </>
            )}
            {err && <p role="alert" className="text-sm text-red-700">{err}</p>}
            <div className="flex gap-2 justify-end">
              <button onClick={() => setShowResult(null)} className="px-4 py-2 text-sm border rounded-lg">{tx("Cancel")}</button>
              <button onClick={handleResult} disabled={saving || (resultForm.result_passed && !resultForm.new_retest_date)}
                className={`px-4 py-2 text-sm text-white rounded-lg disabled:opacity-50 ${resultForm.result_passed ? "bg-green-600 hover:bg-green-700" : "bg-red-600 hover:bg-red-700"}`}>
                {saving ? tx("Saving…") : (resultForm.result_passed ? tx("Record Pass") : tx("Record Fail"))}
              </button>
            </div>
          </div>
        </div>
      )}

      {showCoa && (
        <div role="dialog" aria-modal="true" aria-label={tx("Capture certificate of analysis")} className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 overflow-y-auto p-2">
          <div className="bg-white rounded-xl shadow-xl w-full max-w-lg p-6 space-y-3">
            <h3 className="font-semibold text-gray-800">{tx("Capture certificate of analysis")}</h3>
            {([["coa_number", tx("CoA number"), "text"], ["issued_date", tx("Issued"), "date"], ["retest_date", tx("Retest date"), "date"], ["expiry_date", tx("Expiry"), "date"]] as const).map(([k, label, type]) => (
              <div key={k}>
                <label htmlFor={`coa-${k}`} className="text-xs font-medium text-gray-600">{label}</label>
                <input id={`coa-${k}`} type={type} className="mt-1 w-full border rounded-lg px-3 py-2 text-sm" value={coaForm[k]}
                  onChange={(e) => setCoaForm((f) => ({ ...f, [k]: e.target.value }))} />
              </div>
            ))}
            <p className="text-xs font-medium text-gray-600">{tx("Measured values against the supplier specification")}</p>
            {rows.map((r, i) => (
              <div key={i} className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                {(["attribute", "value", "unit", "spec_min", "spec_max"] as const).map((k) => (
                  <input key={k} aria-label={`${tx(k === "attribute" ? "Attribute" : k === "value" ? "Value" : k === "unit" ? "Unit" : k === "spec_min" ? "Minimum" : "Maximum")} ${i + 1}`}
                    placeholder={tx(k === "attribute" ? "Attribute" : k === "value" ? "Value" : k === "unit" ? "Unit" : k === "spec_min" ? "Minimum" : "Maximum")}
                    className="border rounded-lg px-2 py-1.5 text-sm min-w-0" value={r[k]}
                    onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} />
                ))}
              </div>
            ))}
            <button type="button" className="text-sm text-indigo-700 underline"
              onClick={() => setRows((rs) => [...rs, { attribute: "", value: "", unit: "", spec_min: "", spec_max: "" }])}>{tx("+ Add value")}</button>
            {err && <p role="alert" className="text-sm text-red-700">{err}</p>}
            <div className="flex gap-2 justify-end">
              <button onClick={() => setShowCoa(false)} className="px-4 py-2 text-sm border rounded-lg">{tx("Cancel")}</button>
              <button onClick={saveCoa} disabled={saving} className="px-4 py-2 text-sm bg-indigo-700 text-white rounded-lg disabled:opacity-50">{saving ? tx("Saving…") : tx("Save")}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function RetestQueuePage() {
  return <RequirePermission permission="inventory.view"><RetestQueue /></RequirePermission>;
}
