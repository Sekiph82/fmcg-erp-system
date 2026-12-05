import { apiFetch } from "@/lib/api";
import { getLocale } from "@/lib/i18n/core";
const BASE = "/api/v1/pos";

export type POSSessionStatus = "OPEN" | "CLOSED";
export type POSPaymentMethod = "CASH" | "MPESA" | "CARD" | "SPLIT";
export type POSSaleStatus    = "COMPLETED" | "VOIDED" | "HELD" | "RELEASED";
export type POSTenderMethod  = "CASH" | "MPESA" | "CARD";

export interface POSSaleLineCreate {
  product_id:   string;
  qty:          number;
  unit_price:   number;
  discount_pct: number;
  discount_amount?: number;   // fixed discount for the whole line (M56.S02.T001)
  tax_rate:     number;
}

export interface POSSaleLine extends POSSaleLineCreate {
  id:           string;
  line_no:      number;
  returned_qty: number;
  product_name: string | null;
  product_sku:  string | null;
  line_total:   number;
}

export interface POSSale {
  id:             string;
  sale_no:        string;
  session_id:     string;
  cashier_id:     string | null;
  cashier_name:   string | null;
  customer_id:    string | null;
  customer_name:  string | null;
  payment_method: POSPaymentMethod;
  status:         POSSaleStatus;
  subtotal:       number;
  discount_total: number;
  tax_total:      number;
  sale_total:     number;
  amount_paid:    number | null;
  change_given:   number | null;
  mpesa_ref:      string | null;
  notes:          string | null;
  created_at:     string;
  sale_type:      "SALE" | "RETURN";
  original_sale_id: string | null;
  held_until:     string | null;
  lines:          POSSaleLine[];
  payments:       { method: POSTenderMethod; amount: number; reference: string | null }[];
  etims_status?:     string | null;
  etims_receipt_no?: string | null;
}

export interface POSTender {
  method: POSTenderMethod;
  amount: number;
  reference?: string;
  mpesa_transaction_id?: string;
}

export interface POSTenderTotals { sales: string; refunds: string; net: string; expected: string; counted?: string; variance?: string }

export interface POSReport {
  id: string; session_id: string; kind: "X" | "Z"; report_no: string; status: "FINAL" | "PENDING_APPROVAL" | "APPROVED";
  variance: string | null; created_by: string | null; approved_by: string | null; created_at: string | null;
  totals: {
    sales_count: number; returns_count: number; voids_count: number; gross_sales: string; returns_total: string; discounts: string;
    vat: string; opening_float: string; drops: string; payouts: string; tenders: Record<"CASH" | "MPESA" | "CARD", POSTenderTotals>;
  };
}

export interface POSScan {
  product_id: string; name: string; sku: string; unit_price: number; tax_rate: number;
  lot_number: string | null; expiry: string | null;
}

export interface POSSession {
  id:                 string;
  session_no:         string;
  cashier_id:         string | null;
  cashier_name:       string | null;
  register_id:        string;
  status:             POSSessionStatus;
  opened_at:          string;
  closed_at:          string | null;
  opening_float:      number;
  closing_cash:       number | null;
  expected_cash:      number | null;
  cash_difference:    number | null;
  total_sales:        number;
  total_transactions: number;
  notes:              string | null;
  created_at:         string;
}

export interface POSDashboard {
  today_sales_count:  number;
  today_sales_total:  number;
  today_cash_total:   number;
  today_mpesa_total:  number;
  today_card_total:   number;
  open_sessions:      number;
  avg_basket_value:   number | null;
}

async function req<T>(url: string, opts?: RequestInit): Promise<T> {
  const r = await apiFetch(url, opts);  // API origin + session refresh
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: r.statusText }));
    throw new Error(err.detail ?? r.statusText);
  }
  return r.json();
}

const json = (body: unknown, method = "POST") => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export async function printReceipt(saleId: string) {
  // 80 mm receipt PDF (eTIMS QR included) opened for the browser print dialog / ESC-POS printer driver
  const w = window.open("", "_blank");
  try {
    const url = URL.createObjectURL(await posApi.receiptPdf(saleId, getLocale()));
    if (w) w.location.href = url; else window.open(url, "_blank");
  } catch (e) {
    w?.close();
    throw e;
  }
}

export const posApi = {
  dashboard: () => req<POSDashboard>(`${BASE}/dashboard`),

  currentSession: () => req<POSSession | null>(`${BASE}/sessions/current`),
  listSessions: (status?: POSSessionStatus) => {
    const q = status ? `?status=${status}` : "";
    return req<POSSession[]>(`${BASE}/sessions${q}`);
  },
  openSession: (register_id: string, opening_float: number, warehouse_id?: string) =>
    req<POSSession>(BASE + "/sessions", json({ register_id, opening_float, warehouse_id: warehouse_id || undefined })),
  // M56.S02.T002 blind count: counted amounts only, the server computes expected and variance
  closeSession: (id: string, closing_cash: number, notes?: string, counted_mpesa?: number, counted_card?: number) =>
    req<POSSession>(`${BASE}/sessions/${id}/close`, json({ closing_cash, notes, counted_mpesa, counted_card })),
  cashMovement: (id: string, kind: "DROP" | "PAYOUT", amount: number, reason?: string) =>
    req<{ id: string }>(`${BASE}/sessions/${id}/cash-movements`, json({ kind, amount, reason })),
  xReport: (id: string) => req<POSReport>(`${BASE}/sessions/${id}/x-report`, { method: "POST" }),
  sessionReports: (id: string) => req<POSReport[]>(`${BASE}/sessions/${id}/reports`),
  pendingCashups: () => req<POSReport[]>(`${BASE}/reports/pending`),
  approveCashup: (id: string) => req<POSReport>(`${BASE}/reports/${id}/approve`, { method: "POST" }),
  receiptPdf: async (id: string, locale: string) => {
    const r = await apiFetch(`${BASE}/sales/${id}/receipt?locale=${locale}`, { method: "POST" });
    if (!r.ok) throw new Error((await r.json().catch(() => ({ detail: r.statusText }))).detail ?? r.statusText);
    return r.blob();
  },
  emailReceipt: (id: string, to: string, locale: string) =>
    req<{ sent_to: string }>(`${BASE}/sales/${id}/receipt/email`, json({ to, locale })),

  createSale: (body: {
    customer_id?: string;
    payment_method?: POSPaymentMethod;
    amount_paid?: number;
    mpesa_ref?: string;
    lines: POSSaleLineCreate[];
    payments?: POSTender[];
    held_sale_id?: string;
  }) => req<POSSale>(BASE + "/sales", json(body)),

  listSales: () => req<POSSale[]>(`${BASE}/sales`),
  voidSale: (id: string) => req<POSSale>(`${BASE}/sales/${id}/void`, { method: "POST" }),
  // M56.S02.T001
  holdSale: (lines: POSSaleLineCreate[]) => req<POSSale>(`${BASE}/sales/hold`, json({ lines })),
  listHeld: () => req<POSSale[]>(`${BASE}/sales/held`),
  discardHeld: (id: string) => apiFetch(`${BASE}/sales/held/${id}/discard`, { method: "POST" }),
  returnSale: (id: string, lines?: { line_id: string; qty: number }[]) =>
    req<POSSale>(`${BASE}/sales/${id}/return`, json({ lines })),
  stkPush: (phone: string, amount: number) => req<{ id: string; status: string }>(`${BASE}/mpesa/stk`, json({ phone, amount })),
  mpesaStatus: (id: string) => req<{ id: string; status: string; receipt: string | null }>(`${BASE}/mpesa/${id}`),
  scan: (code: string) => req<POSScan>(`${BASE}/scan?code=${encodeURIComponent(code)}`),
};

export function fmtKES(v: number) {
  return new Intl.NumberFormat("en-KE", { style: "currency", currency: "KES", minimumFractionDigits: 2 }).format(v);
}
