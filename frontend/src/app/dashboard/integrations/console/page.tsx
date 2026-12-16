"use client";
// Integration console (M36.S05.T003): evidence-based health per connector — never a fake "synced".
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { tx, lx } from "@/lib/i18n/core";

interface Row {
  provider: string; label: string; capability: string; health: string; credentials: "SET" | "NOT_SET" | null;
  last_success_at: string | null; last_failure_at: string | null; last_error: string | null;
  consecutive_failures: number; next_retry_at: string | null; can_sync: boolean; needs_target?: boolean; configured_in?: { key: string; route: string } | null; can_test?: boolean; screen: string | null; notes: string;
  last_test?: { state: string | null; at: string; detail: string | null } | null; category?: string; sla_minutes?: number;
}
interface SyncTarget { id: string; label: string }
interface Console { connectors: Row[]; mappings: Record<string, Record<string, unknown>>; generated_at: string }

const HEALTH: Record<string, [string, string]> = lx(() => ({
  HEALTHY: ["Working", "bg-emerald-100 text-emerald-800"],
  FAILING: ["Failing", "bg-red-100 text-red-700"],
  NO_DATA: [tx("No runs yet"), "bg-gray-100 text-gray-700"],
  NOT_CONNECTED: [tx("Not connected"), "bg-amber-100 text-amber-800"],
  STUB_ONLY: [tx("Not available"), "bg-gray-100 text-gray-500"],
  SIMULATED: [tx("Simulation only"), "bg-blue-50 text-blue-700"],
  DISABLED: [tx("Disabled by default"), "bg-gray-100 text-gray-500"],
}));
const CONFIGURED_IN: Record<string, string> = lx(() => ({
  provider_keys: tx("Integrations > Provider Keys"),
  card_payments: tx("Sales > Invoice > Card payments"),
  esign: tx("E-signature settings"),
  sso: tx("Security > Single sign-on"),
  data_sync: tx("CRM > Data sync"),
  warehouse_exports: tx("Security > Warehouse exports"),
  mailboxes: tx("E-mail > Mailboxes"),
}));
const when = (v: string | null) => (v ? new Date(v).toLocaleString() : "—");

export default function IntegrationConsolePage() {
  const [data, setData] = useState<Console | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [targets, setTargets] = useState<Record<string, SyncTarget[]>>({});
  const [choice, setChoice] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      const d = (await apiClient.get<Console>("/api/v1/integrations/console")).data;
      setData(d);
      // connectors that run one chosen item (a data sync, an export job): offer the items this person may run
      const pick = d.connectors.filter((r) => r.needs_target && r.can_sync);
      const found = await Promise.all(pick.map(async (r) => {
        try { return [r.provider, (await apiClient.get<SyncTarget[]>(`/api/v1/integrations/console/${r.provider}/sync-targets`)).data] as const; }
        catch { return [r.provider, [] as SyncTarget[]] as const; }
      }));
      setTargets(Object.fromEntries(found));
    } catch { setMsg({ ok: false, text: tx("Could not load the integration console.") }); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const sync = async (r: Row) => {
    setBusy(r.provider); setMsg(null);
    try {
      const res = (await apiClient.post(`/api/v1/integrations/console/${r.provider}/sync`, null, { params: r.needs_target ? { target: choice[r.provider] } : undefined })).data as { status: string; result: Record<string, number>; error: string | null };
      const detail = Object.entries(res.result ?? {}).map(([k, v]) => `${k} ${v}`).join(", ");
      setMsg({ ok: res.status === "SUCCESS", text: res.status === "SUCCESS" ? `${r.label}: done${detail ? ` (${detail})` : ""}.` : tx("{label} failed: {error}", { label: r.label, error: res.error ?? "see the log" }) });
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: unknown; retry_at?: string } } })?.response?.data;
      const text = typeof d?.detail === "string" ? d.detail : (d?.detail as { detail?: string })?.detail ?? tx("Sync was refused.");
      setMsg({ ok: false, text: d?.retry_at ? `${text} Next try after ${when(d.retry_at)}.` : text });
    } finally { setBusy(null); await load(); }
  };

  // INT-R027: a test that reached no provider is labelled as such, never as a provider OK
  const testState = (st: string | null) => st === "INTERNAL_OK" ? tx("Works inside the ERP (no provider contacted)")
    : st === "SIMULATED" ? tx("Simulation (no provider contacted)") : st === "OK" ? tx("Provider answered") : (st ?? "");
  const test = async (r: Row) => {
    setBusy(r.provider); setMsg(null);
    try {
      const res = (await apiClient.post(`/api/v1/integrations/console/${r.provider}/test`)).data as { state: string; detail: string };
      setMsg({ ok: ["OK", "INTERNAL_OK", "SIMULATED"].includes(res.state), text: `${r.label}: ${testState(res.state)} - ${res.detail}` });
    } catch { setMsg({ ok: false, text: tx("The connection test could not be run.") }); }
    finally { setBusy(null); await load(); }
  };

  const m = data?.mappings;
  const tally = (o?: Record<string, unknown>) => o && Object.keys(o).length ? Object.entries(o).map(([k, v]) => `${k} ${v}`).join(" · ") : "none";
  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold text-gray-900">{tx("Integration console")}</h2>
        <p className="text-xs text-gray-500">{tx("Health comes only from recorded runs. Secrets are never shown — only whether they are set.")}</p>
      </div>
      {msg && <p role="status" className={`text-sm rounded px-3 py-2 ${msg.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700"}`}>{msg.text}</p>}
      {!data ? <p className="text-sm text-gray-500">{tx("Loading…")}</p> : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {data.connectors.map((r) => {
              const [label, cls] = HEALTH[r.health] ?? [r.health, "bg-gray-100 text-gray-700"];
              return (
                <div key={r.provider} className="bg-white border rounded-xl p-4 space-y-2" data-testid={`connector-${r.provider}`}>
                  <div className="flex items-start justify-between gap-2">
                    <p className="font-medium text-gray-900 text-sm">{r.label}</p>
                    <span className={`shrink-0 text-xs rounded-full px-2 py-0.5 ${cls}`}>{label}</span>
                  </div>
                  <dl className="text-xs text-gray-600 grid grid-cols-2 gap-x-2 gap-y-1">
                    {r.configured_in && <><dt>{tx("Set up in")}</dt><dd><a href={r.configured_in.route} className="text-blue-700 underline">{CONFIGURED_IN[r.configured_in.key] ?? r.configured_in.key}</a></dd></>}
                    <dt>{tx("Credentials")}</dt><dd>{r.credentials === null ? tx("not needed") : r.credentials === "SET" ? tx("set") : tx("not set")}</dd>
                    <dt>{tx("Last success")}</dt><dd>{when(r.last_success_at)}</dd>
                    {r.last_test && <><dt>{tx("Last test")}</dt><dd>{testState(r.last_test.state)} · {when(r.last_test.at)}</dd></>}
                    {r.consecutive_failures > 0 && <><dt>{tx("Failures in a row")}</dt><dd>{r.consecutive_failures}</dd></>}
                    {r.next_retry_at && <><dt>{tx("Next retry")}</dt><dd>{when(r.next_retry_at)}</dd></>}
                  </dl>
                  {r.last_error && <p className="text-xs text-red-700 break-words">{r.last_error}</p>}
                  <div className="flex flex-wrap gap-2 pt-1">
                    {r.can_sync && r.needs_target && (
                      <select aria-label={tx("Choose what to run")} value={choice[r.provider] ?? ""} onChange={(e) => setChoice((c) => ({ ...c, [r.provider]: e.target.value }))}
                        className="text-xs border rounded px-2 py-1.5 max-w-full">
                        <option value="">{(targets[r.provider] ?? []).length ? tx("Choose what to run") : tx("Nothing you may run")}</option>
                        {(targets[r.provider] ?? []).map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
                      </select>
                    )}
                    {r.can_sync && (
                      <button onClick={() => sync(r)} disabled={busy !== null || !!r.next_retry_at || (!!r.needs_target && !choice[r.provider])}
                        className="text-xs rounded bg-blue-600 text-white px-3 py-1.5 disabled:opacity-50">
                        {busy === r.provider ? tx("Syncing…") : tx("Sync now")}
                      </button>
                    )}
                    {r.can_test && (
                      <button onClick={() => test(r)} disabled={busy !== null}
                        className="text-xs rounded border border-blue-600 text-blue-700 px-3 py-1.5 disabled:opacity-50">
                        {tx("Test connection")}
                      </button>
                    )}
                    {r.screen && <a href={r.screen} className="text-xs rounded border px-3 py-1.5 text-gray-700">{tx("Open")}</a>}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="bg-white border rounded-xl p-4 text-xs text-gray-700 space-y-1">
            <p className="font-semibold text-gray-900 text-sm mb-1">{tx("Mapping health")}</p>
            <p>{tx("Shop orders:")} {tally(m?.ecommerce_orders)}</p>
            <p>{tx("Shop products:")} {tally(m?.ecommerce_products)}</p>
            <p>{tx("Mailboxes:")} {String(m?.mailboxes?.connected ?? 0)} {tx("connected,")} {String(m?.mailboxes?.with_errors ?? 0)} {tx("with errors")}</p>
            <p>{tx("Webhook deliveries:")} {tally(m?.webhooks?.by_status as Record<string, unknown>)}</p>
          </div>
        </>
      )}
    </div>
  );
}
