"use client";
import { useEffect, useState } from "react";
import { PipelineSelect } from "@/components/PipelineSelect";
import Link from "next/link";
import { crmApi, CRMRecord, CRMStage, fmtCurrency, TEMPERATURE_COLORS, STATUS_COLORS } from "@/lib/crm_pipeline";
import { tx } from "@/lib/i18n/core";

export default function PipelineBoardPage() {
  const [stages, setStages] = useState<CRMStage[]>([]);
  const [records, setRecords] = useState<CRMRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [movingId, setMovingId] = useState<string | null>(null);
  const [pipelineId, setPipelineId] = useState("");
  const [gateMsg, setGateMsg] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const [stgs, recs] = await Promise.all([
        crmApi.getStages(true, pipelineId),
        crmApi.getAllRecords({ status: "OPEN", limit: 500 }),
      ]);
      setStages(stgs);
      const ids = new Set(stgs.map((x) => x.id));
      setRecords(recs.filter((x) => !x.stage_id || ids.has(x.stage_id)));
    } catch (e) { console.error(e); }
    setLoading(false);
  };

  useEffect(() => { if (pipelineId) load(); }, [pipelineId]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleDrop = (e: React.DragEvent, targetStageId: string) => {
    e.preventDefault();
    return moveRecord(e.dataTransfer.getData("recordId"), targetStageId);
  };

  // Shared by drag-and-drop and the keyboard "Move to stage" select (WCAG 2.5.7 dragging alternative).
  const moveRecord = async (recordId: string, targetStageId: string) => {
    if (!recordId || movingId) return;
    const record = records.find(r => r.id === recordId);
    if (record?.access?.can_edit === false) return;
    setMovingId(recordId);
    try {
      await crmApi.updateRecord(recordId, { stage_id: targetStageId });
      setGateMsg(null);
      await load();
    } catch (err) {   // e.g. 409 stage gate: an unfinished playbook or approval (M43.S01.T010/T014/T016)
      const d = (err as { response?: { data?: { detail?: { message?: string } | string } } }).response?.data?.detail;
      setGateMsg(typeof d === "string" ? d : d?.message ?? tx("The deal could not be moved."));
    }
    setMovingId(null);
  };

  const recordsByStage = (stageId: string) =>
    records.filter(r => r.stage_id === stageId);

  const stageTotal = (stageId: string) =>
    recordsByStage(stageId).reduce((s, r) => s + (r.expected_revenue || 0), 0);

  // The pipeline selector must render while loading: it picks the default pipeline, which starts the first load.
  if (loading) return (
    <div className="p-6 space-y-4">
      <PipelineSelect value={pipelineId} onChange={setPipelineId} />
      <div className="text-gray-500">{tx("Loading pipeline…")}</div>
    </div>
  );

  return (
    <div className="p-6 space-y-4">
      <PipelineSelect value={pipelineId} onChange={setPipelineId} />
      {gateMsg && <p role="alert" className="text-sm text-amber-800 bg-amber-50 rounded px-2 py-1">{gateMsg}</p>}
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-bold text-gray-900">{tx("Pipeline Board")}</h1>
        <div className="flex gap-2">
          <Link href="/dashboard/crm/leads" className="text-sm text-blue-600 hover:underline">{tx("+ Lead")}</Link>
          <Link href="/dashboard/crm/opportunities" className="text-sm text-purple-600 hover:underline">{tx("+ Opportunity")}</Link>
        </div>
      </div>

      <div className="text-xs text-gray-400">{tx("Drag cards between stages to move records")}</div>

      {/* Kanban Board */}
      <div className="flex gap-4 overflow-x-auto pb-4" style={{ minHeight: "500px" }}>
        {stages.filter(s => s.stage_type !== "TERMINAL").map(stage => {
          const stageRecs = recordsByStage(stage.id);
          return (
            <div
              key={stage.id}
              className="flex-shrink-0 w-64 bg-gray-50 rounded-xl border"
              onDragOver={e => e.preventDefault()}
              onDrop={e => handleDrop(e, stage.id)}
            >
              {/* Column Header */}
              <div className="p-3 border-b" style={{ borderTop: `3px solid ${stage.color_code || "#6B7280"}` }}>
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-sm text-gray-800">{stage.stage_name}</span>
                  <span className="text-xs bg-white border rounded-full px-2 py-0.5 text-gray-600">
                    {stageRecs.length}
                  </span>
                </div>
                <div className="text-xs text-gray-500 mt-0.5">{fmtCurrency(stageTotal(stage.id))}</div>
              </div>

              {/* Cards */}
              <div className="p-2 space-y-2 min-h-[400px]">
                {stageRecs.map(rec => (
                  <div
                    key={rec.id}
                    draggable={rec.access?.can_edit !== false}
                    onDragStart={e => e.dataTransfer.setData("recordId", rec.id)}
                    className={`bg-white rounded-lg border shadow-sm p-3 transition-shadow ${rec.access?.can_edit === false ? "cursor-not-allowed opacity-80" : "cursor-grab hover:shadow-md"}`}
                  >
                    <div className="flex items-start justify-between gap-1">
                      <div className="font-medium text-xs text-gray-800 leading-snug">{rec.company_name}</div>
                      <div className="w-2 h-2 rounded-full flex-shrink-0 mt-1"
                        style={{ background: TEMPERATURE_COLORS[rec.temperature] }} />
                    </div>
                    <div className="text-xs text-gray-400 mt-0.5">
                      {rec.lead_code || rec.opportunity_code}
                    </div>
                    {rec.access?.view_only && (
                      <div title={rec.access.reason ?? tx("You can view this record but cannot modify it in this scope.")} className="mt-1 inline-flex rounded bg-gray-100 px-2 py-0.5 text-xs text-gray-600">
                        {tx("View only")}
                      </div>
                    )}
                    {rec.expected_revenue ? (
                      <div className="text-xs font-semibold text-indigo-700 mt-1">
                        {fmtCurrency(rec.expected_revenue, rec.currency)}
                      </div>
                    ) : null}
                    <div className="flex items-center justify-between mt-2">
                      <div className="text-xs text-gray-400">{rec.probability_pct ?? 0}%</div>
                      {rec.expected_close_date && (
                        <div className="text-xs text-gray-400">{rec.expected_close_date}</div>
                      )}
                    </div>
                    {rec.access?.can_edit !== false && (
                      <select aria-label={`${tx("Move to stage")}: ${rec.company_name}`} value={rec.stage_id ?? ""} disabled={!!movingId}
                        onChange={(e) => e.target.value && e.target.value !== rec.stage_id && moveRecord(rec.id, e.target.value)}
                        className="mt-2 w-full border rounded px-1 py-1 text-xs bg-white">
                        {!rec.stage_id && <option value="">{tx("Move to stage")}…</option>}
                        {stages.filter(st => st.stage_type !== "TERMINAL").map(st => <option key={st.id} value={st.id}>{st.stage_name}</option>)}
                      </select>
                    )}
                    <Link href={`/dashboard/crm/records/${rec.id}`}
                      className="block text-center text-xs text-blue-600 hover:underline mt-2 pt-1 border-t">
                      {tx("View")}
                    </Link>
                  </div>
                ))}
                {stageRecs.length === 0 && (
                  <div className="text-center text-xs text-gray-300 py-4">{tx("No records")}</div>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Summary Footer */}
      <div className="bg-white rounded-xl border shadow-sm p-4">
        <div className="text-xs text-gray-500 mb-2">{tx("Pipeline Summary")}</div>
        <div className="flex flex-wrap gap-4">
          <div>
            <span className="text-xs text-gray-400">{tx("Total Open")}</span>
            <div className="font-semibold text-gray-800">{records.length} {tx("records")}</div>
          </div>
          <div>
            <span className="text-xs text-gray-400">{tx("Pipeline Value")}</span>
            <div className="font-semibold text-gray-800">
              {fmtCurrency(records.reduce((s, r) => s + (r.expected_revenue || 0), 0))}
            </div>
          </div>
          <div>
            <span className="text-xs text-gray-400">{tx("Weighted Value")}</span>
            <div className="font-semibold text-indigo-700">
              {fmtCurrency(records.reduce((s, r) => s + (r.expected_revenue || 0) * (r.probability_pct || 0) / 100, 0))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
