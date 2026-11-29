"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  crmApi, CRMRecord, CRMStage, fmtCurrency,
  STATUS_LABELS, STATUS_COLORS, TEMPERATURE_LABELS, TEMPERATURE_COLORS, SOURCE_LABELS,
} from "@/lib/crm_pipeline";
import { tx } from "@/lib/i18n/core";
import { CrmBulkEditBar } from "@/components/CrmBulkEditBar";
import { toggle, toggleAll } from "@/lib/crm_bulk";
import { useCrmCustomFields, CrmCustomFieldControls, crmCfHeaders, crmCfCells } from "@/components/CrmCustomFieldControls";

export default function LeadsPage() {
  const [records, setRecords] = useState<CRMRecord[]>([]);
  const [stages, setStages] = useState<CRMStage[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState("OPEN");
  const [tempFilter, setTempFilter] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({ company_name: "", contact_person_name: "", contact_email: "", contact_phone: "", source_type: "MANUAL", notes: "" });
  const [saving, setSaving] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);   // bulk edit (M52 G13)
  const cf = useCrmCustomFields();
  const cfParams = JSON.stringify(cf.params);

  const load = useCallback(() => {
    setLoading(true);
    Promise.all([
      crmApi.getLeads({ status: statusFilter || undefined, temperature: tempFilter || undefined, ...cf.params }),
      crmApi.getStages(true),
    ]).then(([recs, stgs]) => {
      setRecords(recs);
      setSelected((sel) => sel.filter((id) => recs.some((x) => x.id === id)));   // a filtered-out record is no longer selected
      setStages(stgs);
    }).catch(console.error).finally(() => setLoading(false));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, tempFilter, cfParams]);

  useEffect(() => { load(); }, [load]);

  const handleCreate = async () => {
    setSaving(true);
    try {
      await crmApi.createLead(form as Partial<CRMRecord>);
      setShowCreate(false);
      setForm({ company_name: "", contact_person_name: "", contact_email: "", contact_phone: "", source_type: "MANUAL", notes: "" });
      load();
    } catch (e) { console.error(e); }
    setSaving(false);
  };

  return (
    <div className="p-6 space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-bold text-gray-900">{tx("Leads")}</h1>
        <button onClick={() => setShowCreate(true)} className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded-lg hover:bg-blue-700">
          {tx("+ New Lead")}
        </button>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap gap-3 items-center">
        <select aria-label={tx("Status")} value={statusFilter} onChange={e => setStatusFilter(e.target.value)}
          className="text-sm border rounded-lg px-2 py-1.5">
          <option value="">{tx("All Statuses")}</option>
          {Object.entries(STATUS_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select aria-label={tx("Temperature")} value={tempFilter} onChange={e => setTempFilter(e.target.value)}
          className="text-sm border rounded-lg px-2 py-1.5">
          <option value="">{tx("All Temperatures")}</option>
          {Object.entries(TEMPERATURE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <span className="text-sm text-gray-500">{records.length} {tx("records")}</span>
      </div>
      <CrmCustomFieldControls cf={cf} />
      <CrmBulkEditBar ids={selected} onDone={load} onClear={() => setSelected([])} />

      {/* Table */}
      <div className="bg-white rounded-xl border shadow-sm overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b bg-gray-50 text-xs text-gray-600">
              <th className="px-3 py-2 text-left"><input type="checkbox" aria-label={tx("Select all")} checked={records.length > 0 && records.every((x) => selected.includes(x.id))}
                onChange={() => setSelected((sel) => toggleAll(sel, records.map((x) => x.id)))} /></th>
              <th className="px-3 py-2 text-left">{tx("Code")}</th>
              <th className="px-3 py-2 text-left">{tx("Company")}</th>
              <th className="px-3 py-2 text-left">{tx("Contact")}</th>
              <th className="px-3 py-2 text-left">{tx("Source")}</th>
              <th className="px-3 py-2 text-left">{tx("Stage")}</th>
              <th className="px-3 py-2 text-left">{tx("Temp")}</th>
              <th className="px-3 py-2 text-left">{tx("Score")}</th>
              <th className="px-3 py-2 text-left">{tx("Expected Rev")}</th>
              <th className="px-3 py-2 text-left">{tx("Status")}</th>
              {crmCfHeaders(cf)}
              <th className="px-3 py-2 text-left">{tx("Actions")}</th>
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr><td colSpan={11 + cf.columns.length} className="px-3 py-6 text-center text-gray-400">{tx("Loading…")}</td></tr>
            )}
            {!loading && records.length === 0 && (
              <tr><td colSpan={11 + cf.columns.length} className="px-3 py-6 text-center text-gray-400">{tx("No leads found")}</td></tr>
            )}
            {records.map(rec => (
              <tr key={rec.id} className="border-b hover:bg-gray-50">
                <td className="px-3 py-2"><input type="checkbox" aria-label={tx("Select {name}", { name: rec.company_name })} checked={selected.includes(rec.id)}
                  onChange={() => setSelected((sel) => toggle(sel, rec.id))} /></td>
                <td className="px-3 py-2 font-mono text-xs text-gray-500">{rec.lead_code || "—"}</td>
                <td className="px-3 py-2 font-medium text-gray-800">{rec.company_name}</td>
                <td className="px-3 py-2 text-gray-600">
                  <div>{rec.contact_person_name}</div>
                  <div className="text-xs text-gray-400">{rec.contact_phone}</div>
                </td>
                <td className="px-3 py-2 text-gray-500 text-xs">{SOURCE_LABELS[rec.source_type] || rec.source_type}</td>
                <td className="px-3 py-2 text-gray-600 text-xs">{rec.stage?.stage_name || "—"}</td>
                <td className="px-3 py-2">
                  <span className="px-2 py-0.5 rounded-full text-xs font-medium"
                    style={{ background: TEMPERATURE_COLORS[rec.temperature] + "22", color: TEMPERATURE_COLORS[rec.temperature] }}>
                    {TEMPERATURE_LABELS[rec.temperature]}
                  </span>
                </td>
                <td className="px-3 py-2">
                  <div className="flex items-center gap-1">
                    <div className="w-12 h-1.5 bg-gray-100 rounded-full overflow-hidden">
                      <div className="h-full bg-blue-500 rounded-full" style={{ width: `${rec.lead_score}%` }} />
                    </div>
                    <span className="text-xs text-gray-500">{rec.lead_score}</span>
                  </div>
                </td>
                <td className="px-3 py-2 text-gray-700">{fmtCurrency(rec.expected_revenue, rec.currency)}</td>
                <td className="px-3 py-2">
                  <span className="px-2 py-0.5 rounded-full text-xs font-medium"
                    style={{ background: STATUS_COLORS[rec.status] + "22", color: STATUS_COLORS[rec.status] }}>
                    {STATUS_LABELS[rec.status]}
                  </span>
                </td>
                {crmCfCells(cf, rec)}
                <td className="px-3 py-2">
                  <Link href={`/dashboard/crm/records/${rec.id}`}
                    className="text-blue-600 hover:underline text-xs">{tx("View")}</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Create Modal */}
      {showCreate && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl p-6 w-full max-w-md space-y-3">
            <h2 className="font-semibold text-lg">{tx("New Lead")}</h2>
            <input placeholder={tx("Company Name *")} value={form.company_name}
              onChange={e => setForm(f => ({ ...f, company_name: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <input placeholder={tx("Contact Person")} value={form.contact_person_name}
              onChange={e => setForm(f => ({ ...f, contact_person_name: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <input placeholder={tx("Email")} value={form.contact_email}
              onChange={e => setForm(f => ({ ...f, contact_email: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <input placeholder={tx("Phone")} value={form.contact_phone}
              onChange={e => setForm(f => ({ ...f, contact_phone: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" />
            <select aria-label={tx("Source")} value={form.source_type}
              onChange={e => setForm(f => ({ ...f, source_type: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm">
              {Object.entries(SOURCE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <textarea placeholder={tx("Notes")} value={form.notes}
              onChange={e => setForm(f => ({ ...f, notes: e.target.value }))}
              className="w-full border rounded-lg px-3 py-2 text-sm" rows={2} />
            <div className="flex gap-2 pt-1">
              <button onClick={handleCreate} disabled={saving || !form.company_name}
                className="flex-1 bg-blue-600 text-white py-2 rounded-lg text-sm hover:bg-blue-700 disabled:opacity-50">
                {saving ? tx("Saving…") : tx("Create Lead")}
              </button>
              <button onClick={() => setShowCreate(false)}
                className="flex-1 border rounded-lg py-2 text-sm hover:bg-gray-50">{tx("Cancel")}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
