import { apiClient } from "./api";

// M56.S03.T001 receipt / supplier-invoice scan: OCR reads the picture, values are quoted from it, a person reviews the draft.
const O = "/api/v1/receipt-ocr";

export interface OcrField { value: string | string[]; confidence?: number | null; source: "ocr" | "llm"; quote?: string }
export interface OcrLine { description: string; qty: string; unit_price: string; amount: string; arithmetic_ok: boolean }
export interface OcrScan {
  id: string;
  file_name?: string;
  doc_kind: "RECEIPT" | "SUPPLIER_INVOICE";
  engine?: string;
  extracted_vendor?: string | null;
  extracted_amount?: number | null;
  extracted_date?: string | null;
  review_status: "DRAFT" | "REVIEWED";
  is_duplicate: boolean;
  created_at: string;
  fields?: Record<string, OcrField>;
  line_items?: OcrLine[];
  checks?: Record<string, boolean>;
  rejected?: { key: string; value: string }[];
  reviewed_fields?: { fields: Record<string, string> } | null;
}

export const receiptOcrApi = {
  engine: () => apiClient.get<{ engine: string; available: boolean; detail: string }>(`${O}/engine`).then((r) => r.data),
  list: () => apiClient.get<OcrScan[]>(`${O}/`).then((r) => r.data),
  get: (id: string) => apiClient.get<OcrScan>(`${O}/${id}`).then((r) => r.data),
  scan: (file: File, kind: OcrScan["doc_kind"]) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("kind", kind);
    return apiClient.post<OcrScan>(`${O}/scan`, fd).then((r) => r.data);
  },
  review: (id: string, fields: Record<string, string>) =>
    apiClient.post<OcrScan>(`${O}/${id}/review`, { fields }).then((r) => r.data),
};

/** the fields the reviewer always sees, even when the picture did not give them */
export const OCR_KEYS = ["vendor", "document_no", "date", "kra_pin", "etims_cu", "mpesa_codes", "subtotal", "vat_rate", "vat_amount", "total"];
