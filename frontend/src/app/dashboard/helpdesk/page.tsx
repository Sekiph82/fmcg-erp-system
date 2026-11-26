"use client";

import dynamic from "next/dynamic";
import { ModuleWorkspace } from "@/components/workspace";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  helpdeskApi, Ticket, TicketStatus, TicketCategory, TicketPriority,
  TicketCreate, STATUS_COLOR, PRIORITY_COLOR, fmtDate,
} from "@/lib/helpdesk";
import { salesApi } from "@/lib/sales";
import { Button } from "@/components/ui/Button";
import { apiClient, API_ORIGIN } from "@/lib/api";
import { tx } from "@/lib/i18n/core";
import { enumLabel } from "@/lib/enum-labels";

interface TicketFile { id: string; file_name: string; size: number; from_customer: boolean; customer_visible: boolean; downloadable: boolean; scan_status: string }

/** M36.S04.T004 files on a ticket: customer uploads from the portal, and staff files shared on approval. */
function TicketFiles({ ticketId }: { ticketId: string }) {
  const qc = useQueryClient();
  const key = ["ticket-files", ticketId];
  const files = useQuery({ queryKey: key, queryFn: () => apiClient.get<TicketFile[]>(`/api/v1/helpdesk/tickets/${ticketId}/attachments`).then((r) => r.data), retry: false });
  const [shareNew, setShareNew] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: key });
  const msg = (e: unknown) => ((e as { response?: { data?: { detail?: string } } }).response?.data?.detail ?? tx("Request failed."));
  if (files.isError) return null;  // no quality access: the section is hidden
  return (
    <div className="border-t pt-3 space-y-2">
      <p className="text-xs font-semibold text-gray-500">{tx("FILES (")}{files.data?.length ?? 0})</p>
      {(files.data ?? []).map((f) => (
        <div key={f.id} className="flex flex-wrap items-center gap-2 text-xs">
          {f.downloadable
            ? <a className="text-indigo-600 underline break-all" href={`${API_ORIGIN}/api/v1/helpdesk/attachments/${f.id}/download`}>{f.file_name}</a>
            : <span className="break-all" title={tx("Malware scan: {scan_status}", { scan_status: f.scan_status })}>{f.file_name} {tx("(quarantined:")} {f.scan_status.toLowerCase().replace("_", " ")})</span>}
          <span className="text-gray-400">{f.from_customer ? tx("from customer") : tx("ours")} · {Math.max(1, Math.round(f.size / 1024))} KB</span>
          {!f.from_customer && (
            <label className="flex items-center gap-1">
              <input type="checkbox" checked={f.customer_visible} onChange={async (e) => {
                try { await apiClient.post(`/api/v1/helpdesk/attachments/${f.id}/share`, { share_with_customer: e.target.checked }); refresh(); }
                catch (x) { setErr(msg(x)); }
              }} />
              {tx("shared with customer")}
            </label>
          )}
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label className="text-indigo-600 cursor-pointer">
          <input type="file" className="sr-only" accept=".pdf,.png,.jpg,.jpeg,.txt,.csv,.docx,.xlsx" onChange={async (e) => {
            const f = e.target.files?.[0]; e.target.value = ""; if (!f) return;
            const fd = new FormData(); fd.append("file", f); fd.append("share_with_customer", String(shareNew));
            try { await apiClient.post(`/api/v1/helpdesk/tickets/${ticketId}/attachments`, fd); setErr(null); refresh(); }
            catch (x) { setErr(msg(x)); }
          }} />
          {tx("+ Attach file")}
        </label>
        <label className="flex items-center gap-1"><input type="checkbox" checked={shareNew} onChange={(e) => setShareNew(e.target.checked)} /> {tx("share with customer")}</label>
      </div>
      {err && <p role="alert" className="text-xs text-red-600">{err}</p>}
    </div>
  );
}

// ── KPI card ─────────────────────────────────────────────────────────────────

function KpiCard({ label, value, accent }: { label: string; value: string | number; accent?: string }) {
  return (
    <div className={`bg-white rounded-xl border p-4 flex flex-col gap-1 ${accent ?? ""}`}>
      <span className="text-xs text-gray-500 font-medium">{label}</span>
      <span className="text-2xl font-bold text-gray-900">{value}</span>
    </div>
  );
}

// ── Badges ────────────────────────────────────────────────────────────────────

function StatusBadge({ s }: { s: TicketStatus }) {
  return <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${STATUS_COLOR[s]}`}>{s.replace("_", " ")}</span>;
}

function PriorityBadge({ p }: { p: TicketPriority }) {
  return <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${PRIORITY_COLOR[p]}`}>{p}</span>;
}

// ── Create modal ──────────────────────────────────────────────────────────────

function CreateModal({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const { data: customers = [] } = useQuery({ queryKey: ["customers"], queryFn: () => salesApi.listCustomers() });
  const [form, setForm] = useState<TicketCreate>({
    category: "QUALITY",
    priority: "MEDIUM",
    source: "MANUAL",
    subject: "",
    description: "",
  });

  const mut = useMutation({
    mutationFn: () => helpdeskApi.create({ ...form, description: form.description || undefined }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["helpdesk"] }); onClose(); },
  });

  const categories: TicketCategory[] = ["QUALITY", "DELIVERY", "BILLING", "PRODUCT", "OTHER"];
  const priorities: TicketPriority[] = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-lg p-6 space-y-4">
        <div className="flex justify-between items-center">
          <h2 className="text-lg font-bold">{tx("New Support Ticket")}</h2>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-xl">✕</button>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="text-sm font-medium text-gray-700">{tx("Customer")}</label>
            <select className="w-full border rounded px-3 py-2 text-sm mt-1"
              value={form.customer_id ?? ""} onChange={e => setForm({ ...form, customer_id: e.target.value || undefined })}>
              <option value="">{tx("— None / Anonymous —")}</option>
              {customers.map(c => <option key={c.id} value={c.id}>{c.name} ({c.code})</option>)}
            </select>
          </div>
          <div>
            <label className="text-sm font-medium text-gray-700">{tx("Source")}</label>
            <select className="w-full border rounded px-3 py-2 text-sm mt-1"
              value={form.source} onChange={e => setForm({ ...form, source: e.target.value as TicketCreate["source"] })}>
              {["PHONE", "EMAIL", "PORTAL", "WHATSAPP", "MANUAL"].map(s => <option key={s} value={s}>{enumLabel(s)}</option>)}
            </select>
          </div>
          <div>
            <label className="text-sm font-medium text-gray-700">{tx("Category *")}</label>
            <select className="w-full border rounded px-3 py-2 text-sm mt-1"
              value={form.category} onChange={e => setForm({ ...form, category: e.target.value as TicketCategory })}>
              {categories.map(c => <option key={c} value={c}>{enumLabel(c)}</option>)}
            </select>
          </div>
          <div>
            <label className="text-sm font-medium text-gray-700">{tx("Priority *")}</label>
            <select className="w-full border rounded px-3 py-2 text-sm mt-1"
              value={form.priority} onChange={e => setForm({ ...form, priority: e.target.value as TicketPriority })}>
              {priorities.map(p => <option key={p} value={p}>{enumLabel(p)}</option>)}
            </select>
          </div>
        </div>

        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Subject *")}</label>
          <input className="w-full border rounded px-3 py-2 text-sm mt-1" value={form.subject}
            onChange={e => setForm({ ...form, subject: e.target.value })} placeholder={tx("Describe the issue briefly")} />
        </div>
        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Description")}</label>
          <textarea className="w-full border rounded px-3 py-2 text-sm mt-1" rows={3}
            value={form.description ?? ""} onChange={e => setForm({ ...form, description: e.target.value })}
            placeholder={tx("Full details, product batch, order reference…")} />
        </div>

        <div className="flex gap-2 justify-end pt-2">
          <Button variant="secondary" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={() => mut.mutate()} disabled={!form.subject || mut.isPending}>
            {mut.isPending ? tx("Creating…") : tx("Create Ticket")}
          </Button>
        </div>
        {mut.isError && <p className="text-xs text-red-600">{(mut.error as Error).message}</p>}
      </div>
    </div>
  );
}

// ── Ticket detail / action panel ──────────────────────────────────────────────

function TicketDetail({ ticket, onClose }: { ticket: Ticket; onClose: () => void }) {
  const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const [isInternal, setIsInternal] = useState(false);
  const [satScore, setSatScore] = useState<number>(5);
  const [showClose, setShowClose] = useState(false);
  const [resNotes, setResNotes] = useState("");

  const useTicketMutation = (fn: () => Promise<unknown>) =>
    useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: ["helpdesk"] }) });

  const escalateM = useTicketMutation(() => helpdeskApi.escalate(ticket.id));
  const resolveM  = useTicketMutation(() => helpdeskApi.resolve(ticket.id, resNotes || undefined));
  const closeM    = useTicketMutation(() => helpdeskApi.close(ticket.id, satScore));
  const reopenM   = useTicketMutation(() => helpdeskApi.reopen(ticket.id));
  const commentM  = useTicketMutation(() => helpdeskApi.addComment(ticket.id, comment, isInternal).then(r => { setComment(""); return r; }));

  const busy = escalateM.isPending || resolveM.isPending || closeM.isPending || reopenM.isPending || commentM.isPending;

  const slaLabel = ticket.sla_breached
    ? <span className="text-xs text-red-600 font-semibold">{tx("SLA BREACHED")}</span>
    : <span className="text-xs text-green-600">{tx("Within SLA")}</span>;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-2xl max-h-[90vh] overflow-y-auto p-6 space-y-4">
        <div className="flex justify-between items-start">
          <div>
            <h2 className="text-lg font-bold text-gray-900">{ticket.ticket_no} — {ticket.subject}</h2>
            <div className="flex gap-2 mt-1">
              <StatusBadge s={ticket.status} />
              <PriorityBadge p={ticket.priority} />
              {slaLabel}
            </div>
          </div>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-xl">✕</button>
        </div>

        <div className="grid grid-cols-2 gap-3 text-sm text-gray-600 bg-gray-50 rounded-lg p-3">
          <div><span className="font-medium">{tx("Customer:")}</span> {ticket.customer_name ?? "—"}</div>
          <div><span className="font-medium">{tx("Category:")}</span> {ticket.category}</div>
          <div><span className="font-medium">{tx("Source:")}</span> {ticket.source}</div>
          <div><span className="font-medium">SLA:</span> {ticket.sla_hours}{tx("h")}</div>
          <div><span className="font-medium">{tx("Assigned to:")}</span> {ticket.assigned_to_name ?? tx("Unassigned")}</div>
          <div><span className="font-medium">{tx("Lot #:")}</span> {ticket.lot_number ?? "—"}</div>
          <div><span className="font-medium">{tx("Opened:")}</span> {fmtDate(ticket.created_at)}</div>
          <div><span className="font-medium">{tx("First response:")}</span> {fmtDate(ticket.first_response_at)}</div>
          {ticket.resolved_at && <div><span className="font-medium">{tx("Resolved:")}</span> {fmtDate(ticket.resolved_at)}</div>}
          {ticket.customer_satisfaction && (
            <div><span className="font-medium">CSAT:</span> {"★".repeat(ticket.customer_satisfaction)}{"☆".repeat(5 - ticket.customer_satisfaction)}</div>
          )}
        </div>

        {ticket.description && (
          <div>
            <p className="text-xs font-semibold text-gray-500 mb-1">DESCRIPTION</p>
            <p className="text-sm text-gray-700 whitespace-pre-wrap">{ticket.description}</p>
          </div>
        )}

        {/* Actions */}
        {ticket.status !== "CLOSED" && (
          <div className="flex flex-wrap gap-2 border-t pt-3">
            {ticket.status !== "ESCALATED" && ticket.status !== "RESOLVED" && (
              <button disabled={busy} onClick={() => escalateM.mutate()}
                className="text-xs px-3 py-1.5 rounded bg-orange-50 text-orange-700 border border-orange-200 hover:bg-orange-100">
                {tx("Escalate")}
              </button>
            )}
            {ticket.status !== "RESOLVED" && (
              <div className="flex gap-1">
                <input className="border rounded px-2 py-1 text-xs w-40" placeholder={tx("Resolution notes…")}
                  value={resNotes} onChange={e => setResNotes(e.target.value)} />
                <button disabled={busy} onClick={() => resolveM.mutate()}
                  className="text-xs px-3 py-1.5 rounded bg-green-50 text-green-700 border border-green-200 hover:bg-green-100">
                  {tx("Resolve")}
                </button>
              </div>
            )}
            {!showClose ? (
              <button disabled={busy} onClick={() => setShowClose(true)}
                className="text-xs px-3 py-1.5 rounded bg-gray-100 text-gray-700 border border-gray-200 hover:bg-gray-200">
                {tx("Close")}
              </button>
            ) : (
              <div className="flex gap-1 items-center">
                <span className="text-xs text-gray-500">{tx("CSAT (1-5):")}</span>
                <select className="border rounded px-2 py-1 text-xs" value={satScore}
                  onChange={e => setSatScore(Number(e.target.value))}>
                  {[1, 2, 3, 4, 5].map(n => <option key={n} value={n}>{enumLabel(n)}</option>)}
                </select>
                <button disabled={busy} onClick={() => closeM.mutate()}
                  className="text-xs px-3 py-1.5 rounded bg-gray-200 text-gray-800 hover:bg-gray-300">
                  {tx("Confirm Close")}
                </button>
                <button onClick={() => setShowClose(false)} className="text-xs text-gray-400 hover:text-gray-600">✕</button>
              </div>
            )}
          </div>
        )}

        {(ticket.status === "RESOLVED" || ticket.status === "CLOSED") && (
          <button disabled={busy} onClick={() => reopenM.mutate()}
            className="text-xs px-3 py-1.5 rounded bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-100">
            {tx("Reopen")}
          </button>
        )}

        <TicketFiles ticketId={ticket.id} />

        {/* Comments */}
        <div className="border-t pt-3 space-y-2">
          <p className="text-xs font-semibold text-gray-500">{tx("COMMENTS & ACTIVITY (")}{ticket.comments.length})</p>
          <div className="space-y-2 max-h-48 overflow-y-auto">
            {ticket.comments.map(c => (
              <div key={c.id} className={`rounded-lg p-2.5 text-sm ${c.is_internal ? "bg-yellow-50 border border-yellow-100" : "bg-gray-50"}`}>
                <div className="flex gap-2 items-center mb-1">
                  <span className="font-medium text-gray-700 text-xs">{c.created_by_name ?? tx("User")}</span>
                  {c.is_internal && <span className="text-xs text-yellow-600 font-semibold">INTERNAL</span>}
                  <span className="text-xs text-gray-400 ml-auto">{fmtDate(c.created_at)}</span>
                </div>
                <p className="text-gray-700 whitespace-pre-wrap">{c.body}</p>
              </div>
            ))}
            {ticket.comments.length === 0 && <p className="text-xs text-gray-400">{tx("No comments yet.")}</p>}
          </div>

          {ticket.status !== "CLOSED" && (
            <div className="flex gap-2 pt-1">
              <textarea className="flex-1 border rounded px-3 py-2 text-sm" rows={2}
                placeholder={tx("Add comment…")} value={comment} onChange={e => setComment(e.target.value)} />
              <div className="flex flex-col gap-1">
                <label className="flex items-center gap-1 text-xs text-gray-600">
                  <input type="checkbox" checked={isInternal} onChange={e => setIsInternal(e.target.checked)} />
                  {tx("Internal")}
                </label>
                <button disabled={!comment || busy} onClick={() => commentM.mutate()}
                  className="text-xs px-3 py-1.5 rounded bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50">
                  {tx("Send")}
                </button>
              </div>
            </div>
          )}
        </div>

        {(escalateM.isError || resolveM.isError || closeM.isError || commentM.isError) && (
          <p className="text-xs text-red-600">{tx("Action failed — please try again.")}</p>
        )}
      </div>
    </div>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

export function HelpdeskAllTab({ defaultStatus }: { defaultStatus?: TicketStatus | "" } = {}) {
  const [statusFilter, setStatusFilter] = useState<TicketStatus | "">(defaultStatus ?? "");
  const [catFilter, setCatFilter] = useState<TicketCategory | "">("");
  const [priFilter, setPriFilter] = useState<TicketPriority | "">("");
  const [showCreate, setShowCreate] = useState(false);
  const [selected, setSelected] = useState<Ticket | null>(null);

  const { data: dash } = useQuery({ queryKey: ["helpdesk", "dashboard"], queryFn: helpdeskApi.dashboard });
  const { data: tickets = [], isLoading } = useQuery({
    queryKey: ["helpdesk", "list", statusFilter, catFilter, priFilter],
    queryFn: () => helpdeskApi.list({
      status:   statusFilter || undefined,
      category: catFilter    || undefined,
      priority: priFilter    || undefined,
    }),
  });

  const statuses:   TicketStatus[]   = ["OPEN", "IN_PROGRESS", "ESCALATED", "RESOLVED", "CLOSED"];
  const categories: TicketCategory[] = ["QUALITY", "DELIVERY", "BILLING", "PRODUCT", "OTHER"];
  const priorities: TicketPriority[] = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];

  return (
    <div className="p-6 space-y-6 max-w-7xl mx-auto">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{tx("Helpdesk & Complaints")}</h1>
          <p className="text-sm text-gray-500">{tx("Customer complaints, quality issues, and support tickets")}</p>
        </div>
        <Button onClick={() => setShowCreate(true)}>{tx("+ New Ticket")}</Button>
      </div>

      {/* KPI cards */}
      {dash && (
        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-8 gap-3">
          <KpiCard label={tx("Total")} value={dash.total_tickets} />
          <KpiCard label={tx("Open")} value={dash.open_count} />
          <KpiCard label={tx("In Progress")} value={dash.in_progress_count} />
          <KpiCard label={tx("Escalated")} value={dash.escalated_count} />
          <KpiCard label={tx("Resolved")} value={dash.resolved_count} />
          <KpiCard label={tx("Closed")} value={dash.closed_count} />
          <KpiCard label={tx("SLA Breached")} value={dash.sla_breached_count} accent={dash.sla_breached_count > 0 ? "border-red-300" : ""} />
          <KpiCard label={tx("Avg Resolution")} value={dash.avg_resolution_hours != null ? `${dash.avg_resolution_hours}h` : "—"} />
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap gap-2">
        {/* Status */}
        <div className="flex gap-1 flex-wrap">
          <button onClick={() => setStatusFilter("")}
            className={`text-xs px-3 py-1.5 rounded-full border font-medium ${statusFilter === "" ? "bg-gray-900 text-white" : "bg-white text-gray-600 border-gray-200"}`}>
            {tx("All Status")}
          </button>
          {statuses.map(s => (
            <button key={s} onClick={() => setStatusFilter(s)}
              className={`text-xs px-3 py-1.5 rounded-full border font-medium ${statusFilter === s ? "bg-gray-900 text-white" : "bg-white text-gray-600 border-gray-200"}`}>
              {s.replace("_", " ")}
            </button>
          ))}
        </div>

        <div className="h-6 border-l border-gray-200 mx-1" />

        {/* Category */}
        <div className="flex gap-1 flex-wrap">
          <button onClick={() => setCatFilter("")}
            className={`text-xs px-3 py-1.5 rounded-full border font-medium ${catFilter === "" ? "bg-blue-600 text-white" : "bg-white text-gray-600 border-gray-200"}`}>
            {tx("All Cat")}
          </button>
          {categories.map(c => (
            <button key={c} onClick={() => setCatFilter(c)}
              className={`text-xs px-3 py-1.5 rounded-full border font-medium ${catFilter === c ? "bg-blue-600 text-white" : "bg-white text-gray-600 border-gray-200"}`}>
              {c}
            </button>
          ))}
        </div>

        <div className="h-6 border-l border-gray-200 mx-1" />

        {/* Priority */}
        <div className="flex gap-1 flex-wrap">
          {priorities.map(p => (
            <button key={p} onClick={() => setPriFilter(priFilter === p ? "" : p)}
              className={`text-xs px-3 py-1.5 rounded-full border font-medium ${priFilter === p ? "bg-orange-600 text-white" : "bg-white text-gray-600 border-gray-200"}`}>
              {p}
            </button>
          ))}
        </div>
      </div>

      {/* Table */}
      <div className="bg-white rounded-xl border shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-8 text-center text-gray-400">{tx("Loading tickets…")}</div>
        ) : tickets.length === 0 ? (
          <div className="p-8 text-center text-gray-400">{tx("No tickets found. Create the first support ticket.")}</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 border-b">
                <tr>
                  {[tx("Ticket #"), tx("Customer"), tx("Subject"), tx("Category"), tx("Priority"), tx("Status"), "SLA", tx("Assigned"), tx("Opened"), tx("Actions")].map(h => (
                    <th key={h} className="px-4 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {tickets.map(t => (
                  <tr key={t.id} className="hover:bg-gray-50 cursor-pointer" onClick={() => setSelected(t)}>
                    <td className="px-4 py-3 font-mono font-medium text-gray-900">{t.ticket_no}</td>
                    <td className="px-4 py-3">
                      <div className="font-medium text-gray-900 truncate max-w-[100px]">{t.customer_name ?? "—"}</div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="truncate max-w-[180px] text-gray-800">{t.subject}</div>
                      {t.lot_number && <div className="text-xs text-gray-400">{tx("Lot:")} {t.lot_number}</div>}
                    </td>
                    <td className="px-4 py-3">
                      <span className="text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded">{t.category}</span>
                    </td>
                    <td className="px-4 py-3"><PriorityBadge p={t.priority} /></td>
                    <td className="px-4 py-3"><StatusBadge s={t.status} /></td>
                    <td className="px-4 py-3">
                      {t.sla_breached
                        ? <span className="text-xs text-red-600 font-semibold">BREACHED</span>
                        : <span className="text-xs text-green-600">{t.sla_hours}{tx("h SLA")}</span>}
                    </td>
                    <td className="px-4 py-3 text-xs text-gray-500">{t.assigned_to_name ?? "—"}</td>
                    <td className="px-4 py-3 text-xs text-gray-500">{fmtDate(t.created_at)}</td>
                    <td className="px-4 py-3">
                      <button onClick={e => { e.stopPropagation(); setSelected(t); }}
                        className="text-xs px-2 py-1 rounded bg-blue-50 text-blue-700 hover:bg-blue-100">
                        {tx("Open")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Modals */}
      {showCreate && <CreateModal onClose={() => setShowCreate(false)} />}
      {selected && <TicketDetail ticket={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}

const HelpdeskOpenPage      = dynamic(() => import("@/app/dashboard/helpdesk/open/page"),      { ssr: false });
const HelpdeskEscalatedPage = dynamic(() => import("@/app/dashboard/helpdesk/escalated/page"), { ssr: false });
const HelpdeskSLAPage       = dynamic(() => import("@/app/dashboard/helpdesk/sla/page"),       { ssr: false });
const ServiceDeskPage = dynamic(() => import("@/app/dashboard/helpdesk/service/page"), { ssr: false });
const HelpdeskPipelinesPage = dynamic(() => import("@/app/dashboard/helpdesk/pipelines/page"), { ssr: false });   // M47
const ServiceAgentPage = dynamic(() => import("@/app/dashboard/helpdesk/service-agent/page"), { ssr: false });   // M50.S01.T005-T006
const HelpdeskTicketsPage   = dynamic(() => import("@/app/dashboard/helpdesk/tickets/page"),   { ssr: false });

export default function HelpdeskPage() {
  const tabs = [
    { key: "all",       label: tx("All Tickets"), permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <HelpdeskAllTab /> },
    { key: "open",      label: tx("Open"),        permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <HelpdeskOpenPage /> },
    { key: "escalated", label: tx("Escalated"),   permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <HelpdeskEscalatedPage /> },
    { key: "sla",       label: "SLA",         permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <HelpdeskSLAPage /> },
    { key: "tickets",   label: tx("Tickets"),     permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <HelpdeskTicketsPage /> },
    { key: "service",   label: tx("Service desk"), permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <ServiceDeskPage /> },
    { key: "pipelines", label: tx("Pipelines"),    permission: "crm.view|quality.view|consumer_complaints.view", content: <HelpdeskPipelinesPage /> },
    { key: "service-agent", label: tx("AI service agent"), permission: "crm.view|sales.view|quality.view|consumer_complaints.view", content: <ServiceAgentPage /> },
  ];
  return (
    <ModuleWorkspace
      title={tx("Helpdesk")}
      description={tx("Support tickets, escalations, SLA tracking")}
      permission="crm.view|sales.view|quality.view|consumer_complaints.view"
      tabs={tabs}
      defaultTab="all"
    />
  );
}
