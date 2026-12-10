"use client";
// Sales-return lines (M52 barcode returns): add lines by hand or by scanning a product barcode / GTIN, a GS1 case or
// lot label ((01) GTIN, (10) lot, (17) expiry) or a pallet SSCC. What a code is comes from the shared resolver
// (lib/barcode). When the return names its sales order, only products invoiced and lots shipped on it are accepted,
// up to sold minus already returned (GET /returns/returnable); the server checks the same rules again on save.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ScanInput } from "@/components/ScanInput";
import { EntityPicker, ENTITY_KINDS } from "@/components/EntityPicker";
import { Button } from "@/components/ui/Button";
import { apiClient } from "@/lib/api";
import { resolveBarcode, type BarcodeResolution } from "@/lib/barcode";
import { returnsApi, type ReturnCondition, type ReturnReason, type ReturnableItem } from "@/lib/returns";
import { tx } from "@/lib/i18n/core";

export interface DraftReturnLine {
  key: string;
  product_id: string;
  product_name: string;
  lot_id?: string;
  lot_number?: string;
  quantity: number;
  unit: string;
  condition: ReturnCondition;
  return_reason: ReturnReason;
}

const CONDITIONS: ReturnCondition[] = ["RESALEABLE", "DAMAGED", "EXPIRED"];
const conditionLabel = (c: ReturnCondition) =>
  ({ RESALEABLE: tx("Resaleable"), DAMAGED: tx("Damaged"), EXPIRED: tx("Expired") })[c];
const n = (v: unknown) => Number(v ?? 0) || 0;
const fmt = (v: number) => String(Math.round(v * 1000) / 1000);
const sumQty = (ls: DraftReturnLine[]) => ls.reduce((a, l) => a + l.quantity, 0);
let seq = 0;
const newKey = () => `l${Date.now()}-${++seq}`;

type Msg = { ok: boolean; text: string } | null;
type Want = { product_id: string; product_name?: string; lot_id?: string; lot_number?: string; quantity: number; expired?: boolean };

export function ReturnLinesEditor({ soId, lines, onChange, reason }: {
  soId: string; lines: DraftReturnLine[]; onChange: (lines: DraftReturnLine[]) => void; reason: ReturnReason;
}) {
  const [msg, setMsg] = useState<Msg>(null);
  const [hand, setHand] = useState({ product_id: "", lot_id: "", quantity: "1", condition: "RESALEABLE" as ReturnCondition });
  const { data: sold, isLoading } = useQuery({
    queryKey: ["returnable", soId],
    queryFn: () => returnsApi.returnable(soId),
    enabled: !!soId,
  });
  const orderNo = sold?.order_no ?? "";
  const itemName = (i: ReturnableItem) => i.product_name || i.sku || i.product_id.slice(0, 8);

  /** Check one wanted line against the order (sold, shipped lot, cap) and the lines already on this return. */
  const check = (want: Want, current: DraftReturnLine[]): { line: Omit<DraftReturnLine, "key" | "condition" | "return_reason">; error?: undefined } | { error: string } => {
    if (want.quantity <= 0) return { error: tx("Quantity must be greater than zero.") };
    if (!soId) {
      return { line: { product_id: want.product_id, product_name: want.product_name ?? want.product_id.slice(0, 8), lot_id: want.lot_id,
        lot_number: want.lot_number, quantity: want.quantity, unit: "PCS" } };
    }
    const item = sold?.items.find((i) => i.product_id === want.product_id);
    if (!item) return { error: tx("{item} was not sold on order {order}.", { item: want.product_name ?? want.product_id.slice(0, 8), order: orderNo }) };
    const name = itemName(item);
    const lot = want.lot_id ? item.lots.find((x) => x.lot_id === want.lot_id)
      : want.lot_number ? item.lots.find((x) => x.lot_number === want.lot_number) : undefined;
    if ((want.lot_id || want.lot_number) && !lot) {
      return { error: tx("Lot {lot} of {item} was not shipped on order {order}.", { lot: want.lot_number ?? "", item: name, order: orderNo }) };
    }
    const here = current.filter((l) => l.product_id === item.product_id);
    const productLeft = n(item.remaining) - sumQty(here);
    if (want.quantity > productLeft) {
      return { error: tx("Only {left} more of {item} can be returned on order {order} (sold {sold}, already returned {returned}, on this return {here}).", {
        left: fmt(Math.max(productLeft, 0)), item: name, order: orderNo, sold: fmt(n(item.sold)), returned: fmt(n(item.returned)), here: fmt(sumQty(here)) }) };
    }
    if (lot) {
      const hereLot = here.filter((l) => l.lot_id === lot.lot_id);
      const lotLeft = n(lot.remaining) - sumQty(hereLot);
      if (want.quantity > lotLeft) {
        return { error: tx("Only {left} more of lot {lot} ({item}) can be returned on order {order} (shipped {shipped}, already returned {returned}, on this return {here}).", {
          left: fmt(Math.max(lotLeft, 0)), lot: lot.lot_number ?? "", item: name, order: orderNo, shipped: fmt(n(lot.shipped)),
          returned: fmt(n(lot.returned)), here: fmt(sumQty(hereLot)) }) };
      }
    }
    return { line: { product_id: item.product_id, product_name: name, lot_id: lot?.lot_id, lot_number: lot?.lot_number ?? undefined,
      quantity: want.quantity, unit: item.unit } };
  };

  /** Add every wanted line or none (a pallet is all or nothing); the same product + lot adds to its line. */
  const addAll = (wants: Want[], condition?: ReturnCondition): string | null => {
    let next = [...lines];
    const added: string[] = [];
    for (const want of wants) {
      const res = check(want, next);
      if (res.error !== undefined) return res.error;
      const { line } = res;
      const same = next.find((l) => l.product_id === line.product_id && (l.lot_id ?? "") === (line.lot_id ?? ""));
      if (same) next = next.map((l) => (l === same ? { ...l, quantity: l.quantity + line.quantity } : l));
      else next = [...next, { ...line, key: newKey(), condition: condition ?? (want.expired ? "EXPIRED" : "RESALEABLE"), return_reason: reason }];
      added.push(`${line.product_name}${line.lot_number ? ` ${line.lot_number}` : ""} × ${fmt(line.quantity)}`);
    }
    onChange(next);
    setMsg({ ok: true, text: tx("Added: {items}", { items: added.join(", ") }) });
    return null;
  };

  const scan = async (code: string) => {
    let r: BarcodeResolution;
    try { r = await resolveBarcode(code); } catch (e) { setMsg({ ok: false, text: (e as Error).message }); return; }
    const d = r.data;
    let wants: Want[];
    if (r.type === "SSCC") {
      if (!soId) { setMsg({ ok: false, text: tx("Choose the original sales order before scanning a pallet.") }); return; }
      const contents = d.contents ?? [];
      wants = [];
      for (const c of contents) {
        const item = sold?.items.find((i) => i.lots.some((x) => x.lot_number === c.lot_number));
        if (!item) { setMsg({ ok: false, text: tx("Pallet {sscc} holds lot {lot}, which was not shipped on order {order}.", { sscc: d.sscc ?? code, lot: c.lot_number, order: orderNo }) }); return; }
        wants.push({ product_id: item.product_id, lot_number: c.lot_number, quantity: n(c.quantity) || 1 });
      }
      if (!wants.length) { setMsg({ ok: false, text: tx("Pallet {sscc} holds nothing sold on order {order}.", { sscc: d.sscc ?? code, order: orderNo }) }); return; }
    } else {
      if (!d.product_id) { setMsg({ ok: false, text: tx("Scan a product barcode, a GS1 case label, a lot label or a pallet SSCC.") }); return; }
      if (d.lot_number && !d.lot_id && !soId) { setMsg({ ok: false, text: tx("Lot {lot} is not in the system.", { lot: d.lot_number }) }); return; }
      const gs1 = (d.gs1 ?? {}) as Record<string, string>;
      const count = n(gs1["37"] ?? gs1["30"]);           // a GS1 label's item count; otherwise one per scan
      wants = [{ product_id: d.product_id, product_name: d.product_name ?? d.sku, lot_id: d.lot_id, lot_number: d.lot_number,
        quantity: count > 0 ? count : 1, expired: !!d.is_expired }];
    }
    const err = addAll(wants);
    if (err) setMsg({ ok: false, text: err });
  };

  const addByHand = async () => {
    if (!hand.product_id) { setMsg({ ok: false, text: tx("Choose a product.") }); return; }
    const quantity = n(hand.quantity);
    let want: Want = { product_id: hand.product_id, lot_id: hand.lot_id || undefined, quantity };
    if (soId) {
      const item = sold?.items.find((i) => i.product_id === hand.product_id);
      const lot = item?.lots.find((x) => x.lot_id === hand.lot_id);
      want = { ...want, product_name: item ? itemName(item) : undefined, lot_number: lot?.lot_number ?? undefined };
    } else {   // names for the line list; the server checks that the lot belongs to the product
      const label = (kind: "product" | "lot", id: string) =>
        apiClient.get(`${ENTITY_KINDS[kind].url}/${id}`).then((x) => String((x.data as { label?: string }).label ?? id.slice(0, 8))).catch(() => id.slice(0, 8));
      want = { ...want, product_name: await label("product", hand.product_id), lot_number: hand.lot_id ? await label("lot", hand.lot_id) : undefined };
    }
    const err = addAll([want], hand.condition);
    if (err) { setMsg({ ok: false, text: err }); return; }
    setHand((h) => ({ ...h, lot_id: "", quantity: "1" }));
  };

  const item = sold?.items.find((i) => i.product_id === hand.product_id);
  const field = "w-full min-h-11 rounded-lg border border-gray-200 px-3 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500";

  return (
    <section className="space-y-3 rounded-lg border border-gray-200 p-3" aria-label={tx("Return lines")}>
      <p className="text-sm font-semibold text-gray-700">{tx("Return lines")}</p>
      <ScanInput id="return-scan" label={tx("Scan to add (product, GS1 case label, lot label or pallet SSCC)")} onScan={scan} />
      {msg && (
        <p role={msg.ok ? "status" : "alert"} data-testid="return-scan-message"
           className={`rounded-lg px-3 py-2 text-sm ${msg.ok ? "bg-green-50 text-green-900" : "bg-red-50 text-red-800"}`}>{msg.text}</p>
      )}
      {soId && isLoading && <p className="text-xs text-gray-500">{tx("Loading what was sold on the order…")}</p>}

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {soId ? (
          <>
            <label className="text-xs font-medium text-gray-700">{tx("Product")}
              <select data-testid="return-hand-product" value={hand.product_id} className={field}
                      onChange={(e) => setHand((h) => ({ ...h, product_id: e.target.value, lot_id: "" }))}>
                <option value="">{tx("Choose a product…")}</option>
                {(sold?.items ?? []).map((i) => (
                  <option key={i.product_id} value={i.product_id} disabled={n(i.remaining) <= 0}>
                    {itemName(i)} ({tx("left {left}", { left: fmt(n(i.remaining)) })})
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs font-medium text-gray-700">{tx("Lot")}
              <select data-testid="return-hand-lot" value={hand.lot_id} className={field} disabled={!item?.lots.length}
                      onChange={(e) => setHand((h) => ({ ...h, lot_id: e.target.value }))}>
                <option value="">{tx("No lot")}</option>
                {(item?.lots ?? []).map((x) => (
                  <option key={x.lot_id} value={x.lot_id} disabled={n(x.remaining) <= 0}>
                    {x.lot_number} ({tx("left {left}", { left: fmt(n(x.remaining)) })})
                  </option>
                ))}
              </select>
            </label>
            {item && (
              <p className="text-xs text-gray-500 sm:col-span-2">
                {tx("Sold {sold} · already returned {returned} · left {left}", { sold: fmt(n(item.sold)), returned: fmt(n(item.returned)), left: fmt(n(item.remaining)) })}
              </p>
            )}
          </>
        ) : (
          <>
            <div className="text-xs font-medium text-gray-700">{tx("Product")}
              <EntityPicker kind="product" label={tx("Product")} value={hand.product_id} onChange={(id) => setHand((h) => ({ ...h, product_id: id }))} />
            </div>
            <div className="text-xs font-medium text-gray-700">{tx("Lot")}
              <EntityPicker kind="lot" label={tx("Lot")} value={hand.lot_id} onChange={(id) => setHand((h) => ({ ...h, lot_id: id }))} />
            </div>
          </>
        )}
        <label className="text-xs font-medium text-gray-700">{tx("Quantity")}
          <input data-testid="return-hand-qty" type="number" min="0" step="any" inputMode="decimal" value={hand.quantity} className={field}
                 onChange={(e) => setHand((h) => ({ ...h, quantity: e.target.value }))} />
        </label>
        <label className="text-xs font-medium text-gray-700">{tx("Condition")}
          <select value={hand.condition} className={field} onChange={(e) => setHand((h) => ({ ...h, condition: e.target.value as ReturnCondition }))}>
            {CONDITIONS.map((c) => <option key={c} value={c}>{conditionLabel(c)}</option>)}
          </select>
        </label>
      </div>
      <Button type="button" variant="secondary" onClick={addByHand} data-testid="return-hand-add">{tx("Add line")}</Button>

      {lines.length > 0 && (
        <ul className="space-y-1.5" data-testid="return-lines">
          {lines.map((l) => (
            <li key={l.key} className="flex flex-wrap items-center gap-2 rounded-lg bg-gray-50 px-3 py-2 text-xs">
              <span className="min-w-0 basis-full font-medium sm:flex-1 sm:basis-0">{l.product_name}{l.lot_number ? ` · ${tx("Lot")} ${l.lot_number}` : ""}</span>
              <span>{fmt(l.quantity)} {l.unit}</span>
              <select aria-label={tx("Condition")} value={l.condition} className="min-h-9 rounded border border-gray-200 px-1"
                      onChange={(e) => onChange(lines.map((x) => (x.key === l.key ? { ...x, condition: e.target.value as ReturnCondition } : x)))}>
                {CONDITIONS.map((c) => <option key={c} value={c}>{conditionLabel(c)}</option>)}
              </select>
              <button type="button" className="min-h-9 rounded px-2 text-red-700 hover:bg-red-50"
                      onClick={() => onChange(lines.filter((x) => x.key !== l.key))}>{tx("Remove")}</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
