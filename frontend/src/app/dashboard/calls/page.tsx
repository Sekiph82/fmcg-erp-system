"use client";
import { EntityPicker } from "@/components/EntityPicker";
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { VoicePanel, CallTranscript, CoachingPanel } from "@/components/VoicePanel";
import { ContactCenterPanel } from "@/components/ContactCenterPanel";
import { TranscriptReview } from "@/components/TranscriptReview";
import { voipApi, CallLog, CallStats, OUTCOME_COLORS, fmtDuration } from "@/lib/voip";
import { tx } from "@/lib/i18n/core";

const BLANK_FORM = {
  phone_number: "", customer_id: "", direction: "OUTBOUND",
  outcome: "ANSWERED", duration_seconds: "", notes: "",
  follow_up_required: false, follow_up_date: "", tags: "",
  recording_consent: false, recording_url: "", consent_note: "",
};
const OUTCOMES = ["ANSWERED", "NO_ANSWER", "BUSY", "VOICEMAIL", "FAILED"];

export default function CallsPage() {
  const [calls, setCalls] = useState<CallLog[]>([]);
  const [stats, setStats] = useState<CallStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [filterOutcome, setFilterOutcome] = useState("");
  const [showLog, setShowLog] = useState(false);
  const [form, setForm] = useState({ ...BLANK_FORM });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [c, s] = await Promise.all([
        voipApi.listCalls(filterOutcome ? { outcome: filterOutcome } : undefined),
        voipApi.getStats(),
      ]);
      setCalls(c);
      setStats(s);
    } finally {
      setLoading(false);
    }
  }, [filterOutcome]);

  useEffect(() => { load(); }, [load]);

  const logCall = async () => {
    if (!form.phone_number) { setError(tx("Phone number required")); return; }
    setSaving(true); setError("");
    try {
      await voipApi.createCall({
        phone_number: form.phone_number,
        customer_id: form.customer_id || null,
        direction: form.direction,
        outcome: form.outcome,
        duration_seconds: form.duration_seconds ? parseInt(form.duration_seconds) : null,
        notes: form.notes || null,
        follow_up_required: form.follow_up_required,
        follow_up_date: form.follow_up_date || null,
        tags: form.tags || null,
        recording_consent: form.recording_consent,
        recording_url: form.recording_consent && form.recording_url ? form.recording_url : null,
        consent_note: form.recording_consent && form.consent_note ? form.consent_note : null,
      });
      setShowLog(false);
      setForm({ ...BLANK_FORM });
      await load();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setError(typeof d === "string" ? d : tx("Failed to log call — check the phone number and recording link (https)."));
    } finally {
      setSaving(false);
    }
  };

  // Click-to-call: no telephony provider is connected, so the phone/softphone dials a tel: link and the call is logged as DIALED.
  const dial = async (c: CallLog) => {
    try {
      const r = await voipApi.clickToCall({ phone_number: c.phone_number, customer_id: c.customer_id ?? null });
      if (r.dial) window.location.href = r.dial;   // null: the voice provider is ringing the rep's phone, then the customer
      await load();
    } catch { setError(tx("Could not start the call")); }
  };
  const analyse = async (c: CallLog) => {   // conversation insights (M36.S05.T004)
    try { await apiClient.post(`/api/v1/conversation-intel/call/${c.id}/analyse`); setError(""); window.location.href = "/dashboard/crm?tab=insights"; }
    catch (e: unknown) { const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail; setError(typeof d === "string" ? d : tx("Could not analyse this call.")); }
  };
  const setOutcome = async (c: CallLog, outcome: string) => {
    try { await voipApi.updateCall(c.id, { outcome }); await load(); }   // server flags failed calls for follow-up
    catch { setError(tx("Only the person who made this call can set its outcome.")); }
  };

  return (
    <div className="p-4 sm:p-6 space-y-5">
      <VoicePanel />
      <ContactCenterPanel />
      <CoachingPanel />
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-xl font-bold text-gray-900">{tx("Call Center")}</h1>
          <p className="text-xs text-gray-500 mt-0.5">{tx("Log and track sales calls, follow-ups, and call performance.")}</p>
        </div>
        <button onClick={() => { setShowLog(true); setError(""); }}
          className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700">
          {tx("📞 Log Call")}
        </button>
      </div>

      {stats && (
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          {[
            { label: tx("Total Calls"), value: stats.total_calls, color: "text-gray-700" },
            { label: tx("Answered"), value: stats.answered_calls, color: "text-green-600" },
            { label: tx("Answer Rate"), value: `${stats.answer_rate}%`, color: stats.answer_rate >= 70 ? "text-green-600" : "text-amber-600" },
            { label: tx("Follow-ups"), value: stats.follow_ups_pending, color: "text-red-600" },
            { label: tx("Avg Duration"), value: fmtDuration(stats.avg_duration_seconds), color: "text-blue-600" },
          ].map(s => (
            <div key={s.label} className="bg-white border rounded-lg p-3 shadow-sm">
              <p className="text-xs text-gray-500">{s.label}</p>
              <p className={`text-lg font-bold mt-1 ${s.color}`}>{loading ? "—" : s.value}</p>
            </div>
          ))}
        </div>
      )}

      {stats?.by_outcome && Object.keys(stats.by_outcome).length > 0 && (
        <div className="bg-white border rounded-lg p-4 shadow-sm">
          <h3 className="text-xs font-semibold text-gray-600 mb-3">{tx("Calls by Outcome")}</h3>
          <div className="flex gap-3 flex-wrap">
            {Object.entries(stats.by_outcome).map(([outcome, count]) => (
              <div key={outcome}
                className={`flex items-center gap-2 rounded-full px-3 py-1.5 ${OUTCOME_COLORS[outcome] ?? "bg-gray-100 text-gray-600"}`}>
                <span className="text-xs font-medium">{outcome.replace("_", " ")}</span>
                <span className="text-xs font-bold">{count}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {error && !showLog && <p role="alert" className="text-xs text-red-600">{error}</p>}
      <div className="flex gap-2 flex-wrap">
        {["", "DIALED", ...OUTCOMES].map(o => (
          <button key={o}
            onClick={() => setFilterOutcome(o)}
            className={`rounded-full px-3 py-1 text-xs font-medium border transition-colors ${
              filterOutcome === o
                ? "bg-blue-600 text-white border-blue-600"
                : "bg-white text-gray-600 border-gray-300 hover:border-blue-400"
            }`}>
            {o || tx("All")}
          </button>
        ))}
        <span className="text-xs text-gray-500 self-center">{calls.length} {tx("calls")}</span>
      </div>

      {loading ? (
        <p className="text-sm text-gray-500">{tx("Loading…")}</p>
      ) : calls.length === 0 ? (
        <div className="bg-white border rounded-lg p-10 text-center text-gray-400">
          <p className="text-2xl mb-2">📞</p>
          <p className="text-sm">{tx("No calls logged yet.")}</p>
        </div>
      ) : (
        <div className="bg-white border rounded-lg shadow-sm overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                {[tx("Ref"), tx("Direction"), tx("Phone"), tx("Customer"), tx("Agent"), tx("Duration"), tx("Outcome"), tx("Follow-up"), tx("Recording"), tx("Notes")].map(h => (
                  <th key={h} className="px-4 py-2 text-left text-xs font-semibold text-gray-600">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y">
              {calls.map(c => (
                <tr key={c.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3 font-mono text-xs text-gray-500">{c.call_ref}</td>
                  <td className="px-4 py-3 text-xs">
                    <span className={`rounded px-1.5 py-0.5 ${c.direction === "INBOUND" ? "bg-blue-50 text-blue-600" : "bg-green-50 text-green-600"}`}>
                      {c.direction === "INBOUND" ? tx("↓ IN") : tx("↑ OUT")}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-xs font-mono text-gray-700 whitespace-nowrap">{c.phone_number}
                    <button onClick={() => dial(c)} aria-label={tx("Call {phone_number}", { phone_number: c.phone_number })} title={tx("Call")}
                      className="ml-2 rounded border px-1.5 py-0.5 text-[11px] text-blue-700 hover:bg-blue-50">{tx("📞 Call")}</button></td>
                  <td className="px-4 py-3 text-xs text-gray-700">{c.customer_name ?? "—"}</td>
                  <td className="px-4 py-3 text-xs text-gray-500">{c.agent_name ?? "—"}</td>
                  <td className="px-4 py-3 text-xs text-gray-600">{fmtDuration(c.duration_seconds)}</td>
                  <td className="px-4 py-3">
                    {c.outcome === "DIALED" ? (
                      <select aria-label={tx("Call outcome")} defaultValue="" onChange={e => e.target.value && setOutcome(c, e.target.value)}
                        className="text-xs border rounded px-1 py-0.5">
                        <option value="">{tx("Dialed — set outcome")}</option>
                        {OUTCOMES.map(o => <option key={o} value={o}>{o.replace("_", " ")}</option>)}
                      </select>
                    ) : c.outcome ? (
                      <span className={`text-xs rounded-full px-2 py-0.5 ${OUTCOME_COLORS[c.outcome] ?? "bg-gray-100 text-gray-600"}`}>
                        {c.outcome.replace("_", " ")}
                      </span>
                    ) : "—"}
                  </td>
                  <td className="px-4 py-3 text-xs">
                    {c.follow_up_required ? (
                      <span className="text-red-600 font-medium">{c.follow_up_date ?? tx("Yes")}</span>
                    ) : <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-4 py-3 text-xs">
                    {c.recording_url ? <a href={c.recording_url} target="_blank" rel="noopener noreferrer" className="text-blue-700 underline">{tx("Listen")}</a>
                      : <span className="text-gray-300">{c.recording_consent ? "—" : tx("No consent")}</span>}
                    {c.has_transcript && c.recording_consent && (
                      <button onClick={() => analyse(c)} className="ml-2 text-xs text-indigo-700 underline">{tx("Analyse")}</button>)}
                    {c.recording_url && <details className="mt-1"><summary className="cursor-pointer text-indigo-700">{tx("Transcript")}</summary><CallTranscript callId={c.id} /><TranscriptReview callId={c.id} hasConsentedRecording={!!c.recording_consent} /></details>}
                  </td>
                  <td className="px-4 py-3 text-xs text-gray-500 max-w-xs truncate">{c.notes ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {showLog && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4">
          <div className="bg-white rounded-xl shadow-2xl w-full max-w-md max-h-[90vh] overflow-y-auto">
            <div className="px-6 py-4 border-b flex items-center justify-between">
              <h2 className="text-base font-semibold">{tx("Log Call")}</h2>
              <button onClick={() => setShowLog(false)} className="text-gray-400 text-xl">×</button>
            </div>
            <div className="p-6 space-y-3">
              {error && <p className="text-xs text-red-500 bg-red-50 border border-red-200 rounded px-3 py-2">{error}</p>}
              <div className="grid grid-cols-2 gap-3">
                {[
                  { label: tx("Phone Number *"), key: "phone_number", placeholder: "+254712345678", col: 2 },
                  { label: tx("Duration (seconds)"), key: "duration_seconds", type: "number", placeholder: "0", col: 1 },
                  { label: tx("Follow-up Date"), key: "follow_up_date", type: "date", col: 1 },
                  { label: tx("Tags"), key: "tags", placeholder: tx("sales, cold-call"), col: 2 },
                ].map(f => (
                  <div key={f.key} className={f.col === 2 ? "col-span-2" : ""}>
                    <label className="block text-xs font-medium text-gray-600 mb-1">{f.label}</label>
                    <input aria-label={f.label} type={f.type ?? "text"} placeholder={f.placeholder}
                      value={(form as unknown as Record<string, string>)[f.key] ?? ""}
                      onChange={e => setForm(p => ({ ...p, [f.key]: e.target.value }))}
                      className="w-full border rounded px-3 py-2 text-sm focus:ring-1 focus:ring-blue-500 outline-none"
                    />
                  </div>
                ))}
                <div className="col-span-2">
                  <label className="block text-xs font-medium text-gray-600 mb-1">{tx("Customer (optional)")}</label>
                  <EntityPicker kind="customer" label={tx("Customer")} value={form.customer_id} onChange={id => setForm(p => ({ ...p, customer_id: id }))} />
                </div>
                {[
                  { label: tx("Direction"), key: "direction", options: ["OUTBOUND", "INBOUND"] },
                  { label: tx("Outcome"), key: "outcome", options: OUTCOMES },
                ].map(f => (
                  <div key={f.key}>
                    <label className="block text-xs font-medium text-gray-600 mb-1">{f.label}</label>
                    <select aria-label={f.label} value={(form as unknown as Record<string, string>)[f.key]}
                      onChange={e => setForm(p => ({ ...p, [f.key]: e.target.value }))}
                      className="w-full border rounded px-3 py-2 text-sm focus:ring-1 focus:ring-blue-500 outline-none">
                      {f.options.map(o => <option key={o} value={o}>{o.replace("_", " ")}</option>)}
                    </select>
                  </div>
                ))}
                <div className="col-span-2">
                  <label className="block text-xs font-medium text-gray-600 mb-1">{tx("Notes")}</label>
                  <textarea aria-label={tx("Notes")} value={form.notes}
                    onChange={e => setForm(p => ({ ...p, notes: e.target.value }))}
                    rows={3} placeholder={tx("Call summary…")}
                    className="w-full border rounded px-3 py-2 text-sm focus:ring-1 focus:ring-blue-500 outline-none resize-none"
                  />
                </div>
              </div>
              <label className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                <input type="checkbox" checked={form.follow_up_required}
                  onChange={e => setForm(p => ({ ...p, follow_up_required: e.target.checked }))}
                  className="h-4 w-4 rounded border-gray-300 text-blue-600"
                />
                {tx("Follow-up required")}
              </label>
              <label className="flex items-start gap-2 text-sm text-gray-700 cursor-pointer">
                <input type="checkbox" checked={form.recording_consent}
                  onChange={e => setForm(p => ({ ...p, recording_consent: e.target.checked }))}
                  className="h-4 w-4 mt-0.5 rounded border-gray-300 text-blue-600"
                />
                <span>{tx("The other person agreed to this call being recorded")}
                  <span className="block text-xs text-gray-500">{tx("Required before a recording can be attached. Recordings are deleted after the retention period.")}</span></span>
              </label>
              {form.recording_consent && (
                <div className="space-y-2">
                  <input aria-label={tx("Recording link")} placeholder={tx("Recording link (https://…)")} value={form.recording_url}
                    onChange={e => setForm(p => ({ ...p, recording_url: e.target.value }))}
                    className="w-full border rounded px-3 py-2 text-sm focus:ring-1 focus:ring-blue-500 outline-none" />
                  <input aria-label={tx("How consent was given")} placeholder={tx("How consent was given (e.g. verbal at call start)")} maxLength={300}
                    value={form.consent_note} onChange={e => setForm(p => ({ ...p, consent_note: e.target.value }))}
                    className="w-full border rounded px-3 py-2 text-sm focus:ring-1 focus:ring-blue-500 outline-none" />
                </div>
              )}
            </div>
            <div className="px-6 pb-5 flex gap-3">
              <button onClick={logCall} disabled={saving}
                className="flex-1 rounded bg-blue-600 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50">
                {saving ? tx("Logging…") : tx("Log Call")}
              </button>
              <button onClick={() => setShowLog(false)}
                className="flex-1 rounded border py-2 text-sm text-gray-600 hover:bg-gray-50">
                {tx("Cancel")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
