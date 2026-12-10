"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  maintenanceApi,
  MaintenancePrediction,
  MaintenancePredictionRisk,
  MaintenancePredictionStatus,
} from "@/lib/maintenance";
import { useMemo, useState } from "react";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { tx } from "@/lib/i18n/core";

const RISK_PILL: Record<MaintenancePredictionRisk, string> = {
  LOW: "bg-green-100 text-green-700 border-green-200",
  MEDIUM: "bg-amber-100 text-amber-700 border-amber-200",
  HIGH: "bg-orange-100 text-orange-700 border-orange-200",
  CRITICAL: "bg-red-100 text-red-700 border-red-200",
};

const STATUS_PILL: Record<MaintenancePredictionStatus, string> = {
  OPEN: "bg-blue-100 text-blue-700 border-blue-200",
  REVIEWED: "bg-indigo-100 text-indigo-700 border-indigo-200",
  WORK_ORDER_CREATED: "bg-green-100 text-green-700 border-green-200",
  DISMISSED: "bg-gray-100 text-gray-600 border-gray-200",
};

const STATUS_OPTIONS: Array<MaintenancePredictionStatus | ""> = ["", "OPEN", "REVIEWED", "WORK_ORDER_CREATED", "DISMISSED"];
const RISK_OPTIONS: Array<MaintenancePredictionRisk | ""> = ["", "LOW", "MEDIUM", "HIGH", "CRITICAL"];

function label(value?: string | null) {
  return value ? value.replace(/_/g, " ") : "-";
}

function formatDate(value?: string | null) {
  if (!value) return "-";
  return new Date(value).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}

function daysUntil(value: string) {
  const target = new Date(value).getTime();
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.ceil((target - today.getTime()) / 86_400_000);
}

function KpiCard({ label, value, sub, color }: { label: string; value: string | number; sub?: string; color?: string }) {
  return (
    <div className="bg-white rounded-lg border p-5">
      <p className="text-xs text-gray-500 uppercase tracking-wide">{label}</p>
      <p className={`text-2xl font-bold mt-1 ${color ?? "text-gray-900"}`}>{value}</p>
      {sub && <p className="text-xs text-gray-400 mt-1">{sub}</p>}
    </div>
  );
}

export default function PredictiveMaintenancePage() {
  const qc = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<MaintenancePredictionStatus | "">("OPEN");
  const [riskFilter, setRiskFilter] = useState<MaintenancePredictionRisk | "">("");
  const [horizonDays, setHorizonDays] = useState(30);
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});
  const [actionPrediction, setActionPrediction] = useState<MaintenancePrediction | null>(null);
  const [actionPlanId, setActionPlanId] = useState("");
  const [actionScheduledDate, setActionScheduledDate] = useState("");
  const [error, setError] = useState<string | null>(null);

  const predictionsQuery = useQuery<MaintenancePrediction[]>({
    queryKey: ["maintenance-predictions", statusFilter, riskFilter],
    queryFn: () => maintenanceApi.listPredictions({
      status: statusFilter || undefined,
      risk_level: riskFilter || undefined,
      limit: 150,
    }),
  });

  const actionPlansQuery = useQuery({
    queryKey: ["maintenance-pm-plans", actionPrediction?.asset_id],
    queryFn: () => maintenanceApi.listPMPlans({ asset_id: actionPrediction!.asset_id!, active_only: true }),
    enabled: Boolean(actionPrediction?.asset_id),
  });

  const generate = useMutation({
    mutationFn: () => maintenanceApi.generatePredictions(horizonDays),
    onSuccess: () => {
      setError(null);
      qc.invalidateQueries({ queryKey: ["maintenance-predictions"] });
    },
    onError: (err) => setError(err instanceof Error ? err.message : tx("Failed to generate predictions")),
  });

  const review = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "REVIEWED" | "DISMISSED" }) =>
      maintenanceApi.reviewPrediction(id, {
        status,
        review_notes: reviewNotes[id] || undefined,
      }),
    onSuccess: (_prediction, variables) => {
      setError(null);
      if (variables.status === "REVIEWED") setStatusFilter("REVIEWED");
      qc.invalidateQueries({ queryKey: ["maintenance-predictions"] });
    },
    onError: (err) => setError(err instanceof Error ? err.message : tx("Failed to review prediction")),
  });

  const createWorkOrder = useMutation({
    mutationFn: () => {
      if (!actionPrediction || !actionPlanId || !actionScheduledDate) {
        throw new Error(tx("Select an active maintenance plan and scheduled date."));
      }
      return maintenanceApi.createPredictionWorkOrder(actionPrediction.id, {
        plan_id: actionPlanId,
        scheduled_date: actionScheduledDate,
      });
    },
    onSuccess: () => {
      setError(null);
      setActionPrediction(null);
      setActionPlanId("");
      setActionScheduledDate("");
      qc.invalidateQueries({ queryKey: ["maintenance-predictions"] });
      qc.invalidateQueries({ queryKey: ["maintenance-work-orders"] });
    },
    onError: (err) => setError(err instanceof Error ? err.message : tx("Failed to plan maintenance work order")),
  });

  const predictions = useMemo(() => predictionsQuery.data ?? [], [predictionsQuery.data]);
  const summary = useMemo(() => {
    const open = predictions.filter((p) => p.status === "OPEN").length;
    const critical = predictions.filter((p) => p.risk_level === "CRITICAL" || p.risk_level === "HIGH").length;
    const dueSoon = predictions.filter((p) => daysUntil(p.predicted_failure_date) <= 14).length;
    const avgConfidence = predictions.length
      ? predictions.reduce((sum, p) => sum + p.confidence, 0) / predictions.length
      : 0;
    return { open, critical, dueSoon, avgConfidence };
  }, [predictions]);

  return (
    <RequirePermission permission="maintenance.view">
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{tx("Predictive Maintenance")}</h1>
          <p className="text-sm text-gray-500 mt-1">
            {tx("Rule-based failure predictions from IoT sensor trends, machine states, alerts, and breakdown history.")}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            aria-label={tx("Prediction horizon")}
            value={horizonDays}
            onChange={(event) => setHorizonDays(Number(event.target.value))}
            className="border border-gray-300 rounded-lg px-3 py-2 text-sm bg-white"
          >
            {[14, 30, 60, 90].map((days) => <option key={days} value={days}>{days} {tx("days")}</option>)}
          </select>
          <PermissionGuard permission="maintenance.predict">
          <button
            onClick={() => generate.mutate()}
            disabled={generate.isPending}
            className="px-4 py-2 text-sm font-medium bg-indigo-600 text-white rounded-lg hover:bg-indigo-700 disabled:opacity-50"
          >
            {generate.isPending ? tx("Analyzing...") : tx("Generate Predictions")}
          </button>
          </PermissionGuard>
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <KpiCard label={tx("Predictions")} value={predictions.length} sub="current filter" color="text-indigo-600" />
        <KpiCard label={tx("Open")} value={summary.open} sub="awaiting review" color={summary.open ? "text-blue-600" : "text-gray-700"} />
        <KpiCard label={tx("High Risk")} value={summary.critical} sub="high or critical" color={summary.critical ? "text-red-600" : "text-gray-700"} />
        <KpiCard label={tx("Avg Confidence")} value={`${(summary.avgConfidence * 100).toFixed(0)}%`} sub={`${summary.dueSoon} due within 14 days`} color="text-teal-600" />
      </div>

      <div className="bg-white rounded-lg border p-4 flex flex-wrap items-end gap-3">
        <div>
          <label className="block text-xs font-semibold text-gray-500 mb-1">{tx("Status")}</label>
          <select
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as MaintenancePredictionStatus | "")}
            className="border border-gray-300 rounded-lg px-3 py-2 text-sm bg-white"
          >
            {STATUS_OPTIONS.map((status) => <option key={status || "ALL"} value={status}>{status ? label(status) : tx("All statuses")}</option>)}
          </select>
        </div>
        <div>
          <label className="block text-xs font-semibold text-gray-500 mb-1">{tx("Risk")}</label>
          <select
            value={riskFilter}
            onChange={(event) => setRiskFilter(event.target.value as MaintenancePredictionRisk | "")}
            className="border border-gray-300 rounded-lg px-3 py-2 text-sm bg-white"
          >
            {RISK_OPTIONS.map((risk) => <option key={risk || "ALL"} value={risk}>{risk || tx("All risks")}</option>)}
          </select>
        </div>
        <button
          onClick={() => predictionsQuery.refetch()}
          disabled={predictionsQuery.isFetching}
          className="px-3 py-2 text-sm border border-gray-200 rounded-lg text-gray-600 hover:bg-gray-50 disabled:opacity-50"
        >
          {tx("Refresh")}
        </button>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-3 text-sm text-red-700">
          {error}
        </div>
      )}

      <div className="bg-white rounded-lg border overflow-hidden">
        <div className="px-5 py-3 border-b flex items-center justify-between">
          <h2 className="font-semibold text-gray-800">{tx("Prediction Queue")}</h2>
          {predictionsQuery.isFetching && <span className="text-xs text-gray-400">{tx("Refreshing...")}</span>}
        </div>
        {predictionsQuery.isLoading ? (
          <p className="px-5 py-8 text-center text-gray-400">{tx("Loading predictions...")}</p>
        ) : predictions.length === 0 ? (
          <p className="px-5 py-8 text-center text-gray-400">
            {tx("No predictions found. Run generation after IoT readings, machine state events, alerts, or breakdown history are available.")}
          </p>
        ) : (
          <div className="divide-y">
            {predictions.map((prediction) => {
              const dueDays = daysUntil(prediction.predicted_failure_date);
              const metrics = prediction.source_metrics?.metric_scores as Record<string, { trend_pct?: number; latest_avg?: number; readings?: number }> | undefined;
              return (
                <div key={prediction.id} className="p-5 space-y-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-semibold text-gray-900">
                          {prediction.asset_name ?? prediction.machine_name ?? prediction.machine_id}
                        </h3>
                        <span className="text-xs text-gray-400">{prediction.asset_no ?? prediction.machine_id}</span>
                        <span className={`text-xs px-2 py-0.5 rounded-full border font-medium ${RISK_PILL[prediction.risk_level]}`}>
                          {prediction.risk_level}
                        </span>
                        <span className={`text-xs px-2 py-0.5 rounded-full border font-medium ${STATUS_PILL[prediction.status]}`}>
                          {label(prediction.status)}
                        </span>
                      </div>
                      <p className="text-sm text-gray-600 mt-1">{prediction.failure_mode}</p>
                    </div>
                    <div className="text-right">
                      <p className={`text-xl font-bold ${dueDays <= 7 ? "text-red-600" : dueDays <= 14 ? "text-orange-600" : "text-gray-900"}`}>
                        {dueDays >= 0 ? tx("{dueDays}d", { dueDays }) : tx("Overdue")}
                      </p>
                      <p className="text-xs text-gray-400">{tx("Predicted")} {formatDate(prediction.predicted_failure_date)}</p>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                    <div className="lg:col-span-2">
                      <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1">{tx("Recommended Action")}</p>
                      <p className="text-sm text-gray-800">{prediction.recommended_action}</p>
                      <p className="text-xs text-gray-500 mt-2">{prediction.evidence_summary}</p>
                    </div>
                    <div>
                      <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1">{tx("Confidence")}</p>
                      <div className="h-2 bg-gray-100 rounded overflow-hidden">
                        <div className="h-full bg-indigo-500" style={{ width: `${Math.round(prediction.confidence * 100)}%` }} />
                      </div>
                      <p className="text-xs text-gray-500 mt-1">{(prediction.confidence * 100).toFixed(0)}%</p>
                    </div>
                  </div>

                  {metrics && Object.keys(metrics).length > 0 && (
                    <div className="flex flex-wrap gap-2">
                      {Object.entries(metrics).map(([metric, data]) => (
                        <span key={metric} className="text-xs px-2 py-1 rounded-full bg-gray-100 text-gray-700">
                          {metric}: {data.trend_pct?.toFixed(1)}{tx("% trend,")} {data.readings ?? 0} {tx("readings")}
                        </span>
                      ))}
                    </div>
                  )}

                  {prediction.status === "OPEN" && (
                    <PermissionGuard permission="maintenance.review_prediction">
                    <div data-testid="m52-maintenance-review-prediction" className="flex flex-col lg:flex-row gap-2">
                      <input
                        value={reviewNotes[prediction.id] ?? ""}
                        onChange={(event) => setReviewNotes((prev) => ({ ...prev, [prediction.id]: event.target.value }))}
                        className="flex-1 border border-gray-300 rounded-lg px-3 py-2 text-sm"
                        placeholder={tx("Review note")}
                      />
                      <button
                        onClick={() => review.mutate({ id: prediction.id, status: "REVIEWED" })}
                        disabled={review.isPending}
                        className="px-3 py-2 text-sm font-medium border border-indigo-200 text-indigo-700 rounded-lg hover:bg-indigo-50 disabled:opacity-50"
                      >
                        {tx("Mark Reviewed")}
                      </button>
                      <button
                        onClick={() => review.mutate({ id: prediction.id, status: "DISMISSED" })}
                        disabled={review.isPending}
                        className="px-3 py-2 text-sm font-medium border border-gray-300 text-gray-600 rounded-lg hover:bg-gray-50 disabled:opacity-50"
                      >
                        {tx("Dismiss")}
                      </button>
                    </div>
                    </PermissionGuard>
                  )}
                  {prediction.status === "REVIEWED" && !prediction.work_order_id && (
                    <PermissionGuard permission="maintenance.review_prediction">
                      <PermissionGuard permission="maintenance.create">
                        <button data-testid="m52-maintenance-create"
                          onClick={() => {
                            setActionPrediction(prediction);
                            setActionPlanId("");
                            setActionScheduledDate(prediction.predicted_failure_date);
                          }}
                          className="mt-3 px-3 py-2 text-sm font-medium bg-green-600 text-white rounded-lg hover:bg-green-700"
                        >
                          {tx("Plan PM work order")}
                        </button>
                      </PermissionGuard>
                    </PermissionGuard>
                  )}
                  {prediction.work_order_id && (
                    <p className="mt-3 text-xs text-green-700">{tx("Linked PM work order:")} {prediction.work_order_id}</p>
                  )}
                  {prediction.status === "WORK_ORDER_CREATED" && !prediction.work_order_id && (
                    <p className="mt-3 text-xs text-amber-700">{tx("Legacy status has no linked work order; reconcile this prediction before taking another action.")}</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
    {actionPrediction && (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
        <div className="w-full max-w-lg space-y-4 rounded-xl bg-white p-6 shadow-xl">
          <div>
            <h2 className="text-lg font-semibold text-gray-900">{tx("Plan maintenance action")}</h2>
            <p className="mt-1 text-sm text-gray-600">
              {actionPrediction.asset_name ?? actionPrediction.machine_name ?? actionPrediction.machine_id}: {actionPrediction.recommended_action}
            </p>
          </div>
          {!actionPrediction.asset_id ? (
            <p className="text-sm text-red-700">{tx("This prediction has no linked asset, so it cannot create a preventive work order.")}</p>
          ) : actionPlansQuery.isLoading ? (
            <p className="text-sm text-gray-500">{tx("Loading active plans…")}</p>
          ) : actionPlansQuery.isError ? (
            <p className="text-sm text-red-700">{tx("Active maintenance plans could not be loaded. Retry before scheduling work.")}</p>
          ) : (actionPlansQuery.data ?? []).length === 0 ? (
            <p className="text-sm text-amber-700">{tx("No active maintenance plan exists for this asset. Create a plan before scheduling work.")}</p>
          ) : (
            <>
              <div>
                <label className="mb-1 block text-xs font-medium text-gray-600">{tx("Active plan *")}</label>
                <select
                  value={actionPlanId}
                  onChange={(event) => setActionPlanId(event.target.value)}
                  className="w-full rounded border px-3 py-2 text-sm"
                >
                  <option value="">{tx("Select a plan…")}</option>
                  {(actionPlansQuery.data ?? []).map((plan) => (
                    <option key={plan.id} value={plan.id}>{plan.name}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-gray-600">{tx("Scheduled date *")}</label>
                <input
                  type="date"
                  value={actionScheduledDate}
                  onChange={(event) => setActionScheduledDate(event.target.value)}
                  className="w-full rounded border px-3 py-2 text-sm"
                />
              </div>
            </>
          )}
          <div className="flex justify-end gap-2">
            <button
              onClick={() => setActionPrediction(null)}
              className="rounded border px-3 py-2 text-sm text-gray-700"
            >
              {tx("Cancel")}
            </button>
            <button
              onClick={() => createWorkOrder.mutate()}
              disabled={!actionPlanId || !actionScheduledDate || createWorkOrder.isPending || !actionPrediction.asset_id || !(actionPlansQuery.data ?? []).length}
              className="rounded bg-green-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              {createWorkOrder.isPending ? tx("Planning…") : tx("Create PM work order")}
            </button>
          </div>
        </div>
      </div>
    )}
    </RequirePermission>
  );
}
