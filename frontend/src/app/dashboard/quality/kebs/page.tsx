"use client";
// M60 INT-097: KEBS permit tracking. There is no KEBS API; this screen tracks the permits (SM / DM / ISM marks) the company holds for the
// products that need one, shows expiry and the 90/60/30 day alerts, and lets a compliance manager require a permit per product.
// A sales order with a gap warns on confirm; the override reason flow is on the order screen.
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import { tx, lx } from "@/lib/i18n/core";

type Req = { product_id: string; sku: string; name: string; note: string | null };
type Cert = { id: string; certificate_number: string | null; permit_type: string | null; entity_id: string | null; expiry_date: string | null; days_to_expiry: number | null; status: string; document_url: string | null; is_active: boolean };
type Prod = { id: string; sku: string; name: string };
const base = "/api/v1/regulatory-certs";
const MARKS: Record<string, string> = lx(() => ({ SM: tx("Standardization Mark (SM)"), DM: tx("Diamond Mark (DM)"), ISM: tx("Import Standardization Mark (ISM)") }));
const detail = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail; return typeof d === "string" ? d : null; };

function standing(certs: Cert[]): { key: "ok" | "soon" | "expired" | "missing"; cert: Cert | null } {
  const valid = certs.filter((c) => c.is_active && ["ACTIVE", "PENDING_RENEWAL"].includes(c.status) && (c.days_to_expiry === null || c.days_to_expiry >= 0));
  if (valid.length) {
    const best = valid.reduce((a, b) => ((b.days_to_expiry ?? 99999) > (a.days_to_expiry ?? 99999) ? b : a));
    return { key: best.days_to_expiry !== null && best.days_to_expiry <= 90 ? "soon" : "ok", cert: best };
  }
  return certs.length ? { key: "expired", cert: certs[0] } : { key: "missing", cert: null };
}

export default function KebsPermitsPage() {
  const qc = useQueryClient();
  const reqs = useQuery<Req[]>({ queryKey: ["kebs-reqs"], queryFn: async () => (await apiClient.get(`${base}/kebs/requirements`)).data });
  const certs = useQuery<Cert[]>({
    queryKey: ["kebs-certs"],
    queryFn: async () => (await apiClient.get(`${base}/`, { params: { authority: "KEBS", entity_type: "PRODUCT", active_only: false, limit: 500 } })).data,
  });
  const prods = useQuery<Prod[]>({ queryKey: ["kebs-products"], queryFn: async () => (await apiClient.get("/api/v1/products/", { params: { limit: 200 } })).data });
  const [req, setReq] = useState({ product_id: "", note: "" });
  const [permit, setPermit] = useState({ product_id: "", permit_type: "SM", certificate_number: "", issued_date: "", expiry_date: "", document_url: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const done = (m: string) => { setMsg(m); qc.invalidateQueries({ queryKey: ["kebs-reqs"] }); qc.invalidateQueries({ queryKey: ["kebs-certs"] }); };
  const fail = (e: unknown) => setMsg(detail(e) ?? tx("Something went wrong."));

  const setRequirement = useMutation({
    mutationFn: async (v: { product_id: string; required: boolean; note?: string }) => (await apiClient.put(`${base}/kebs/requirements/${v.product_id}`, { required: v.required, note: v.note || null })).data,
    onSuccess: (_d, v) => { if (v.required) setReq({ product_id: "", note: "" }); done(v.required ? tx("Permit required for this product.") : tx("Requirement removed.")); },
    onError: fail,
  });
  const addPermit = useMutation({
    mutationFn: async () => {
      const p = (prods.data ?? []).find((x) => x.id === permit.product_id);
      return (await apiClient.post(`${base}/`, {
        authority: "KEBS", entity_type: "PRODUCT", entity_id: permit.product_id, entity_name: p ? `${p.sku} ${p.name}` : permit.product_id,
        permit_type: permit.permit_type, certificate_number: permit.certificate_number || null, issued_date: permit.issued_date || null,
        expiry_date: permit.expiry_date || null, document_url: permit.document_url || null, status: "ACTIVE",
      })).data;
    },
    onSuccess: () => { setPermit({ ...permit, certificate_number: "", issued_date: "", expiry_date: "", document_url: "" }); done(tx("Permit saved.")); },
    onError: fail,
  });
  const runAlerts = useMutation({
    mutationFn: async () => (await apiClient.post(`${base}/kebs/run-alerts`)).data as { certificates_alerted?: number },
    onSuccess: (d) => done(tx("Alerts sent: {count}.", { count: String(d.certificates_alerted ?? 0) })),
    onError: fail,
  });

  if (reqs.isError) return <div className="p-6 text-sm text-red-600">{tx("You do not have access to KEBS permits.")}</div>;
  const rows = (reqs.data ?? []).map((r) => ({ r, s: standing((certs.data ?? []).filter((c) => c.entity_id === r.product_id)) }));
  const LABEL = { ok: tx("Valid"), soon: tx("Expiring soon"), expired: tx("Expired"), missing: tx("No permit") };
  const TONE = { ok: "bg-green-100 text-green-800", soon: "bg-amber-100 text-amber-900", expired: "bg-red-100 text-red-800", missing: "bg-red-100 text-red-800" };
  const gaps = rows.filter((x) => x.s.key === "expired" || x.s.key === "missing").length;
  const products = prods.data ?? [];

  return (
    <div className="p-4 md:p-6 space-y-6 max-w-5xl" data-testid="kebs-page">
      <div>
        <h2 className="text-lg font-semibold">{tx("KEBS permits")}</h2>
        <p className="text-sm text-gray-600">{tx("Products that need a KEBS mark must hold a valid permit. A sales order or label print with a gap warns, and only a compliance manager can continue, with a written reason that is audited.")}</p>
      </div>
      {msg && <p role="status" className="text-sm text-blue-700">{msg}</p>}

      <section aria-label={tx("Permit status")} className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold text-sm">{tx("Products that need a permit")} · {tx("{count} with a gap", { count: String(gaps) })}</h3>
          <button type="button" className="px-3 py-1.5 text-sm border rounded-lg hover:bg-gray-50 disabled:opacity-50" disabled={runAlerts.isPending} onClick={() => runAlerts.mutate()}>
            {tx("Send expiry alerts now")}
          </button>
        </div>
        <p className="text-xs text-gray-600">{tx("Alerts go to the compliance managers at 90, 60 and 30 days before expiry, and once when a permit has expired.")}</p>
        <div className="overflow-x-auto border rounded-lg bg-white">
          <table className="min-w-full text-sm">
            <thead><tr className="text-left text-gray-600 border-b">
              <th scope="col" className="px-3 py-2">{tx("Product")}</th><th scope="col" className="px-3 py-2">{tx("Status")}</th><th scope="col" className="px-3 py-2">{tx("Mark")}</th>
              <th scope="col" className="px-3 py-2">{tx("Permit number")}</th><th scope="col" className="px-3 py-2">{tx("Expires")}</th><th scope="col" className="px-3 py-2">{tx("Document")}</th><th scope="col" className="px-3 py-2"><span className="sr-only">{tx("Actions")}</span></th>
            </tr></thead>
            <tbody>
              {rows.length === 0 && <tr><td colSpan={7} className="px-3 py-4 text-gray-600">{tx("No product requires a KEBS permit yet.")}</td></tr>}
              {rows.map(({ r, s }) => (
                <tr key={r.product_id} className="border-b align-top" data-testid={`kebs-row-${r.sku}`}>
                  <td className="px-3 py-2"><span className="font-medium">{r.sku}</span> {r.name}{r.note && <div className="text-xs text-gray-600">{r.note}</div>}</td>
                  <td className="px-3 py-2"><span className={`text-xs px-2 py-0.5 rounded ${TONE[s.key]}`}>{LABEL[s.key]}</span></td>
                  <td className="px-3 py-2">{s.cert?.permit_type ?? "—"}</td>
                  <td className="px-3 py-2">{s.cert?.certificate_number ?? "—"}</td>
                  <td className="px-3 py-2">{s.cert?.expiry_date ? `${s.cert.expiry_date}${s.cert.days_to_expiry !== null ? ` (${s.cert.days_to_expiry} ${tx("days")})` : ""}` : "—"}</td>
                  <td className="px-3 py-2">{s.cert?.document_url ? <a className="underline" href={s.cert.document_url} target="_blank" rel="noopener noreferrer">{tx("Open")}</a> : tx("Not attached")}</td>
                  <td className="px-3 py-2"><button type="button" className="underline text-xs" onClick={() => setRequirement.mutate({ product_id: r.product_id, required: false })}>{tx("Remove requirement")}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid md:grid-cols-2 gap-4">
        <form className="border rounded-lg p-4 bg-white space-y-3" aria-label={tx("Require a permit")} onSubmit={(e) => { e.preventDefault(); setRequirement.mutate({ product_id: req.product_id, required: true, note: req.note }); }}>
          <h3 className="font-semibold text-sm">{tx("Require a permit for a product")}</h3>
          <label className="block text-sm"><span className="text-gray-700">{tx("Product")}</span>
            <select required className="mt-1 w-full border rounded-lg px-3 py-2" value={req.product_id} onChange={(e) => setReq({ ...req, product_id: e.target.value })}>
              <option value="">{tx("Choose a product")}</option>
              {products.map((p) => <option key={p.id} value={p.id}>{p.sku} {p.name}</option>)}
            </select></label>
          <label className="block text-sm"><span className="text-gray-700">{tx("Note")}</span>
            <input className="mt-1 w-full border rounded-lg px-3 py-2" maxLength={500} value={req.note} onChange={(e) => setReq({ ...req, note: e.target.value })} /></label>
          <button type="submit" disabled={setRequirement.isPending || !req.product_id} className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded-lg disabled:opacity-50">{tx("Require permit")}</button>
        </form>

        <form className="border rounded-lg p-4 bg-white space-y-3" aria-label={tx("Register a permit")} onSubmit={(e) => { e.preventDefault(); addPermit.mutate(); }}>
          <h3 className="font-semibold text-sm">{tx("Register a permit")}</h3>
          <label className="block text-sm"><span className="text-gray-700">{tx("Product")}</span>
            <select required className="mt-1 w-full border rounded-lg px-3 py-2" value={permit.product_id} onChange={(e) => setPermit({ ...permit, product_id: e.target.value })}>
              <option value="">{tx("Choose a product")}</option>
              {products.map((p) => <option key={p.id} value={p.id}>{p.sku} {p.name}</option>)}
            </select></label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block text-sm"><span className="text-gray-700">{tx("Mark")}</span>
              <select className="mt-1 w-full border rounded-lg px-3 py-2" value={permit.permit_type} onChange={(e) => setPermit({ ...permit, permit_type: e.target.value })}>
                {Object.entries(MARKS).map(([v, n]) => <option key={v} value={v}>{n}</option>)}
              </select></label>
            <label className="block text-sm"><span className="text-gray-700">{tx("Permit number")}</span>
              <input required className="mt-1 w-full border rounded-lg px-3 py-2" value={permit.certificate_number} onChange={(e) => setPermit({ ...permit, certificate_number: e.target.value })} /></label>
            <label className="block text-sm"><span className="text-gray-700">{tx("Issued")}</span>
              <input type="date" className="mt-1 w-full border rounded-lg px-3 py-2" value={permit.issued_date} onChange={(e) => setPermit({ ...permit, issued_date: e.target.value })} /></label>
            <label className="block text-sm"><span className="text-gray-700">{tx("Expires")}</span>
              <input required type="date" className="mt-1 w-full border rounded-lg px-3 py-2" value={permit.expiry_date} onChange={(e) => setPermit({ ...permit, expiry_date: e.target.value })} /></label>
          </div>
          <label className="block text-sm"><span className="text-gray-700">{tx("Permit document link")}</span>
            <input type="url" className="mt-1 w-full border rounded-lg px-3 py-2" value={permit.document_url} onChange={(e) => setPermit({ ...permit, document_url: e.target.value })} /></label>
          <button type="submit" disabled={addPermit.isPending || !permit.product_id} className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded-lg disabled:opacity-50">{tx("Save permit")}</button>
        </form>
      </div>
    </div>
  );
}
