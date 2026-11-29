"use client";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import {
  crmApi, CRMRecord, CRMStage, CRMActivity,
  fmtCurrency, STATUS_LABELS, STATUS_COLORS, TEMPERATURE_LABELS, TEMPERATURE_COLORS,
  ACTIVITY_TYPE_LABELS, ACTIVITY_RESULT_LABELS, LOSS_REASON_LABELS, WIN_REASON_LABELS,
} from "@/lib/crm_pipeline";
import { tx } from "@/lib/i18n/core";

type Tab = "overview" | "activities" | "products" | "competitors" | "close";

export default function RecordDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [record, setRecord] = useState<CRMRecord | null>(null);
  const [stages, setStages] = useState<CRMStage[]>([]);
  const [tab, setTab] = useState<Tab>("overview");
  const [loading, setLoading] = useState(true);

  // Close forms
  const [showWon, setShowWon] = useState(false);
  const [showLost, setShowLost] = useState(false);
  const [showConvert, setShowConvert] = useState(false);
  const [wonForm, setWonForm] = useState({ final_revenue: "", win_reason_code: "", competitor_name: "", narrative: "" });
  const [lostForm, setLostForm] = useState({ loss_reason_code: "", competitor_name: "", narrative: "" });
  const [convertForm, setConvertForm] = useState({ expected_revenue: "", expected_close_date: "", stage_id: "" });
  const [saving, setSaving] = useState(false);

  // Activity form
  const [showActivity, setShowActivity] = useState(false);
  const [actForm, setActForm] = useState({ activity_type: "CALL", subject: "", description: "", due_datetime: "", assigned_to: "" });

  const load = async () => {
    try {
      const [rec, stgs] = await Promise.all([crmApi.getRecord(id), crmApi.getStages(true)]);
      setRecord(rec);
      setStages(stgs);
    } catch (e) { console.error(e); }
    setLoading(false);
  };

  useEffect(() => { load(); }, [id]);

  const handleCloseWon = async () => {
    setSaving(true);
    try {
      const payload: Record<string, unknown> = { ...wonForm };
      if (wonForm.final_revenue) payload.final_revenue = parseFloat(wonForm.final_revenue);
      await crmApi.closeWon(id, payload);
      await load();
      setShowWon(false);
    } catch (e) { console.error(e); }
    setSaving(false);
  };

  const handleCloseLost = async () => {
    setSaving(true);
    try {
      await crmApi.closeLost(id, { ...lostForm });
      await load();
      setShowLost(false);
    } catch (e) { console.error(e); }
    setSaving(false);
  };

  const handleConvert = async () => {
    setSaving(true);
    try {
      const payload: Record<string, unknown> = { ...convertForm };
      if (convertForm.expected_revenue) payload.expected_revenue = parseFloat(convertForm.expected_revenue);
      else delete payload.expected_revenue;
      if (!convertForm.stage_id) delete payload.stage_id;
      if (!convertForm.expected_close_date) delete payload.expected_close_date;   // an empty date string is refused (422): no close date is allowed
      await crmApi.convert(id, payload);
      await load();
      setShowConvert(false);
    } catch (e) { console.error(e); }
    setSaving(false);
  };

  const handleAddActivity = async () => {
    setSaving(true);
    try {
      await crmApi.createActivity({ ...actForm, crm_record_id: id } as Parameters<typeof crmApi.createActivity>[0]);
      setShowActivity(false);
      setActForm({ activity_type: "CALL", subject: "", description: "", due_datetime: "", assigned_to: "" });
      await load();
    } catch (e) { console.error(e); }
    setSaving(false);
  };

  const handleCompleteActivity = async (actId: string) => {
    try {
      await crmApi.completeActivity(actId, { result_status: "COMPLETED" });
      await load();
    } catch (e) { console.error(e); }
  };

  const handleUpdateScore = async () => {
    try { await crmApi.updateScore(id); await load(); } catch (e) { console.error(e); }
  };

  if (loading) return <div className="p-6 text-gray-500">{tx("Loading…")}</div>;
  if (!record) return <div className="p-6 text-red-500">{tx("Record not found")}</div>;

  const tabs: { id: Tab; label: string }[] = [
    { id: "overview", label: tx("Overview") },
    { id: "activities", label: tx("Activities ({activities})", { activities: record.activities?.length || 0 }) },
    { id: "products", label: tx("Products ({interest_lines})", { interest_lines: record.interest_lines?.length || 0 }) },
    { id: "competitors", label: tx("Competitors ({competitors})", { competitors: record.competitors?.length || 0 }) },
    { id: "close", label: tx("Close Deal") },
  ];

  return (
    <div className="p-6 space-y-4">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Link href="/dashboard/crm" className="text-sm text-gray-400 hover:underline">CRM</Link>
            <span className="text-gray-300">/</span>
            <span className="text-sm text-gray-600">{record.company_name}</span>
          </div>
          <h1 className="text-2xl font-bold text-gray-900 mt-1">{record.company_name}</h1>
          <div className="flex items-center gap-3 mt-1">
            <span className="text-xs font-mono text-gray-500">{record.lead_code || record.opportunity_code}</span>
            <span className="px-2 py-0.5 rounded-full text-xs font-medium"
              style={{ background: STATUS_COLORS[record.status] + "22", color: STATUS_COLORS[record.status] }}>
              {STATUS_LABELS[record.status]}
            </span>
            <span className="px-2 py-0.5 rounded-full text-xs font-medium"
              style={{ background: TEMPERATURE_COLORS[record.temperature] + "22", color: TEMPERATURE_COLORS[record.temperature] }}>
              {TEMPERATURE_LABELS[record.temperature]}
            </span>
            <span className="text-xs text-gray-500">{record.record_type}</span>
          </div>
        </div>
        <div className="flex gap-2">
          {record.record_type === "LEAD" && record.status === "OPEN" && (
            <button onClick={() => setShowConvert(true)}
              className="px-3 py-1.5 text-sm bg-purple-600 text-white rounded-lg hover:bg-purple-700">
              {tx("Convert to Opportunity")}
            </button>
          )}
          <button onClick={() => setShowActivity(true)}
            className="px-3 py-1.5 text-sm border rounded-lg hover:bg-gray-50">
            {tx("+ Activity")}
          </button>
          <button onClick={handleUpdateScore}
            className="px-3 py-1.5 text-sm border rounded-lg hover:bg-gray-50">
            {tx("Update Score")}
          </button>
        </div>
      </div>

      {/* Tabs */}
      <div className="flex gap-1 border-b">
        {tabs.map(t => (
          <button key={t.id} onClick={() => setTab(t.id)}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
              tab === t.id ? "border-blue-600 text-blue-600" : "border-transparent text-gray-500 hover:text-gray-700"
            }`}>
            {t.label}
          </button>
        ))}
      </div>

      {/* Overview Tab */}
      {tab === "overview" && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="bg-white rounded-xl border shadow-sm p-4 space-y-3">
            <h2 className="font-semibold text-gray-800">{tx("Contact Details")}</h2>
            <div className="grid grid-cols-2 gap-2 text-sm">
              <div className="text-gray-500">{tx("Contact")}</div><div className="text-gray-800">{record.contact_person_name || "—"}</div>
              <div className="text-gray-500">{tx("Email")}</div><div className="text-gray-800">{record.contact_email || "—"}</div>
              <div className="text-gray-500">{tx("Phone")}</div><div className="text-gray-800">{record.contact_phone || "—"}</div>
              <div className="text-gray-500">{tx("Region")}</div><div className="text-gray-800">{record.region_id || "—"}</div>
              <div className="text-gray-500">{tx("Channel")}</div><div className="text-gray-800">{record.channel_id || "—"}</div>
            </div>
          </div>
          <div className="bg-white rounded-xl border shadow-sm p-4 space-y-3">
            <h2 className="font-semibold text-gray-800">{tx("Deal Details")}</h2>
            <div className="grid grid-cols-2 gap-2 text-sm">
              <div className="text-gray-500">{tx("Stage")}</div><div className="text-gray-800">{record.stage?.stage_name || "—"}</div>
              <div className="text-gray-500">{tx("Probability")}</div><div className="text-gray-800">{record.probability_pct ?? 0}%</div>
              <div className="text-gray-500">{tx("Expected Rev")}</div><div className="text-gray-800 font-semibold">{fmtCurrency(record.expected_revenue, record.currency)}</div>
              <div className="text-gray-500">{tx("Expected Margin")}</div><div className="text-gray-800">{fmtCurrency(record.expected_margin, record.currency)}</div>
              <div className="text-gray-500">{tx("Close Date")}</div><div className="text-gray-800">{record.expected_close_date || "—"}</div>
              <div className="text-gray-500">{tx("Next Action")}</div><div className="text-gray-800">{record.next_action_date || "—"}</div>
              <div className="text-gray-500">{tx("Rep")}</div><div className="text-gray-800">{record.assigned_rep_id || "—"}</div>
              <div className="text-gray-500">{tx("Lead Score")}</div>
              <div className="flex items-center gap-1">
                <div className="w-16 h-1.5 bg-gray-100 rounded-full overflow-hidden">
                  <div className="h-full bg-blue-500 rounded-full" style={{ width: `${record.lead_score}%` }} />
                </div>
                <span className="text-xs">{record.lead_score}/100</span>
              </div>
            </div>
          </div>
          {record.notes && (
            <div className="md:col-span-2 bg-white rounded-xl border shadow-sm p-4">
              <h2 className="font-semibold text-gray-800 mb-2">{tx("Notes")}</h2>
              <p className="text-sm text-gray-600 whitespace-pre-wrap">{record.notes}</p>
            </div>
          )}
          {record.win_loss && (
            <div className="md:col-span-2 bg-white rounded-xl border shadow-sm p-4">
              <h2 className="font-semibold text-gray-800 mb-2">{tx("Win/Loss Record")}</h2>
              <div className="grid grid-cols-2 gap-2 text-sm">
                <div className="text-gray-500">{tx("Result")}</div><div className="font-bold" style={{ color: record.win_loss.final_status === "WON" ? "#10B981" : "#EF4444" }}>{record.win_loss.final_status}</div>
                <div className="text-gray-500">{tx("Close Date")}</div><div>{record.win_loss.close_date || "—"}</div>
                <div className="text-gray-500">{tx("Final Revenue")}</div><div>{fmtCurrency(record.win_loss.final_revenue)}</div>
                <div className="text-gray-500">{tx("Reason")}</div>
                <div>{record.win_loss.win_reason_code ? WIN_REASON_LABELS[record.win_loss.win_reason_code] : record.win_loss.loss_reason_code ? LOSS_REASON_LABELS[record.win_loss.loss_reason_code] : "—"}</div>
                {record.win_loss.competitor_name && <><div className="text-gray-500">{tx("Competitor")}</div><div>{record.win_loss.competitor_name}</div></>}
                {record.win_loss.narrative && <><div className="text-gray-500 col-span-2">{tx("Narrative")}</div><div className="col-span-2 text-xs text-gray-600">{record.win_loss.narrative}</div></>}
              </div>
            </div>
          )}
          <DealJourney id={id} />
        </div>
      )}

      {/* Activities Tab */}
      {tab === "activities" && (
        <div className="space-y-3">
          <button onClick={() => setShowActivity(true)}
            className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded-lg hover:bg-blue-700">
            {tx("+ Log Activity")}
          </button>
          {(record.activities || []).length === 0 && <p className="text-sm text-gray-400">{tx("No activities yet")}</p>}
          <div className="space-y-2">
            {(record.activities || []).map(act => (
              <div key={act.id} className="bg-white rounded-xl border shadow-sm p-4 flex items-start gap-4">
                <div className="flex-shrink-0 w-10 h-10 rounded-full bg-blue-50 flex items-center justify-center text-blue-700 text-xs font-bold">
                  {ACTIVITY_TYPE_LABELS[act.activity_type]?.slice(0, 2).toUpperCase()}
                </div>
                <div className="flex-1">
                  <div className="font-medium text-gray-800 text-sm">{act.subject}</div>
                  <div className="text-xs text-gray-500 mt-0.5">
                    {ACTIVITY_TYPE_LABELS[act.activity_type]} · {act.result_status}
                    {act.due_datetime && tx(" · Due: {date}", { date: new Date(act.due_datetime).toLocaleDateString() })}
                  </div>
                  {act.description && <p className="text-xs text-gray-600 mt-1">{act.description}</p>}
                  {act.next_step && <p className="text-xs text-indigo-600 mt-1">{tx("Next:")} {act.next_step}</p>}
                </div>
                {act.result_status === "PLANNED" && (
                  <button onClick={() => handleCompleteActivity(act.id)}
                    className="text-xs text-green-600 hover:underline flex-shrink-0">{tx("Complete")}</button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Products Tab */}
      {tab === "products" && (
        <div className="space-y-3">
          <div className="bg-white rounded-xl border shadow-sm overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-gray-50 text-xs text-gray-600">
                  <th className="px-3 py-2 text-left">{tx("Item")}</th>
                  <th className="px-3 py-2 text-left">{tx("Brand")}</th>
                  <th className="px-3 py-2 text-left">{tx("Exp Qty")}</th>
                  <th className="px-3 py-2 text-left">{tx("Exp Value")}</th>
                  <th className="px-3 py-2 text-left">{tx("Competitor")}</th>
                  <th className="px-3 py-2 text-left">{tx("Comp Price")}</th>
                </tr>
              </thead>
              <tbody>
                {(record.interest_lines || []).length === 0 && (
                  <tr><td colSpan={6} className="px-3 py-6 text-center text-gray-400">{tx("No product interests")}</td></tr>
                )}
                {(record.interest_lines || []).map(line => (
                  <tr key={line.id} className="border-b">
                    <td className="px-3 py-2 text-gray-800">{line.item_name || line.item_id || "—"}</td>
                    <td className="px-3 py-2 text-gray-600 text-xs">{line.brand_id || "—"}</td>
                    <td className="px-3 py-2 text-gray-600">{line.expected_qty ?? "—"}</td>
                    <td className="px-3 py-2 text-gray-800">{fmtCurrency(line.expected_value)}</td>
                    <td className="px-3 py-2 text-xs text-gray-500">{line.competitive_brand || "—"}</td>
                    <td className="px-3 py-2 text-gray-600">{fmtCurrency(line.competitor_price)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Competitors Tab */}
      {tab === "competitors" && (
        <div className="space-y-3">
          {(record.competitors || []).length === 0 && <p className="text-sm text-gray-400">{tx("No competitors logged")}</p>}
          {(record.competitors || []).map(c => (
            <div key={c.id} className="bg-white rounded-xl border shadow-sm p-4">
              <div className="font-semibold text-gray-800">{c.competitor_name}</div>
              <div className="grid grid-cols-2 gap-2 text-sm mt-2">
                <div className="text-gray-500">{tx("Product")}</div><div>{c.competitor_product || "—"}</div>
                <div className="text-gray-500">{tx("Price")}</div><div>{fmtCurrency(c.competitor_price)}</div>
                <div className="text-gray-500">{tx("Risk")}</div><div>{c.risk_level || "—"}</div>
                {c.competitor_strength && <><div className="text-gray-500">{tx("Strength")}</div><div className="text-xs">{c.competitor_strength}</div></>}
                {c.competitor_weakness && <><div className="text-gray-500">{tx("Weakness")}</div><div className="text-xs">{c.competitor_weakness}</div></>}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Close Deal Tab */}
      {tab === "close" && record.status === "OPEN" && (
        <div className="space-y-4 max-w-lg">
          <p className="text-sm text-gray-600">{tx("Record the outcome of this")} {record.record_type.toLowerCase()}.</p>
          <div className="flex gap-3">
            <button onClick={() => { setShowWon(true); setShowLost(false); }}
              className="flex-1 py-3 bg-green-600 text-white rounded-xl font-semibold hover:bg-green-700">
              {tx("Mark as Won")}
            </button>
            <button onClick={() => { setShowLost(true); setShowWon(false); }}
              className="flex-1 py-3 bg-red-600 text-white rounded-xl font-semibold hover:bg-red-700">
              {tx("Mark as Lost")}
            </button>
          </div>
          <button onClick={() => crmApi.onHold(id).then(load)}
            className="w-full py-2 border-2 border-yellow-400 text-yellow-700 rounded-xl font-medium hover:bg-yellow-50">
            {tx("Put On Hold")}
          </button>
        </div>
      )}
      {tab === "close" && record.status !== "OPEN" && (
        <div className="space-y-3">
          <p className="text-sm text-gray-500">{tx("This record is")} {STATUS_LABELS[record.status]}.</p>
          {record.status !== "ARCHIVED" && (
            <button onClick={() => crmApi.reopen(id).then(load)}
              className="px-4 py-2 border rounded-lg text-sm hover:bg-gray-50">
              {tx("Reopen")}
            </button>
          )}
        </div>
      )}

      {/* Convert Modal */}
      {showConvert && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl p-6 w-full max-w-md space-y-3">
            <h2 className="font-semibold text-lg">{tx("Convert to Opportunity")}</h2>
            <input type="number" placeholder={tx("Expected Revenue")} value={convertForm.expected_revenue}
              onChange={e => setConvertForm(f => ({ ...f, expected_revenue: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <input type="date" value={convertForm.expected_close_date}
              onChange={e => setConvertForm(f => ({ ...f, expected_close_date: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <select value={convertForm.stage_id} onChange={e => setConvertForm(f => ({ ...f, stage_id: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm">
              <option value="">{tx("Select Stage")}</option>
              {stages.map(s => <option key={s.id} value={s.id}>{s.stage_name}</option>)}
            </select>
            <div className="flex gap-2 pt-1">
              <button onClick={handleConvert} disabled={saving}
                className="flex-1 bg-purple-600 text-white py-2 rounded-lg text-sm disabled:opacity-50">
                {saving ? tx("Converting…") : tx("Convert")}
              </button>
              <button onClick={() => setShowConvert(false)} className="flex-1 border rounded-lg py-2 text-sm">{tx("Cancel")}</button>
            </div>
          </div>
        </div>
      )}

      {/* Won Modal */}
      {showWon && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl p-6 w-full max-w-md space-y-3">
            <h2 className="font-semibold text-lg text-green-700">{tx("Mark as Won")}</h2>
            <input type="number" placeholder={tx("Final Revenue")} value={wonForm.final_revenue}
              onChange={e => setWonForm(f => ({ ...f, final_revenue: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <select value={wonForm.win_reason_code}
              onChange={e => setWonForm(f => ({ ...f, win_reason_code: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm">
              <option value="">{tx("Win Reason")}</option>
              {Object.entries(WIN_REASON_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <input placeholder={tx("Competitor (if any)")} value={wonForm.competitor_name}
              onChange={e => setWonForm(f => ({ ...f, competitor_name: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <textarea placeholder={tx("Narrative")} value={wonForm.narrative}
              onChange={e => setWonForm(f => ({ ...f, narrative: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" rows={2} />
            <div className="flex gap-2 pt-1">
              <button onClick={handleCloseWon} disabled={saving}
                className="flex-1 bg-green-600 text-white py-2 rounded-lg text-sm disabled:opacity-50">
                {saving ? tx("Saving…") : tx("Confirm Won")}
              </button>
              <button onClick={() => setShowWon(false)} className="flex-1 border rounded-lg py-2 text-sm">{tx("Cancel")}</button>
            </div>
          </div>
        </div>
      )}

      {/* Lost Modal */}
      {showLost && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl p-6 w-full max-w-md space-y-3">
            <h2 className="font-semibold text-lg text-red-700">{tx("Mark as Lost")}</h2>
            <select value={lostForm.loss_reason_code}
              onChange={e => setLostForm(f => ({ ...f, loss_reason_code: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm">
              <option value="">{tx("Loss Reason *")}</option>
              {Object.entries(LOSS_REASON_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <input placeholder={tx("Competitor (if any)")} value={lostForm.competitor_name}
              onChange={e => setLostForm(f => ({ ...f, competitor_name: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <textarea placeholder={tx("Narrative")} value={lostForm.narrative}
              onChange={e => setLostForm(f => ({ ...f, narrative: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" rows={2} />
            <div className="flex gap-2 pt-1">
              <button onClick={handleCloseLost} disabled={saving}
                className="flex-1 bg-red-600 text-white py-2 rounded-lg text-sm disabled:opacity-50">
                {saving ? tx("Saving…") : tx("Confirm Lost")}
              </button>
              <button onClick={() => setShowLost(false)} className="flex-1 border rounded-lg py-2 text-sm">{tx("Cancel")}</button>
            </div>
          </div>
        </div>
      )}

      {/* Add Activity Modal */}
      {showActivity && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl p-6 w-full max-w-md space-y-3">
            <h2 className="font-semibold text-lg">{tx("Log Activity")}</h2>
            <select value={actForm.activity_type}
              onChange={e => setActForm(f => ({ ...f, activity_type: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm">
              {Object.entries(ACTIVITY_TYPE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <input placeholder={tx("Subject *")} value={actForm.subject}
              onChange={e => setActForm(f => ({ ...f, subject: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <textarea placeholder={tx("Description")} value={actForm.description}
              onChange={e => setActForm(f => ({ ...f, description: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" rows={2} />
            <input type="datetime-local" placeholder={tx("Due Date/Time")} value={actForm.due_datetime}
              onChange={e => setActForm(f => ({ ...f, due_datetime: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <input placeholder={tx("Assigned To")} value={actForm.assigned_to}
              onChange={e => setActForm(f => ({ ...f, assigned_to: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <div className="flex gap-2 pt-1">
              <button onClick={handleAddActivity} disabled={saving || !actForm.subject}
                className="flex-1 bg-blue-600 text-white py-2 rounded-lg text-sm disabled:opacity-50">
                {saving ? tx("Saving…") : tx("Log Activity")}
              </button>
              <button onClick={() => setShowActivity(false)}
                className="flex-1 border rounded-lg py-2 text-sm">{tx("Cancel")}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// M45.S01.T024 deal-level web journey: website visits of the deal's contacts (only consented, identified visitors).
type JourneyEvent = { at: string; kind: string; name: string | null; path: string | null; email: string };
function DealJourney({ id }: { id: string }) {
  const [j, setJ] = useState<{ contacts: number; linked: number; first_touch: { source: string; campaign: string | null; at: string } | null; events: JourneyEvent[] } | null>(null);
  useEffect(() => { apiClient.get(`/api/v1/web-analytics/deal-journey/${id}`).then((r) => setJ(r.data)).catch(() => setJ(null)); }, [id]);
  if (!j) return null;  // no marketing/CRM-admin right → section hidden
  return (
    <div className="md:col-span-2 bg-white rounded-xl border shadow-sm p-4">
      <h2 className="font-semibold text-gray-800 mb-2">{tx("Website journey")}</h2>
      {j.linked === 0 ? <p className="text-xs text-gray-500">{tx("No website visits linked to this deal's")} {j.contacts} {tx("contact(s). Visits are linked only after marketing consent.")}</p> : <>
        {j.first_touch && <p className="text-xs">{tx("First touch:")} <b>{j.first_touch.source}</b>{j.first_touch.campaign ? ` / ${j.first_touch.campaign}` : ""} {tx("on")} {new Date(j.first_touch.at).toLocaleString()}</p>}
        <ul className="text-xs max-h-60 overflow-auto">{j.events.map((ev, i) => <li key={i}>{new Date(ev.at).toLocaleString()} · {ev.email} · {ev.kind}{ev.name ? `:${ev.name}` : ""} · {ev.path}</li>)}</ul></>}
    </div>
  );
}
