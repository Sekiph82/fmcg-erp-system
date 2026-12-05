"use client";
// M56.S02.T003 order crates: pack a shipment into crates and print their labels; load a trip by scanning every crate.

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { deliveryApi } from "@/lib/delivery";
import { apiClient } from "@/lib/api";
import { tx, getLocale } from "@/lib/i18n/core";
import { Button } from "@/components/ui/Button";
import { BarcodeScanButton } from "@/components/BarcodeScanButton";

function errText(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? d : (e as Error)?.message ?? String(e);
}

export function ShipmentCrates({ shipmentId }: { shipmentId: string }) {
  const qc = useQueryClient();
  const [count, setCount] = useState("1");
  const [msg, setMsg] = useState("");
  const { data: crates = [] } = useQuery({ queryKey: ["crates", shipmentId], queryFn: () => deliveryApi.crates(shipmentId) });
  const pack = useMutation({
    mutationFn: () => deliveryApi.packCrates(shipmentId, parseInt(count) || 0),
    onSuccess: () => { setMsg(""); qc.invalidateQueries({ queryKey: ["crates", shipmentId] }); },
    onError: (e) => setMsg(errText(e)),
  });
  async function printLabels() {
    const w = window.open("", "_blank");
    try {
      const r = await apiClient.get(`/api/v1/document-templates/render/CRATE_LABEL/${shipmentId}?locale=${getLocale()}`, { responseType: "blob" });
      const url = URL.createObjectURL(r.data);
      if (w) w.location.href = url; else window.open(url, "_blank");
    } catch (e) {
      w?.close();
      setMsg(errText(e));
    }
  }
  const locked = crates.some(c => c.status !== "PACKED");
  return (
    <div className="bg-white rounded-xl border p-4 space-y-3">
      <h2 className="font-semibold text-gray-800">{tx("Order crates")}</h2>
      <div className="flex flex-wrap items-center gap-2">
        <input type="number" min={1} max={200} value={count} onChange={e => setCount(e.target.value)} disabled={locked}
          aria-label={tx("Number of crates")} className="w-24 border rounded px-2 py-1.5 text-sm" />
        <Button variant="secondary" onClick={() => pack.mutate()} disabled={locked || pack.isPending || !(parseInt(count) > 0)}>
          {crates.length ? tx("Repack") : tx("Pack into crates")}
        </Button>
        <Button variant="secondary" onClick={printLabels} disabled={!crates.length}>{tx("Print crate labels")}</Button>
        <span className="text-xs text-gray-500">{tx("Put the printed delivery note in the first crate.")}</span>
      </div>
      {msg && <p className="text-xs text-red-600">{msg}</p>}
      {crates.length > 0 && (
        <ul className="text-sm grid grid-cols-2 sm:grid-cols-4 gap-2">
          {crates.map(c => (
            <li key={c.id} className="border rounded px-2 py-1 font-mono text-xs flex justify-between">
              <span>{c.code}</span><span className="text-gray-500">{c.status}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function TripLoad({ tripId, canLoad }: { tripId: string; canLoad: boolean }) {
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const { data } = useQuery({ queryKey: ["trip-load", tripId], queryFn: () => deliveryApi.tripLoad(tripId) });
  const scan = useMutation({
    mutationFn: (c: string) => deliveryApi.loadScan(tripId, c),
    onSuccess: (r) => {
      setMsg({ ok: true, text: r.duplicate ? `${r.code}: ${tx("already loaded")}` : `${r.code} → ${tx("Stop")} ${r.stop}` });
      setCode("");
      qc.invalidateQueries({ queryKey: ["trip-load", tripId] });
      qc.invalidateQueries({ queryKey: ["delivery-trips"] });
    },
    onError: (e) => { setMsg({ ok: false, text: errText(e) }); setCode(""); },
  });
  if (!data) return null;
  if (!data.expected && !data.empties_collected) return <p className="text-xs text-gray-400">{tx("No crates packed for this trip.")}</p>;
  return (
    <div className="space-y-2">
      <p className="text-sm font-semibold text-gray-700">
        {tx("Loading")}: {data.loaded}/{data.expected} {tx("crates")}
        {data.empties_collected > 0 && <span className="ml-2 text-xs text-gray-500">· {tx("Empty crates collected")}: {data.empties_collected}</span>}
      </p>
      {canLoad && (
        <div className="flex gap-2">
          <input autoFocus value={code} onChange={e => setCode(e.target.value)} placeholder={tx("Scan crate label")}
            aria-label={tx("Scan crate label")} className="flex-1 border rounded px-2 py-1.5 text-sm font-mono"
            onKeyDown={e => { if (e.key === "Enter" && code.trim()) scan.mutate(code.trim()); }} />
          <BarcodeScanButton onScan={c => scan.mutate(c)} label={tx("Camera")} />
        </div>
      )}
      {msg && <p className={`text-sm font-medium ${msg.ok ? "text-green-700" : "text-red-700"}`}>{msg.text}</p>}
      <p className="text-xs text-gray-500">{tx("Load the last stop first.")}</p>
      <ul className="space-y-1 max-h-60 overflow-y-auto">
        {data.crates.map(c => (
          <li key={c.code} className={`flex justify-between rounded px-2 py-1 text-xs font-mono ${c.loaded ? "bg-green-50 text-green-800" : "bg-amber-50 text-amber-800"}`}>
            <span>{tx("Stop")} {c.stop} · {c.code}</span><span>{c.loaded ? tx("Loaded") : tx("Missing")}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
