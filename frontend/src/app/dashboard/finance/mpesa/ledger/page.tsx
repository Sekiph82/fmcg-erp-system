"use client";
// M57.S01.T006 (E9): one M-Pesa STK ledger across payment links, sales orders and van sales, with what needs a person.
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { RequirePermission } from "@/components/PermissionGuard";
import { lx, tx } from "@/lib/i18n/core";

type Item = { id: string; channel: string; reference: string; phone: string | null; amount: string; currency: string; status: string;
  receipt: string | null; checkout_request_id: string | null; result_description: string | null; created_at: string | null; attention: string[] };
type Sum = { channel: string; status: string; count: number; amount: string };
const CHANNELS: Record<string, string> = lx(() => ({ integration: tx("Payment link"), sales_order: tx("Sales order"), van_sales: tx("Van sales") }));
const REASONS: Record<string, string> = lx(() => ({
  stale_pending: tx("No callback after 15 minutes"),
  success_without_receipt: tx("Paid without a receipt number"),
  duplicate_checkout_id: tx("Checkout id used on two channels"),
  amount_mismatch_open: tx("Paid amount differs (open in the reliability console)"),
}));
const err = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail; return typeof d === "string" ? d : tx("Something went wrong."); };

function Ledger() {
  const [data, setData] = useState<{ summary: Sum[]; items: Item[] } | null>(null);
  const [channel, setChannel] = useState("");
  const [attention, setAttention] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => {
    const params: Record<string, string> = {};
    if (channel) params.channel = channel;
    if (attention) params.attention = "true";
    apiClient.get("/api/v1/integrations/mpesa/ledger", { params }).then((r) => setData(r.data)).catch((e) => setMsg(err(e)));
  }, [channel, attention]);
  useEffect(() => { load(); }, [load]);
  const channels = Object.keys(CHANNELS);
  const statuses = Array.from(new Set((data?.summary ?? []).map((s) => s.status))).sort();
  const cell = (c: string, st: string) => data?.summary.find((s) => s.channel === c && s.status === st);
  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-4 text-sm">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("M-Pesa transaction ledger")}</h1>
        <p className="text-gray-500 mt-1">{tx("Every STK payment request from payment links, sales orders and van sales in one ledger. Rows that need a person are flagged; amount mismatches are resolved in the reliability console.")}</p>
        <a className="text-indigo-600 underline text-xs" href="/dashboard/finance/mpesa">{tx("Statement reconciliation")}</a>
      </div>
      {msg && <p role="status" className="text-red-700">{msg}</p>}
      <div className="bg-white rounded-xl border p-3 overflow-x-auto" data-testid="mpesa-ledger-summary">
        <table className="text-xs w-full"><thead><tr className="text-left"><th>{tx("Channel")}</th>{statuses.map((st) => <th key={st} className="px-2">{st}</th>)}</tr></thead>
          <tbody>{channels.map((c) => <tr key={c} className="border-t"><td className="py-1">{CHANNELS[c]}</td>
            {statuses.map((st) => { const v = cell(c, st); return <td key={st} className="px-2">{v ? `${v.count} · KES ${Number(v.amount).toLocaleString()}` : "—"}</td>; })}</tr>)}</tbody></table>
      </div>
      <div className="flex flex-wrap gap-3 items-center text-xs">
        <label>{tx("Channel")}{" "}<select className="border rounded px-2 py-1" value={channel} onChange={(e) => setChannel(e.target.value)}>
          <option value="">{tx("All")}</option>{channels.map((c) => <option key={c} value={c}>{CHANNELS[c]}</option>)}</select></label>
        <label><input type="checkbox" checked={attention} onChange={(e) => setAttention(e.target.checked)} /> {tx("Needs attention only")}</label>
      </div>
      <div className="bg-white rounded-xl border overflow-x-auto" data-testid="mpesa-ledger-items">
        {!data && <p className="p-3">{tx("Loading…")}</p>}
        {data?.items.length === 0 && <p className="p-3 text-gray-500">{tx("Nothing here.")}</p>}
        {!!data?.items.length && <table className="text-xs w-full"><thead><tr className="text-left"><th className="p-2">{tx("Date")}</th><th>{tx("Channel")}</th><th>{tx("Reference")}</th>
          <th>{tx("Phone")}</th><th>{tx("Amount")}</th><th>{tx("Status")}</th><th>{tx("Receipt")}</th><th>{tx("Needs attention")}</th></tr></thead>
          <tbody>{data.items.map((i) => <tr key={i.id} className={`border-t align-top ${i.attention.length ? "border-l-4 border-l-amber-500" : ""}`}>
            <td className="p-2 whitespace-nowrap">{i.created_at ? new Date(i.created_at).toLocaleString() : "—"}</td><td>{CHANNELS[i.channel] ?? i.channel}</td>
            <td className="font-mono">{i.reference}</td><td>{i.phone ?? "—"}</td><td>{i.currency} {Number(i.amount).toLocaleString()}</td><td>{i.status}</td>
            <td className="font-mono">{i.receipt ?? "—"}</td><td>{i.attention.map((a) => <div key={a} className="text-amber-800">{REASONS[a] ?? a}</div>)}</td></tr>)}</tbody></table>}
      </div>
    </div>
  );
}

export default function MpesaLedgerPage() {
  return <RequirePermission permission="mpesa.view_transactions"><Ledger /></RequirePermission>;
}
