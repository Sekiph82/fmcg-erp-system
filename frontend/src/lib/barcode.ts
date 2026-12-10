// The one client-side barcode resolver: every screen asks GET /api/v1/barcodes/resolve what a scanned code is
// (product / material / lot / prepared lot / GS1 / SSCC / location). GS1 parsing and lookups live only on the server.
import { apiFetch } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

export interface BarcodeResolution {
  code: string;
  type: string; // PREPARED_LOT | LOT | GS1 | SSCC | MATERIAL | PRODUCT | LOCATION | <registered label type>
  data: {
    product_id?: string; product_name?: string; sku?: string; gtin?: string; packaging_level?: string;
    material_id?: string; material_code?: string; material_name?: string; uom?: string;
    lot_id?: string; lot_number?: string; expiry_date?: string | null; production_date?: string | null;
    is_quarantine?: boolean; is_expired?: boolean;
    prepared_lot_no?: string; quantity?: number | string | null; consumed?: boolean; quality_status?: string;
    location_id?: string; location_code?: string; location_name?: string; warehouse_id?: string | null;
    sscc?: string; pallet_id?: string | null; contents?: { gtin: string; lot_number: string; quantity: string | null }[];
    [key: string]: unknown;
  };
}

export class BarcodeLookupError extends Error {
  constructor(public readonly status: number | null, message: string) {
    super(message);
    this.name = "BarcodeLookupError";
  }
}

export async function resolveBarcode(code: string, opts: { warehouseId?: string } = {}): Promise<BarcodeResolution> {
  const params = new URLSearchParams({ code });
  if (opts.warehouseId) params.set("warehouse_id", opts.warehouseId);
  let res: Response;
  try {
    res = await apiFetch(`/api/v1/barcodes/resolve?${params}`);
  } catch {
    throw new BarcodeLookupError(null, tx("The server could not be reached. Scan again when the connection is back."));
  }
  if (res.ok) return (await res.json()) as BarcodeResolution;
  const shown = code.replace(/\x1d/g, "<GS>");
  if (res.status === 404) throw new BarcodeLookupError(404, tx("Unknown barcode {code}.", { code: shown }));
  if (res.status === 403) throw new BarcodeLookupError(403, tx("You do not have the right to look up barcodes."));
  throw new BarcodeLookupError(res.status, tx("Barcode lookup failed ({status}).", { status: String(res.status) }));
}

/** The id of the resolved record for a picker kind, and the text to search that picker with. */
export function resolvedRecord(r: BarcodeResolution, kind: string): { id: string; search: string } | null {
  const d = r.data;
  const pick: Record<string, [unknown, unknown]> = {
    product: [d.product_id, d.sku],
    material: [d.material_id, d.material_code],
    lot: [d.lot_id, d.lot_number],
    location: [d.location_id, d.location_code],
  };
  const [id, search] = pick[kind] ?? [undefined, undefined];
  return typeof id === "string" && id ? { id, search: String(search ?? "") } : null;
}
