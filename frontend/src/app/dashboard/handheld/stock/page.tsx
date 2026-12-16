"use client";
// M60 D2-D4 handheld terminal: raw-material and product count, transfer (bin to bin), scrap and sample draw. Scan the item (or its lot
// label), the lot, the bin; enter the quantity with its unit and the reason. Nothing is booked: the responsible manager approves.
import { useState } from "react";
import Link from "next/link";
import { ScanInput } from "@/components/ScanInput";
import { RequirePermission } from "@/components/PermissionGuard";
import { BarcodeLookupError, resolveBarcode } from "@/lib/barcode";
import { AdjustmentReason, UNITS, UNIT_OF, stockAdjustmentsApi } from "@/lib/stockAdjustments";
import { tx } from "@/lib/i18n/core";

type Mode = "COUNT" | "TRANSFER" | "SCRAP" | "SAMPLE_DRAW";
interface Item { type: "product" | "material"; id: string; code: string; name: string; uom: string | null }
interface Bin { id: string; code: string; warehouseId: string | null }

const MODES: { id: Mode; label: () => string }[] = [
  { id: "COUNT", label: () => tx("Count") },
  { id: "TRANSFER", label: () => tx("Transfer") },
  { id: "SCRAP", label: () => tx("Scrap") },
  { id: "SAMPLE_DRAW", label: () => tx("Sample draw") },
];
const SAMPLE_REASONS: { id: AdjustmentReason; label: () => string }[] = [
  { id: "SAMPLE_DRAW", label: () => tx("QC sample") },
  { id: "LAB_SAMPLE", label: () => tx("Lab sample") },
  { id: "LAB_TRIAL", label: () => tx("Lab trial") },
  { id: "STABILITY", label: () => tx("Stability study") },
];

export default function HandheldStockPage() {
  const [mode, setMode] = useState<Mode>("COUNT");
  const [sampleReason, setSampleReason] = useState<AdjustmentReason>("SAMPLE_DRAW");
  const [item, setItem] = useState<Item | null>(null);
  const [lotId, setLotId] = useState<string | null>(null);
  const [lotNo, setLotNo] = useState("");
  const [from, setFrom] = useState<Bin | null>(null);
  const [to, setTo] = useState<Bin | null>(null);
  const [qty, setQty] = useState("");
  const [unit, setUnit] = useState<string>("kg");
  const [reason, setReason] = useState("");
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const reasonCode: AdjustmentReason = mode === "SAMPLE_DRAW" ? sampleReason : mode;
  const needsReference = reasonCode === "LAB_TRIAL" || reasonCode === "STABILITY";
  const isMaterial = item?.type === "material";

  const reset = () => { setItem(null); setLotId(null); setLotNo(""); setFrom(null); setTo(null); setQty(""); setReason(""); setReference(""); };
  const fail = (e: unknown) => setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) });

  const scanItem = async (code: string) => {
    setMsg(null);
    try {
      const r = await resolveBarcode(code, { warehouseId: from?.warehouseId ?? undefined });
      const d = r.data;
      if (d.material_id) setItem({ type: "material", id: d.material_id, code: d.material_code ?? "", name: d.material_name ?? "", uom: d.uom ?? null });
      else if (d.product_id) setItem({ type: "product", id: d.product_id, code: d.sku ?? "", name: d.product_name ?? "", uom: (d.product_uom as string) ?? null });
      else { setMsg({ ok: false, text: tx("This code is not an item or a lot.") }); return; }
      const u = UNIT_OF[(d.material_id ? d.uom : (d.product_uom as string)) ?? ""];
      if (u) setUnit(u);
      if (d.lot_id) { setLotId(d.lot_id); setLotNo(d.lot_number ?? ""); }
    } catch (e) { fail(e instanceof BarcodeLookupError ? e : e); }
  };
  const scanLot = async (code: string) => {
    setMsg(null);
    try {
      const r = await resolveBarcode(code);
      if (r.data.lot_id) { setLotId(r.data.lot_id); setLotNo(r.data.lot_number ?? code); } else { setLotId(null); setLotNo(code); }
    } catch { setLotId(null); setLotNo(code); }          // an unknown scan is kept as typed; the server refuses an unknown lot
  };
  const scanBin = (which: "from" | "to") => async (code: string) => {
    setMsg(null);
    try {
      const r = await resolveBarcode(code, { warehouseId: from?.warehouseId ?? undefined });
      if (r.type !== "LOCATION" || !r.data.location_id) { setMsg({ ok: false, text: tx("This code is not a bin.") }); return; }
      const bin = { id: r.data.location_id, code: r.data.location_code ?? code, warehouseId: r.data.warehouse_id ?? null };
      if (which === "from") setFrom(bin); else setTo(bin);
    } catch (e) { fail(e); }
  };

  const missing = !item ? tx("Scan the item.")
    : isMaterial && !lotId && !lotNo.trim() ? tx("A lot is mandatory for raw materials.")
    : !from ? tx("Scan the bin.")
    : mode === "TRANSFER" && !to ? tx("Scan the destination bin.")
    : mode === "TRANSFER" && from?.id === to?.id ? tx("The destination bin must differ from the source bin.")
    : qty.trim() === "" || Number(qty) < 0 || (mode !== "COUNT" && !(Number(qty) > 0)) ? tx("Enter the quantity.")
    : !reason.trim() ? tx("Enter the reason.")
    : needsReference && !reference.trim() ? tx("Enter the trial or study id.")
    : null;

  const submit = async () => {
    if (missing || !item || !from?.warehouseId) { if (!missing) setMsg({ ok: false, text: tx("The bin has no warehouse.") }); return; }
    setBusy(true); setMsg(null);
    try {
      const out = await stockAdjustmentsApi.enter({
        reason_code: reasonCode, item_type: item.type, item_id: item.id, warehouse_id: from.warehouseId, location_id: from.id,
        to_location_id: mode === "TRANSFER" ? to?.id : undefined, lot_id: lotId ?? undefined, lot_number: lotId ? undefined : lotNo.trim() || undefined,
        quantity: qty, unit, reason: reason.trim(), reference: reference.trim() || undefined,
      });
      if ("number" in out) setMsg({ ok: true, text: tx("Sent for approval as {number}. Nothing is booked until the manager approves.", { number: out.number }) });
      else setMsg({ ok: true, text: tx("The counted quantity equals the book quantity; nothing to approve.") });
      reset();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  return (
    <RequirePermission permission="inventory.view">
      <div className="mx-auto max-w-xl space-y-4 p-3">
        <div className="flex items-center justify-between gap-2">
          <h1 className="text-xl font-bold text-gray-900">{tx("Handheld stock work")}</h1>
          <Link href="/dashboard/handheld/approvals" className="min-h-11 content-center text-sm font-semibold text-indigo-700 underline">{tx("Approval inbox")}</Link>
        </div>
        <div role="tablist" aria-label={tx("Kind of stock work")} className="grid grid-cols-2 gap-2">
          {MODES.map((m) => (
            <button key={m.id} role="tab" aria-selected={mode === m.id} onClick={() => { setMode(m.id); setMsg(null); }}
              className={`min-h-11 rounded-lg border px-3 text-sm font-semibold ${mode === m.id ? "border-indigo-700 bg-indigo-700 text-white" : "border-gray-300 bg-white text-gray-800"}`}>
              {m.label()}
            </button>
          ))}
        </div>
        {mode === "SAMPLE_DRAW" && (
          <label className="block text-xs font-semibold text-gray-700">{tx("Kind of draw")}
            <select value={sampleReason} onChange={(e) => setSampleReason(e.target.value as AdjustmentReason)} className="mt-1 min-h-11 w-full rounded-lg border border-gray-300 px-3 text-base">
              {SAMPLE_REASONS.map((s) => <option key={s.id} value={s.id}>{s.label()}</option>)}
            </select>
          </label>
        )}

        <ScanInput id="scan-item" label={tx("Scan the item or its lot label")} onScan={scanItem} />
        {item && <p className="rounded-lg bg-gray-50 p-2 text-sm" data-testid="picked-item"><b>{item.code}</b> {item.name} <span className="text-gray-500">({item.type === "material" ? tx("raw material") : tx("product")})</span></p>}

        <ScanInput id="scan-lot" label={isMaterial ? tx("Lot (mandatory)") : tx("Lot")} placeholder={tx("Scan or type the lot")} onScan={scanLot} />
        {lotNo && <p className="text-sm" data-testid="picked-lot">{tx("Lot")}: <b>{lotNo}</b></p>}

        <ScanInput id="scan-bin" label={mode === "TRANSFER" ? tx("Scan the source bin") : tx("Scan the bin")} onScan={scanBin("from")} />
        {from && <p className="text-sm" data-testid="picked-bin">{tx("Bin")}: <b>{from.code}</b></p>}
        {mode === "TRANSFER" && (<>
          <ScanInput id="scan-bin-to" label={tx("Scan the destination bin")} onScan={scanBin("to")} />
          {to && <p className="text-sm" data-testid="picked-bin-to">{tx("To bin")}: <b>{to.code}</b></p>}
        </>)}

        <div className="grid grid-cols-3 gap-2">
          <label className="col-span-2 text-xs font-semibold text-gray-700">{mode === "COUNT" ? tx("Counted quantity") : tx("Quantity")}
            <input inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} className="mt-1 min-h-11 w-full rounded-lg border border-gray-300 px-3 text-base" data-testid="qty" />
          </label>
          <label className="text-xs font-semibold text-gray-700">{tx("Unit")}
            <select value={unit} onChange={(e) => setUnit(e.target.value)} className="mt-1 min-h-11 w-full rounded-lg border border-gray-300 px-2 text-base">
              {UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
            </select>
          </label>
        </div>
        {needsReference && (
          <label className="block text-xs font-semibold text-gray-700">{tx("Trial or study id")}
            <input value={reference} onChange={(e) => setReference(e.target.value)} maxLength={64} className="mt-1 min-h-11 w-full rounded-lg border border-gray-300 px-3 text-base" />
          </label>
        )}
        <label className="block text-xs font-semibold text-gray-700">{tx("Reason")}
          <textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} rows={2} className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-base" />
        </label>

        {msg && <p role="status" className={`rounded-lg p-2 text-sm ${msg.ok ? "bg-green-50 text-green-800" : "bg-red-50 text-red-800"}`}>{msg.text}</p>}
        <button onClick={submit} disabled={busy || !!missing} className="min-h-12 w-full rounded-lg bg-indigo-700 px-4 text-base font-semibold text-white disabled:opacity-40">
          {busy ? tx("Sending…") : tx("Send for approval")}
        </button>
        {missing && <p className="text-xs text-gray-500">{missing}</p>}
      </div>
    </RequirePermission>
  );
}
