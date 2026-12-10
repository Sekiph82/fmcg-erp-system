"use client";
// Dispatch scanning on a sales shipment: while picking, a scan of the product barcode, GTIN, GS1 case label or SSCC
// pallet label marks the matching line picked; afterwards the same scan is a load check. Wrong product, wrong lot,
// expired or quarantined stock is refused. What a code is comes from the shared resolver (lib/barcode).
import { useState } from "react";
import { ScanInput } from "@/components/ScanInput";
import { resolveBarcode } from "@/lib/barcode";
import type { ShipmentLine } from "@/lib/sales";
import { tx } from "@/lib/i18n/core";

export function ShipmentScanPanel({ lines, canPick, onPick }: {
  lines: ShipmentLine[]; canPick: boolean; onPick: (lineId: string) => void;
}) {
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const scan = async (code: string) => {
    let r;
    try { r = await resolveBarcode(code); } catch (e) { setMsg({ ok: false, text: (e as Error).message }); return; }
    const d = r.data;
    if (d.is_expired) { setMsg({ ok: false, text: tx("Lot {lot} is expired ({date}). Do not load it.", { lot: d.lot_number ?? "", date: d.expiry_date ?? "" }) }); return; }
    if (d.is_quarantine) { setMsg({ ok: false, text: tx("Lot {lot} is on quality hold. Do not load it.", { lot: d.lot_number ?? "" }) }); return; }

    let matches: ShipmentLine[];
    if (r.type === "SSCC") {
      const lots = new Set((d.contents ?? []).map((c) => c.lot_number));
      matches = lines.filter((l) => l.lot_number && lots.has(l.lot_number));
      if (!matches.length) { setMsg({ ok: false, text: tx("Pallet {sscc} holds nothing of this shipment.", { sscc: d.sscc ?? code }) }); return; }
    } else {
      const sameProduct = lines.filter((l) => d.product_id && l.product_id === d.product_id);
      if (!sameProduct.length) { setMsg({ ok: false, text: tx("{item} is not on this shipment.", { item: d.product_name ?? d.material_name ?? code }) }); return; }
      matches = d.lot_number ? sameProduct.filter((l) => !l.lot_number || l.lot_number === d.lot_number) : sameProduct;
      if (!matches.length) {
        setMsg({ ok: false, text: tx("Wrong lot: scanned {lot}, this shipment needs {need}.", { lot: d.lot_number ?? "", need: sameProduct.map((l) => l.lot_number).join(", ") }) });
        return;
      }
    }
    const open = matches.filter((l) => !l.is_picked);
    if (canPick && open.length) {
      const todo = r.type === "SSCC" ? open : open.slice(0, 1);
      todo.forEach((l) => onPick(l.id));
      setMsg({ ok: true, text: tx("Picked: {items}", { items: todo.map((l) => `${l.product_name ?? l.product_sku ?? ""} ${l.lot_number ?? ""}`.trim()).join(", ") }) });
      return;
    }
    setMsg({ ok: true, text: tx("On this shipment: {items}", { items: matches.map((l) => `${l.product_name ?? ""} ${l.lot_number ?? ""} × ${l.quantity}`.trim()).join(", ") }) });
  };

  return (
    <section className="bg-white rounded-lg border p-4 space-y-2" aria-label={tx("Scan to pick / load check")}>
      <ScanInput id="shipment-scan" label={canPick ? tx("Scan to pick (product, case GS1 label or pallet SSCC)") : tx("Scan to check the load")} onScan={scan} />
      {msg && (
        <p role={msg.ok ? "status" : "alert"} data-testid="shipment-scan-message"
           className={`rounded-lg px-3 py-2 text-sm ${msg.ok ? "bg-green-50 text-green-900" : "bg-red-50 text-red-800"}`}>{msg.text}</p>
      )}
    </section>
  );
}
