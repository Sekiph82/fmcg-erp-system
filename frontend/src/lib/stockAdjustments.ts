// M60 D2-D4: handheld stock work (count, transfer, scrap, sample draw) and the manager approval inbox. Nothing is booked on entry:
// the API (POST /api/v1/stock-adjustments) queues an adjustment for the responsible manager.
import { apiFetch } from "@/lib/api";

export type AdjustmentReason = "COUNT" | "TRANSFER" | "SCRAP" | "SAMPLE_DRAW" | "LAB_SAMPLE" | "LAB_TRIAL" | "STABILITY";

export interface Adjustment {
  id: string; number: string; kind: string; reason_code: AdjustmentReason; stock_type: "PRODUCT" | "MATERIAL";
  item_id: string; item_code?: string; item_name?: string; warehouse_code?: string; location_code?: string | null;
  to_location_code?: string | null; lot_number?: string | null; uom: string; book_quantity: string; counted_quantity: string | null;
  quantity: string; delta: string; value_kes: string; level_required: number; status: string; reason: string; reference: string | null;
  source: string; requested_by_name?: string | null; requested_at: string | null; awaiting_role: string | null;
  rejected_reason: string | null; error: string | null;
}

export interface AdjustmentInput {
  reason_code: AdjustmentReason; item_type: "product" | "material"; item_id: string; warehouse_id: string; location_id?: string;
  to_location_id?: string; lot_id?: string; lot_number?: string; quantity: string; unit?: string; reason: string; reference?: string;
}

/** The wire unit of an ERP stock unit (null for pack units, which cannot be entered here). */
export const UNIT_OF: Record<string, string> = { PCS: "pcs", KG: "kg", G: "g", L: "L", ML: "mL" };
export const UNITS = ["kg", "g", "t", "L", "mL", "pcs"] as const;

async function errorText(res: Response): Promise<string> {
  try {
    const j = await res.json();
    const d = j?.detail;
    return typeof d === "string" ? d : d?.message ?? JSON.stringify(d ?? j);
  } catch {
    return `HTTP ${res.status}`;
  }
}

export const stockAdjustmentsApi = {
  async enter(body: AdjustmentInput): Promise<Adjustment | { status: "no_difference"; detail: string }> {
    const res = await apiFetch("/api/v1/stock-adjustments", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!res.ok) throw new Error(await errorText(res));
    return res.json();
  },
  async list(scope: "to_decide" | "mine" | "all" = "to_decide"): Promise<Adjustment[]> {
    const res = await apiFetch(`/api/v1/stock-adjustments?scope=${scope}`);
    if (!res.ok) throw new Error(await errorText(res));
    return res.json();
  },
  async decide(id: string, approve: boolean, note: string): Promise<Adjustment> {
    const res = await apiFetch(`/api/v1/stock-adjustments/${id}/decide`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ approve, note }) });
    if (!res.ok) throw new Error(await errorText(res));
    return res.json();
  },
};
