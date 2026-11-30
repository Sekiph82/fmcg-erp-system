"use client";

import { useEffect, useState } from "react";
import { crmApi, TEMPERATURE_LABELS } from "@/lib/crm_pipeline";
import { buildChanges, EMPTY_BULK, refusal, type BulkForm } from "@/lib/crm_bulk";
import { EntityPicker } from "@/components/EntityPicker";
import { tx } from "@/lib/i18n/core";

/** Bulk edit of the selected CRM records (owner, temperature, next action date, team, territory). All or nothing on the server. */
export function CrmBulkEditBar({ ids, onDone, onClear }: { ids: string[]; onDone: () => void; onClear: () => void }) {
  const [form, setForm] = useState<BulkForm>(EMPTY_BULK);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [teams, setTeams] = useState<{ id: string; name: string }[]>([]);
  const [territories, setTerritories] = useState<{ id: string; name: string }[]>([]);
  const active = ids.length > 0;
  useEffect(() => {   // a user who may not list them simply gets no choices
    if (!active) return;
    crmApi.getTeams().then(/* records store the team code, not its id */ (t) => setTeams(t.filter((x) => x.active_flag).map((x) => ({ id: x.code, name: x.name })))).catch(() => setTeams([]));
    crmApi.getTerritories(true).then((t) => setTerritories(t.map((x) => ({ id: x.id, name: x.territory_name })))).catch(() => setTerritories([]));
  }, [active]);
  if (ids.length === 0) return null;
  const apply = async () => {
    const changes = buildChanges(form);
    if (Object.keys(changes).length === 0) { setMsg(tx("Choose at least one change.")); return; }
    setBusy(true);
    try {
      const res = await crmApi.bulkEdit(ids, changes);
      setMsg(tx("Updated {n} records.", { n: res.updated }));
      setForm(EMPTY_BULK);
      onDone();
    } catch (e) {
      const r = (e as { response?: { status?: number; data?: { detail?: unknown } } }).response;
      const why = refusal(r?.status, r?.data?.detail);
      setMsg(tx(why.key, why.values));
    }
    setBusy(false);
  };
  return (
    <div role="region" aria-label={tx("Bulk edit")} data-testid="crm-bulk-edit" className="flex flex-wrap items-end gap-3 rounded-xl border bg-white p-3 text-sm shadow-sm">
      <span className="font-medium text-gray-800" data-testid="crm-bulk-count">{tx("{n} selected", { n: ids.length })}</span>
      <div className="w-56 text-xs text-gray-600">{tx("Owner")}
        <EntityPicker kind="user" label={tx("Owner")} value={form.owner} onChange={(id) => setForm((f) => ({ ...f, owner: id || "" }))} placeholder={tx("(no change)")} />
      </div>
      <label className="text-xs text-gray-600">{tx("Set temperature")}
        <select aria-label={tx("Set temperature")} className="block rounded-lg border px-2 py-1.5 text-sm" value={form.temperature} onChange={(e) => setForm((f) => ({ ...f, temperature: e.target.value }))}>
          <option value="">{tx("(no change)")}</option>
          {Object.entries(TEMPERATURE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      <label className="text-xs text-gray-600">{tx("Next action date")}
        <input type="date" aria-label={tx("Next action date")} className="block rounded-lg border px-2 py-1.5 text-sm" value={form.nextActionDate} onChange={(e) => setForm((f) => ({ ...f, nextActionDate: e.target.value }))} />
      </label>
      {([["team", tx("Team"), teams], ["territory", tx("Territory"), territories]] as const).map(([k, label, rows]) => rows.length > 0 && (
        <label key={k} className="text-xs text-gray-600">{label}
          <select aria-label={label} className="block rounded-lg border px-2 py-1.5 text-sm" value={form[k]} onChange={(e) => setForm((f) => ({ ...f, [k]: e.target.value }))}>
            <option value="">{tx("(no change)")}</option>
            {rows.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        </label>
      ))}
      <button type="button" disabled={busy} onClick={apply} className="rounded-lg bg-blue-600 px-3 py-1.5 text-white hover:bg-blue-700 disabled:opacity-50">{tx("Apply to selected")}</button>
      <button type="button" onClick={() => { setMsg(null); onClear(); }} className="rounded-lg border px-3 py-1.5">{tx("Clear selection")}</button>
      {msg && <p role="status" className="basis-full text-xs text-gray-700">{msg}</p>}
    </div>
  );
}
