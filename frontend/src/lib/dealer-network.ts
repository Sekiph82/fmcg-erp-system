import { apiClient } from "./api";

const B = "/api/v1/dealer-network";
export interface Tier { id: string; code: string; name: string; price_list_id: string | null; is_active: boolean }
export interface Dealer { id: string; code: string; name: string; region?: string; territory?: string; status: string; tier_id: string | null; tier_name: string | null;
  customer_id: string | null; retailers: number; open_orders: number }
export interface RetailerRow { customer_id: string; code: string; name: string; region?: string; city?: string; distributor_id: string | null }
export interface Suggestion { id: string; name: string; region?: string; territory?: string }
export interface Guide { product_id: string; sku: string; name: string; rrp: number | null; price_floor: number | null }
export interface StockRow { distributor_id: string; distributor_name: string; sku: string; name: string; on_hand: number; reserved: number; available: number;
  received_from_company?: number; sold_to_retailers?: number }
export interface SellOut { name: string; sku?: string; orders: number; quantity: number; value: number }

export interface MpesaAccount { configured: boolean; ready: boolean; kind?: "till" | "paybill"; shortcode?: string; till_number?: string | null; account_rule?: string;
  environment?: string; is_active?: boolean; credentials?: Record<string, boolean>; c2b_registered_at?: string | null;
  urls?: { stk_callback: string; c2b_validation: string; c2b_confirmation: string } | null; company_paybill: { shortcode: string | null; account: string | null } }
export interface MpesaPayment { id: string; direction: string; channel: string; status: string; match_status: string; receipt: string | null; amount: number | null;
  applied: number; bill_ref: string | null; review_status: string; review_note: string | null; dealer?: string | null; paid_at: string | null }
export interface MpesaAccountIn { kind: string; shortcode: string; till_number?: string | null; account_rule: string; environment: string;
  consumer_key?: string; consumer_secret?: string; passkey?: string; is_active: boolean; rotate_token?: boolean }

export const dealerApi = {
  tiers: () => apiClient.get<Tier[]>(`${B}/tiers`).then((r) => r.data),
  createTier: (d: { code: string; name: string; price_list_id?: string | null }) => apiClient.post<Tier>(`${B}/tiers`, d).then((r) => r.data),
  dealers: () => apiClient.get<Dealer[]>(`${B}/dealers`).then((r) => r.data),
  setDealer: (id: string, d: { tier_id: string | null; customer_id: string | null }) => apiClient.put(`${B}/dealers/${id}`, d).then((r) => r.data),
  retailers: (params: { unassigned?: boolean; search?: string }) => apiClient.get<RetailerRow[]>(`${B}/retailers`, { params }).then((r) => r.data),
  suggest: (customerId: string) => apiClient.get<Suggestion[]>(`${B}/suggest/${customerId}`).then((r) => r.data),
  assign: (d: { customer_id: string; distributor_id: string; territory?: string; reason?: string }) => apiClient.post(`${B}/assignments`, d).then((r) => r.data),
  unassign: (customerId: string) => apiClient.delete(`${B}/assignments/${customerId}`).then((r) => r.data),
  guides: () => apiClient.get<Guide[]>(`${B}/price-guides`).then((r) => r.data),
  putGuide: (productId: string, d: { rrp: number | null; price_floor: number | null }) => apiClient.put(`${B}/price-guides/${productId}`, d).then((r) => r.data),
  stock: (distributorId?: string) => apiClient.get<StockRow[]>(`${B}/reports/dealer-stock`, { params: { distributor_id: distributorId } }).then((r) => r.data),
  sellOut: (groupBy: string, from?: string, to?: string) =>
    apiClient.get<SellOut[]>(`${B}/reports/sell-out`, { params: { group_by: groupBy, date_from: from || undefined, date_to: to || undefined } }).then((r) => r.data),
  mpesaAccount: (id: string) => apiClient.get<MpesaAccount>(`${B}/dealers/${id}/mpesa-account`).then((r) => r.data),
  putMpesaAccount: (id: string, d: MpesaAccountIn) => apiClient.put<MpesaAccount>(`${B}/dealers/${id}/mpesa-account`, d).then((r) => r.data),
  mpesaPayments: (distributorId?: string) => apiClient.get<MpesaPayment[]>(`${B}/mpesa/payments`, { params: { distributor_id: distributorId } }).then((r) => r.data),
  mpesaReview: () => apiClient.get<MpesaPayment[]>(`${B}/mpesa/review`).then((r) => r.data),
  assignPaymentDealer: (paymentId: string, distributorId: string) => apiClient.post(`${B}/mpesa/review/${paymentId}/assign-dealer`, { distributor_id: distributorId }).then((r) => r.data),
  resolvePayment: (paymentId: string, note: string) => apiClient.post(`${B}/mpesa/review/${paymentId}/resolve`, { note }).then((r) => r.data),
};
