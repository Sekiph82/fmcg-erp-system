"use client";
// Connectors that ship switched off (Gmail, Google Calendar, cloud warehouse ...): an integrations administrator turns them on or
// off with a written reason (10+ characters); every change is audited. Production stays gated by the connector's own flags.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

interface Item {
  provider: string; connector_code: string; label: string; notes: string; enabled: boolean; reason: string | null; by: string | null; at: string | null;
  effective_status: string; can_execute_in_production: boolean; production_blocked_reason: string | null;
}
const MIN_REASON = 10;

export default function OffByDefaultPanel({ onChanged }: { onChanged?: () => void }) {
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ["connector-enablement"],
    queryFn: async () => (await apiClient.get<{ can_administer: boolean; connectors: Item[] }>("/api/v1/integrations/marketplace/enablement")).data,
  });
  const [open, setOpen] = useState<Item | null>(null);
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: async (item: Item) =>
      (await apiClient.post(`/api/v1/integrations/marketplace/${item.connector_code}/enablement`, { enabled: !item.enabled, reason: reason.trim() })).data,
    onSuccess: () => { setOpen(null); setReason(""); qc.invalidateQueries({ queryKey: ["connector-enablement"] }); onChanged?.(); },
  });
  const err = (save.error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  if (!data || data.connectors.length === 0) return null;

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" aria-label={tx("Off by default")}>
      <div>
        <h2 className="font-semibold text-gray-900">{tx("Off by default")}</h2>
        <p className="text-xs text-gray-500">{tx("These connectors are switched off until an integrations administrator turns them on with a written reason. Production use stays blocked until the connector is approved for it.")}</p>
      </div>
      <ul className="divide-y">
        {data.connectors.map((c) => (
          <li key={c.provider} className="py-2 flex flex-wrap items-start justify-between gap-2" data-testid={`off-by-default-${c.connector_code}`}>
            <div className="min-w-0">
              <p className="text-sm font-medium text-gray-900">{c.label}
                <span className={`ml-2 text-xs rounded-full px-2 py-0.5 ${c.enabled ? "bg-amber-100 text-amber-800" : "bg-gray-100 text-gray-600"}`}>{c.enabled ? tx("On") : tx("Off")}</span>
              </p>
              {c.reason && <p className="text-xs text-gray-600">{tx("Reason")}: {c.reason} ({c.by}, {c.at ? new Date(c.at).toLocaleString() : ""})</p>}
              {c.enabled && !c.can_execute_in_production && <p className="text-xs text-gray-500">{tx("Not available in production yet.")}</p>}
            </div>
            {data.can_administer && (
              <button type="button" onClick={() => { setOpen(c); setReason(""); save.reset(); }} className="text-xs rounded border px-3 py-1.5 hover:bg-gray-50">
                {c.enabled ? tx("Turn off") : tx("Turn on")}
              </button>
            )}
          </li>
        ))}
      </ul>
      {open && (
        <div role="dialog" aria-modal="true" aria-label={open.label} className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <form className="bg-white rounded-xl p-5 w-full max-w-md space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(open); }}>
            <h3 className="font-semibold">{open.enabled ? tx("Turn off {name}", { name: open.label }) : tx("Turn on {name}", { name: open.label })}</h3>
            <label className="block text-sm">
              <span className="text-gray-700">{tx("Reason (at least 10 characters)")}</span>
              <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} maxLength={500} className="mt-1 w-full border rounded-lg px-3 py-2" />
            </label>
            {typeof err === "string" && <p className="text-sm text-red-600">{err}</p>}
            <div className="flex gap-2">
              <button type="button" onClick={() => setOpen(null)} className="flex-1 py-2 border rounded-lg text-sm">{tx("Cancel")}</button>
              <button type="submit" disabled={save.isPending || reason.trim().length < MIN_REASON} className="flex-1 py-2 bg-blue-600 text-white rounded-lg text-sm disabled:opacity-50">
                {save.isPending ? tx("Saving…") : tx("Confirm")}
              </button>
            </div>
          </form>
        </div>
      )}
    </section>
  );
}
