// M60 G7b: typed calls for the FormuLab chain screens (lot CoA + retest, SDS, pilot batches, stability, claims, reconciliation).
import { apiClient } from "@/lib/api";

const R = "/api/v1/recipes";
const S = "/api/v1/shelf-life";

export type CoaResult = { attribute: string; value: string; unit?: string; spec_min?: string; spec_max?: string; in_spec?: boolean };
export type LotCoa = { id: string; lot_id: string; coa_number: string | null; issued_date: string | null; retest_date: string | null;
  expiry_date: string | null; results: CoaResult[]; notes: string | null };
export type SdsRow = { id: string; source: string; language: string; revision_no: number; revision_label: string | null; revision_date: string;
  review_due_date: string; review_overdue: boolean; status: string; document_id: string | null; file_name: string | null;
  dangerous_goods: boolean; un_number: string | null; hazard_class: string | null; content_sha256: string | null; note: string | null };
export type SdsCompare = { comparisons: { language: string; supplier_revision_date: string; our_revision_date: string | null; revision_gap_days: number | null;
  supplier_review_due: string; differences: { field: string; supplier: unknown; ours: unknown }[]; flags: string[] }[]; flags: string[] };
export type Measurement = { attribute: string; value: string; unit?: string; method?: string; spec_min?: string; spec_max?: string; in_spec?: boolean };
export type PilotRecord = { status: string; measurements: Measurement[]; scrap: { value: string; unit: string } | null; scrap_reason: string | null; notes: string | null };
export type PilotResult = { verdict: string; yield_pct: string; approved_at: string; production_order_no: string; notes: string | null;
  approver: { name: string; role: string } };
export type PilotGate = { release_id: string; pilot_passed: boolean; satisfied: boolean;
  pilot_results: { production_order_no: string; verdict: string; approved_at: string }[];
  waiver: { name: string; role: string; reason: string; at: string } | null };
export type PilotLimits = { max_mass_kg: string; max_count_pcs: string; is_default: boolean };
export type Stability = { id: string; study_id: string; status: string; has_open_critical_failure: boolean; reviewed_at: string; conclusion: string | null;
  shelf_life_days: number | null; conditions: unknown[]; formula_code?: string; version_number?: number; failure_types: string[];
  supersedes_study_id?: string | null; superseded?: boolean };
export type Claim = { claim: string; status: string; detail: string; conditions: string[]; version: number; withdrawn_at: string | null };
export type ClaimFlag = { id: string; product_id: string; claim: string; kind: string; surface: string; reference_type: string; reference_id: string;
  detail: string; status: string };
export type Finding = { id: string; kind: string; record_type: string; record_id: string; detail: Record<string, unknown>; status: string;
  first_seen_at: string; last_seen_at: string; alarmed_at: string | null; cleared_at: string | null };

const data = <T,>(p: Promise<{ data: T }>) => p.then((r) => r.data);

export const chainApi = {
  // lot CoA and retest
  lotCoa: (lotId: string) => data<LotCoa[]>(apiClient.get(`${S}/lots/${lotId}/coa`)),
  saveCoa: (lotId: string, body: Record<string, unknown>) => data<LotCoa>(apiClient.post(`${S}/lots/${lotId}/coa`, body)),
  retestSweep: () => data<{ quarantined: string[]; warned: number }>(apiClient.post(`${S}/retest-sweep`)),
  // SDS
  sdsList: (subject: "product" | "material", id: string, history: boolean) =>
    data<SdsRow[]>(apiClient.get(`${S}/sds`, { params: { [`${subject}_id`]: id, history } })),
  sdsCompare: (materialId: string) => data<SdsCompare>(apiClient.get(`${S}/sds/materials/${materialId}/compare`)),
  sdsSave: (body: Record<string, unknown>) => data<SdsRow>(apiClient.post(`${S}/sds`, body)),
  sdsReviewSweep: () => data<{ notified: number }>(apiClient.post(`${S}/sds/review-sweep`)),
  // pilot
  limits: () => data<PilotLimits>(apiClient.get(`${R}/pilot/limits`)),
  saveLimits: (b: { max_mass_kg: string; max_count_pcs: string }) => data<PilotLimits>(apiClient.put(`${R}/pilot/limits`, b)),
  gate: (recipeId: string) => data<PilotGate>(apiClient.get(`${R}/${recipeId}/pilot-gate`)),
  waive: (recipeId: string, reason: string) => data(apiClient.post(`${R}/${recipeId}/pilot-waiver`, { reason })),
  pilot: (orderId: string) => data<{ record: PilotRecord | null; result: PilotResult | null }>(apiClient.get(`${R}/pilot/${orderId}`)),
  saveMeasurements: (orderId: string, body: Record<string, unknown>) => data<PilotRecord>(apiClient.put(`${R}/pilot/${orderId}/measurements`, body)),
  approvePilot: (orderId: string, verdict: string, notes: string) => data<PilotResult>(apiClient.post(`${R}/pilot/${orderId}/approve`, { verdict, notes: notes || null })),
  // stability, claims
  stabilityOfRecipe: (id: string) => data<Stability[]>(apiClient.get(`${R}/${id}/stability`)),
  stabilityOfProduct: (id: string) => data<Stability[]>(apiClient.get(`${R}/product/${id}/stability`)),
  claims: (productId: string, withdrawn: boolean) => data<Claim[]>(apiClient.get(`${R}/product/${productId}/claims`, { params: { include_withdrawn: withdrawn } })),
  flags: (status: string) => data<ClaimFlag[]>(apiClient.get(`${R}/claims/flags`, { params: { status } })),
  resolveFlag: (id: string) => data(apiClient.post(`${R}/claims/flags/${id}/resolve`)),
  // reconciliation
  findings: (status: string) => data<Finding[]>(apiClient.get(`${R}/reconciliation`, { params: { status } })),
  runReconciliation: () => data<{ open: number; new_alarms: number; cleared: number }>(apiClient.post(`${R}/reconciliation/run`)),
  acknowledge: (id: string) => data(apiClient.post(`${R}/reconciliation/${id}/acknowledge`)),
};

export const errText = (e: unknown): string => {
  const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  if (typeof d === "string") return d;
  if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
  if (d && typeof d === "object" && typeof (d as { detail?: unknown }).detail === "string") return (d as { detail: string }).detail;   // {error, detail} of a 403
  return "Something went wrong.";
};
