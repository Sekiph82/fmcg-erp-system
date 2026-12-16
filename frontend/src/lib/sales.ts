import { apiClient } from "@/lib/api";

export type CustomerChannel = "RETAIL" | "WHOLESALE" | "DISTRIBUTOR" | "DIRECT" | "EXPORT" | "ONLINE";
export type SOStatus = "DRAFT" | "CONFIRMED" | "ALLOCATED" | "PICKING" | "SHIPPED" | "INVOICED" | "CANCELLED";
export type ShipmentStatus = "PENDING" | "PICKING" | "PACKED" | "DISPATCHED" | "DELIVERED" | "CANCELLED";
export type InvoiceStatus = "DRAFT" | "ISSUED" | "PARTIALLY_PAID" | "PAID" | "OVERDUE" | "CANCELLED";
export type PaymentMethod = "cash" | "mpesa" | "bank_transfer" | "credit";
export type SOPaymentStatus = "pending" | "partially_paid" | "paid" | "failed";
export type MpesaTxStatus = "pending" | "completed" | "failed" | "cancelled";

export interface CommercialAccessHint {
  can_view: boolean;
  can_create: boolean;
  can_edit: boolean;
  can_delete: boolean;
  can_approve: boolean;
  can_convert: boolean;
  can_discount_approve: boolean;
  can_cancel: boolean;
  can_export: boolean;
  can_import: boolean;
  view_only: boolean;
  reason?: string | null;
}

export interface CommercialScopeFields {
  company_id?: string | null;
  branch_id?: string | null;
  sales_region_id?: string | null;
  sales_team_id?: string | null;
  customer_group_id?: string | null;
}

export interface Customer extends CommercialScopeFields {
  id: string;
  code: string;
  name: string;
  contact_person?: string;
  email?: string;
  phone?: string;
  address?: string;
  city?: string;
  country?: string;
  delivery_address?: string;
  delivery_city?: string;
  delivery_country?: string;
  channel: CustomerChannel;
  payment_terms_days: number;
  credit_limit?: number;
  tax_id?: string;
  currency: string;
  notes?: string;
  is_active: boolean;
  is_prepaid: boolean;
  access?: CommercialAccessHint | null;
  created_at: string;
}

export interface SOLine {
  id: string;
  line_no: number;
  product_id: string;
  product_name?: string;
  product_sku?: string;
  ordered_quantity: number;
  unit: string;
  unit_price: number;
  discount_pct: number;
  tax_rate: number;
  allocated_quantity: number;
  shipped_quantity: number;
  cost_price?: number;
  notes?: string;
  net_price: number;
  line_total: number;
  pending_quantity: number;
  unallocated_quantity: number;
  gross_margin?: number;
}

export interface SalesOrder extends CommercialScopeFields {
  id: string;
  order_no: string;
  customer_id: string;
  customer_name?: string;
  order_date: string;
  requested_delivery_date: string;
  status: SOStatus;
  warehouse_id?: string;
  warehouse_name?: string;
  currency: string;
  notes?: string;
  confirmed_at?: string;
  approval_status?: string | null;
  discount_approval_required?: boolean;
  discount_approved_by_id?: string | null;
  discount_approved_at?: string | null;
  created_at: string;
  total_value?: number;
  line_count: number;
  days_until_delivery?: number;
  payment_method: PaymentMethod;
  payment_status: SOPaymentStatus;
  mpesa_reference?: string;
  mpesa_request_id?: string;
  lines?: SOLine[];
  shipments?: any[];
  invoices?: any[];
  access?: CommercialAccessHint | null;
}

export interface ShipmentLine {
  id: string;
  so_line_id?: string;
  product_id: string;
  product_name?: string;
  product_sku?: string;
  lot_id?: string;
  lot_number?: string;
  quantity: number;
  unit: string;
  is_picked: boolean;
  picked_by_id?: string;
  stock_movement_id?: string;
}

export interface Shipment {
  id: string;
  shipment_no: string;
  so_id: string;
  so_no?: string;
  customer_name?: string;
  warehouse_id: string;
  warehouse_name?: string;
  status: ShipmentStatus;
  scheduled_date: string;
  dispatched_date?: string;
  carrier?: string;
  tracking_number?: string;
  delivery_notes?: string;
  created_at: string;
  line_count: number;
  picked_count: number;
  lines?: ShipmentLine[];
}

export interface InvoiceLine {
  id: string;
  product_id: string;
  product_name?: string;
  product_sku?: string;
  description?: string;
  quantity: number;
  unit: string;
  unit_price: number;
  discount_pct: number;
  tax_rate: number;
  line_total: number;
}

export interface Payment {
  id: string;
  invoice_id: string;
  payment_date: string;
  amount: number;
  reference?: string;
  notes?: string;
  created_at: string;
}

export interface Invoice {
  id: string;
  invoice_no: string;
  so_id: string;
  so_no?: string;
  shipment_id?: string;
  customer_id: string;
  customer_name?: string;
  invoice_date: string;
  due_date: string;
  status: InvoiceStatus;
  currency: string;
  subtotal: number;
  tax_amount: number;
  total_amount: number;
  paid_amount: number;
  notes?: string;
  created_at: string;
  outstanding_balance: number;
  days_overdue?: number;
  lines?: InvoiceLine[];
  payments?: Payment[];
}

export interface OutstandingInvoiceRow {
  invoice_id: string;
  invoice_no: string;
  customer_name: string;
  invoice_date: string;
  due_date: string;
  total_amount: number;
  paid_amount: number;
  outstanding_balance: number;
  days_overdue?: number;
  status: InvoiceStatus;
}

export interface SalesSummary {
  total_orders: number;
  confirmed_orders: number;
  total_order_value: number;
  total_invoiced: number;
  total_collected: number;
  outstanding_balance: number;
  overdue_invoices: number;
}

export interface MpesaTransaction {
  id: string;
  so_id: string;
  phone_number: string;
  amount: number;
  mpesa_request_id?: string;
  mpesa_reference?: string;
  status: MpesaTxStatus;
  result_code?: number;
  result_description?: string;
  created_at: string;
}

export interface SOLineCreate {
  line_no: number;
  product_id: string;
  ordered_quantity: number;
  unit: string;
  unit_price: number;
  discount_pct: number;
  tax_rate: number;
  notes?: string;
}

export interface SOCreate {
  order_no: string;
  customer_id: string;
  order_date: string;
  requested_delivery_date: string;
  warehouse_id?: string;
  currency: string;
  notes?: string;
  lines: SOLineCreate[];
}

export interface ShipmentLineCreate {
  so_line_id?: string;
  product_id: string;
  lot_id?: string;
  quantity: number;
  unit: string;
}

export interface ShipmentCreate {
  shipment_no: string;
  so_id: string;
  warehouse_id: string;
  scheduled_date: string;
  carrier?: string;
  tracking_number?: string;
  delivery_notes?: string;
  lines: ShipmentLineCreate[];
}

export interface StatementInvoiceRow {
  invoice_id: string;
  invoice_no: string;
  so_no?: string;
  invoice_date: string;
  due_date: string;
  total_amount: number;
  paid_amount: number;
  outstanding_balance: number;
  status: InvoiceStatus;
  days_overdue?: number;
  age_bucket: "CURRENT" | "1-30" | "31-60" | "61-90" | "90+";
}

export interface AgedBalanceSummary {
  current: number;
  days_1_30: number;
  days_31_60: number;
  days_61_90: number;
  days_90_plus: number;
  total_outstanding: number;
}

export interface CustomerStatement {
  customer_id: string;
  customer_name: string;
  customer_code: string;
  credit_limit?: number;
  credit_used: number;
  credit_available?: number;
  as_of_date: string;
  invoices: StatementInvoiceRow[];
  aged_balance: AgedBalanceSummary;
}

export interface CreditCheckResult {
  customer_id: string;
  customer_name: string;
  credit_limit?: number;
  credit_used: number;
  credit_available?: number;
  order_value: number;
  would_exceed: boolean;
  can_confirm: boolean;
  message: string;
}

export interface OrderMarginLineRow {
  line_no: number;
  product_id: string;
  product_name?: string;
  ordered_quantity: number;
  unit: string;
  unit_price: number;
  discount_pct: number;
  net_price: number;
  cost_price?: number;
  line_revenue: number;
  line_cost?: number;
  gross_margin_pct?: number;
}

export interface OrderMarginSummary {
  so_id: string;
  order_no: string;
  customer_name?: string;
  total_revenue: number;
  total_cost?: number;
  gross_profit?: number;
  gross_margin_pct?: number;
  lines_with_cost: number;
  lines_without_cost: number;
  lines: OrderMarginLineRow[];
}

export interface MarginSummaryRow {
  so_id: string;
  order_no: string;
  customer_name?: string;
  order_date?: string;
  total_revenue: number;
  total_cost?: number;
  gross_margin_pct?: number;
  lines_with_cost: number;
}

export const salesApi = {
  // Customers
  async listCustomers(activeOnly = false): Promise<Customer[]> {
    const res = await apiClient.get<Customer[]>(`/api/v1/sales/customers/?active_only=${activeOnly}`);
    return res.data;
  },
  async getCustomer(id: string): Promise<Customer> {
    const res = await apiClient.get<Customer>(`/api/v1/sales/customers/${id}`);
    return res.data;
  },
  async createCustomer(data: Partial<Customer>): Promise<Customer> {
    const res = await apiClient.post<Customer>("/api/v1/sales/customers/", data);
    return res.data;
  },
  async updateCustomer(id: string, data: Partial<Customer>): Promise<Customer> {
    const res = await apiClient.patch<Customer>(`/api/v1/sales/customers/${id}`, data);
    return res.data;
  },

  // Sales Orders
  async listOrders(params?: { status?: SOStatus; customer_id?: string; from_date?: string; to_date?: string }): Promise<SalesOrder[]> {
    const res = await apiClient.get<SalesOrder[]>("/api/v1/sales/orders/", { params });
    return res.data;
  },
  async getOrder(id: string): Promise<SalesOrder> {
    const res = await apiClient.get<SalesOrder>(`/api/v1/sales/orders/${id}`);
    return res.data;
  },
  async createOrder(data: SOCreate): Promise<SalesOrder> {
    const res = await apiClient.post<SalesOrder>("/api/v1/sales/orders/", data);
    return res.data;
  },
  async updateOrder(id: string, data: Partial<SalesOrder>): Promise<SalesOrder> {
    const res = await apiClient.patch<SalesOrder>(`/api/v1/sales/orders/${id}`, data);
    return res.data;
  },
  async decideOrderDiscount(id: string, approve: boolean, reason?: string): Promise<SalesOrder> {
    const res = await apiClient.post<SalesOrder>(`/api/v1/sales/orders/${id}/discount/${approve ? "approve" : "reject"}`, { reason });
    return res.data;
  },
  async confirmOrder(id: string, kebsOverrideReason?: string): Promise<SalesOrder> {
    const res = await apiClient.post<SalesOrder>(`/api/v1/sales/orders/${id}/confirm`, {}, kebsOverrideReason ? { params: { kebs_override_reason: kebsOverrideReason } } : undefined);
    return res.data;
  },
  async allocateOrder(id: string, warehouse_id: string, allow_partial = false): Promise<SalesOrder> {
    const res = await apiClient.post<SalesOrder>(`/api/v1/sales/orders/${id}/allocate`, { warehouse_id, allow_partial });
    return res.data;
  },
  /** Per open line: reserved, backorder and the first date it can be promised from planned supply. */
  async orderAtp(id: string): Promise<OrderAtp> {
    const res = await apiClient.get<OrderAtp>(`/api/v1/sales/orders/${id}/atp`);
    return res.data;
  },
  /** Retry handing the order's backorder to production (materials arrived, recipe approved, capacity freed). */
  async planBackorder(id: string): Promise<{ so_id: string; lines: { line_no: number; planned: boolean; note: string }[] }> {
    const res = await apiClient.post(`/api/v1/sales/orders/${id}/plan-backorder`, {});
    return res.data;
  },
  async cancelOrder(id: string): Promise<SalesOrder> {
    const res = await apiClient.post<SalesOrder>(`/api/v1/sales/orders/${id}/cancel`, {});
    return res.data;
  },

  // Shipments
  async listShipments(params?: { status?: ShipmentStatus; so_id?: string }): Promise<Shipment[]> {
    const res = await apiClient.get<Shipment[]>("/api/v1/sales/shipments/", { params });
    return res.data;
  },
  async getShipment(id: string): Promise<Shipment> {
    const res = await apiClient.get<Shipment>(`/api/v1/sales/shipments/${id}`);
    return res.data;
  },
  async createShipment(data: ShipmentCreate): Promise<Shipment> {
    const res = await apiClient.post<Shipment>("/api/v1/sales/shipments/", data);
    return res.data;
  },
  async startPicking(id: string): Promise<Shipment> {
    const res = await apiClient.post<Shipment>(`/api/v1/sales/shipments/${id}/start-picking`, {});
    return res.data;
  },
  async pickLine(shipmentId: string, lineId: string): Promise<ShipmentLine> {
    const res = await apiClient.post<ShipmentLine>(`/api/v1/sales/shipments/${shipmentId}/lines/${lineId}/pick`, {});
    return res.data;
  },
  async dispatchShipment(id: string, dispatched_date?: string): Promise<Shipment> {
    const res = await apiClient.post<Shipment>(`/api/v1/sales/shipments/${id}/dispatch`, { dispatched_date });
    return res.data;
  },

  // Invoices
  async listInvoices(params?: { status?: InvoiceStatus; customer_id?: string }): Promise<Invoice[]> {
    const res = await apiClient.get<Invoice[]>("/api/v1/sales/invoices/", { params });
    return res.data;
  },
  async getInvoice(id: string): Promise<Invoice> {
    const res = await apiClient.get<Invoice>(`/api/v1/sales/invoices/${id}`);
    return res.data;
  },
  async createInvoiceFromShipment(shipmentId: string, data: { invoice_no: string; invoice_date: string; due_date: string; notes?: string }): Promise<Invoice> {
    const res = await apiClient.post<Invoice>(`/api/v1/sales/shipments/${shipmentId}/invoice`, data);
    return res.data;
  },
  async recordPayment(invoiceId: string, data: { payment_date: string; amount: number; reference?: string; notes?: string }): Promise<Payment> {
    const res = await apiClient.post<Payment>(`/api/v1/sales/invoices/${invoiceId}/payments`, data);
    return res.data;
  },
  async syncOverdue(): Promise<{ updated: number }> {
    const res = await apiClient.post<{ updated: number }>("/api/v1/sales/invoices/sync-overdue", {});
    return res.data;
  },

  // M-Pesa
  async initiateMpesaPayment(soId: string, data: { phone_number: string; amount: number }): Promise<MpesaTransaction> {
    const res = await apiClient.post<MpesaTransaction>(`/api/v1/sales/orders/${soId}/mpesa/initiate`, data);
    return res.data;
  },
  async listMpesaTransactions(soId: string): Promise<MpesaTransaction[]> {
    const res = await apiClient.get<MpesaTransaction[]>(`/api/v1/sales/orders/${soId}/mpesa/transactions`);
    return res.data;
  },

  // Reports
  async getOutstandingInvoices(): Promise<OutstandingInvoiceRow[]> {
    const res = await apiClient.get<OutstandingInvoiceRow[]>("/api/v1/sales/reports/outstanding");
    return res.data;
  },
  async getSalesSummary(): Promise<SalesSummary> {
    const res = await apiClient.get<SalesSummary>("/api/v1/sales/reports/summary");
    return res.data;
  },

  // Customer Statement & Credit
  async getCustomerStatement(customerId: string): Promise<CustomerStatement> {
    const res = await apiClient.get<CustomerStatement>(`/api/v1/sales/customers/${customerId}/statement`);
    return res.data;
  },
  async getCreditCheck(customerId: string, orderValue: number): Promise<CreditCheckResult> {
    const res = await apiClient.get<CreditCheckResult>(`/api/v1/sales/customers/${customerId}/credit-check`, {
      params: { order_value: orderValue },
    });
    return res.data;
  },

  // Margin
  async getOrderMargin(soId: string): Promise<OrderMarginSummary> {
    const res = await apiClient.get<OrderMarginSummary>(`/api/v1/sales/orders/${soId}/margin`);
    return res.data;
  },
  async getMarginSummary(limit = 50): Promise<MarginSummaryRow[]> {
    const res = await apiClient.get<MarginSummaryRow[]>("/api/v1/sales/reports/margin-summary", {
      params: { limit },
    });
    return res.data;
  },
};

export function extractApiError(error: unknown): string {
  const e = error as { response?: { data?: { detail?: string | { message?: string } } } };
  const detail = e?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (typeof detail === "object" && detail?.message) return detail.message;
  return "An error occurred";
}

export interface OrderAtpLine { line_no: number; product_id: string; ordered: number; reserved: number; shipped: number;
  backorder: number; promise_date: string | null; note: string; production_planned: number; production_note: string | null }
export interface OrderAtp { so_id: string; order_no: string; status: string; lines: OrderAtpLine[] }
