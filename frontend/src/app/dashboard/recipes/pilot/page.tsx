"use client";
// M60 G7b: pilot batches of FormuLab releases: create the PILOT order (size limit), enter measurements with limits, QA approves or fails the
// result (published to FormuLab), or QA waives the pilot for an unchanged formula. Starting / completing the order is done in Production.
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import { EntityPicker } from "@/components/EntityPicker";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { ChainNav } from "@/components/formulab/ChainNav";
import { useAuth } from "@/context/AuthContext";
import { chainApi, errText, Measurement, PilotGate, PilotLimits, PilotRecord, PilotResult } from "@/lib/formulabChain";
import { tx } from "@/lib/i18n/core";

type Rel = { recipe_id: string; recipe_code: string; recipe_status: string; product: { sku: string; name: string }; formula_code: string; version_number: number };
type Order = { id: string; order_no: string; order_type: string; status: string; planned_quantity: string; actual_quantity: string | null; uom: string; product_sku?: string };
const UOMS = ["KG", "G", "L", "ML", "PCS"];
const VERDICTS = ["passed", "passed_with_deviations", "failed"];
const blankRow = { attribute: "", value: "", unit: "", spec_min: "", spec_max: "", method: "" };
const verdictLabel = (v: string) => (v === "passed" ? tx("Passed") : v === "failed" ? tx("Failed") : tx("Passed with deviations"));

function Pilot() {
  const { hasExactPermission } = useAuth();   // the pilot API checks plain rights (require_permission): an _own_scope grant would get 403
  const seesReleases = hasExactPermission("recipe.view");   // GET /recipes/formula-releases needs recipe.view; production viewers without it see the orders only
  const seesPilot = hasExactPermission("production.view");   // GET /pilot/limits and /pilot/{id} need plain production.view: an own-scope viewer sees the order list only
  const [limits, setLimits] = useState<PilotLimits | null>(null);
  const [limForm, setLimForm] = useState({ max_mass_kg: "", max_count_pcs: "" });
  const [rels, setRels] = useState<Rel[]>([]);
  const [gates, setGates] = useState<Record<string, PilotGate>>({});
  const [orders, setOrders] = useState<Order[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [create, setCreate] = useState<Rel | null>(null);
  const [cf, setCf] = useState({ planned_quantity: "", uom: "KG", target_warehouse_id: "", source_warehouse_id: "" });
  const [waive, setWaive] = useState<Rel | null>(null);
  const [reason, setReason] = useState("");
  const [open, setOpen] = useState<Order | null>(null);
  const [rec, setRec] = useState<PilotRecord | null>(null);
  const [res, setRes] = useState<PilotResult | null>(null);
  const [rows, setRows] = useState<typeof blankRow[]>([blankRow]);
  const [scrap, setScrap] = useState({ qty: "", uom: "kg", reason: "", notes: "" });
  const [verdict, setVerdict] = useState("passed");
  const [vnotes, setVnotes] = useState("");
  const [loaded, setLoaded] = useState(false);   // the form shows once the order's saved record is in (typing before it arrived would be overwritten)
  const fail = (e: unknown) => { setMsg(null); setErr(errText(e)); };
  const ok = (m: string) => { setErr(null); setMsg(m); };

  const load = useCallback(() => {
    if (seesPilot) chainApi.limits().then((l) => { setLimits(l); setLimForm({ max_mass_kg: l.max_mass_kg, max_count_pcs: l.max_count_pcs }); }).catch(fail);
    if (seesReleases) apiClient.get("/api/v1/recipes/formula-releases").then(async (r) => {
      const list: Rel[] = r.data;
      setRels(list);
      const g: Record<string, PilotGate> = {};
      await Promise.all(list.filter((x) => x.recipe_status === "DRAFT").map(async (x) => { try { g[x.recipe_id] = await chainApi.gate(x.recipe_id); } catch { /* no gate */ } }));
      setGates(g);
    }).catch(fail);
    apiClient.get("/api/v1/production/orders/", { params: { limit: 200 } }).then((r) => setOrders((r.data as Order[]).filter((o) => o.order_type === "PILOT"))).catch(fail);
  }, [seesReleases, seesPilot]);
  useEffect(() => { load(); }, [load]);

  const createOrder = async () => {
    if (!create) return;
    try {
      const recipe = (await apiClient.get(`/api/v1/recipes/${create.recipe_id}`)).data;
      const now = new Date();
      const body: Record<string, unknown> = { order_no: `PIL-${create.formula_code}-${Date.now().toString(36).toUpperCase()}`.slice(0, 50), product_id: recipe.product_id,
        recipe_id: create.recipe_id, planned_quantity: cf.planned_quantity, uom: cf.uom, order_type: "PILOT", target_warehouse_id: cf.target_warehouse_id,
        scheduled_start: now.toISOString(), scheduled_end: new Date(now.getTime() + 4 * 3600_000).toISOString() };
      if (cf.source_warehouse_id) body.source_warehouse_id = cf.source_warehouse_id;
      await apiClient.post("/api/v1/production/orders/", body);
      setCreate(null); ok(tx("Pilot order created. Approve, release, start and complete it in Production, then enter the measurements here.")); load();
    } catch (e) { fail(e); }
  };
  const saveLimits = async () => {
    try { const l = await chainApi.saveLimits(limForm); setLimits(l); ok(tx("Pilot batch limits saved.")); } catch (e) { fail(e); }
  };
  const doWaive = async () => {
    if (!waive) return;
    try { await chainApi.waive(waive.recipe_id, reason); setWaive(null); setReason(""); ok(tx("Pilot waived. The waiver and its reason are recorded.")); load(); } catch (e) { fail(e); }
  };
  const openOrder = async (o: Order) => {
    setOpen(o); setErr(null); setLoaded(false); setRec(null); setRes(null);
    try {
      const p = await chainApi.pilot(o.id);
      setRec(p.record); setRes(p.result);
      setRows(p.record?.measurements.length ? p.record.measurements.map((m) => ({ ...blankRow, ...m, spec_min: m.spec_min ?? "", spec_max: m.spec_max ?? "", unit: m.unit ?? "", method: m.method ?? "" })) : [blankRow]);
      setScrap({ qty: p.record?.scrap?.value ?? "", uom: p.record?.scrap?.unit ?? "kg", reason: p.record?.scrap_reason ?? "", notes: p.record?.notes ?? "" });
      setLoaded(true);
    } catch (e) { fail(e); }
  };
  const saveMeasurements = async () => {
    if (!open) return;
    try {
      const measurements = rows.filter((r) => r.attribute && r.value).map((r) => Object.fromEntries(Object.entries(r).filter(([, v]) => v !== "")));
      const body: Record<string, unknown> = { measurements };
      if (scrap.qty) { body.scrap_qty = scrap.qty; body.scrap_uom = scrap.uom; }
      if (scrap.reason) body.scrap_reason = scrap.reason;
      if (scrap.notes) body.notes = scrap.notes;
      const r = await chainApi.saveMeasurements(open.id, body);
      setRec(r); setRows(r.measurements.map((m: Measurement) => ({ ...blankRow, ...m, spec_min: m.spec_min ?? "", spec_max: m.spec_max ?? "", unit: m.unit ?? "", method: m.method ?? "" })));
      ok(tx("Measurements saved."));
    } catch (e) { fail(e); }
  };
  const approve = async () => {
    if (!open) return;
    try { const r = await chainApi.approvePilot(open.id, verdict, vnotes); setRes(r); ok(tx("Pilot result recorded and published to FormuLab.")); load(); } catch (e) { fail(e); }
  };

  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-5 text-sm">
      <ChainNav />
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("Pilot batches")}</h1>
        <p className="text-gray-500 mt-1">{tx("A FormuLab release is made once as a small pilot batch. Its output is quarantined, never sold. QA approves the result, and only then can the recipe be approved for regular production (or QA waives the pilot for an unchanged formula).")}</p>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}
      {err && <p role="alert" className="text-red-700">{err}</p>}

      {limits && (
        <section className="bg-white rounded-xl border p-4 space-y-2" aria-labelledby="pl-lim" data-testid="pilot-limits">
          <h2 id="pl-lim" className="font-semibold text-gray-800">{tx("Largest pilot batch")}</h2>
          <p>{tx("Up to {kg} kg, or {pcs} pieces for count units.", { kg: limits.max_mass_kg, pcs: limits.max_count_pcs })} {limits.is_default && <span className="text-gray-500">{tx("(company default)")}</span>}</p>
          {hasExactPermission("quality.approve") && (
            <div className="flex flex-wrap items-end gap-2">
              <div><label htmlFor="lim-kg" className="text-xs font-medium text-gray-600">{tx("Maximum kg")}</label>
                <input id="lim-kg" inputMode="decimal" className="mt-1 block border rounded px-2 py-1 w-28" value={limForm.max_mass_kg} onChange={(e) => setLimForm({ ...limForm, max_mass_kg: e.target.value })} /></div>
              <div><label htmlFor="lim-pcs" className="text-xs font-medium text-gray-600">{tx("Maximum pieces")}</label>
                <input id="lim-pcs" inputMode="numeric" className="mt-1 block border rounded px-2 py-1 w-28" value={limForm.max_count_pcs} onChange={(e) => setLimForm({ ...limForm, max_count_pcs: e.target.value })} /></div>
              <button onClick={saveLimits} data-testid="m52-quality-approve" className="border border-indigo-700 text-indigo-700 rounded px-3 py-1.5">{tx("Save limits")}</button>
            </div>
          )}
        </section>
      )}

      {seesReleases && <section data-testid="m52-recipe-view" aria-labelledby="pl-rel" className="space-y-2">
        <h2 id="pl-rel" className="font-semibold text-gray-800">{tx("Imported releases")}</h2>
        {rels.length === 0 && <p className="text-gray-500">{tx("No formula release imported yet.")}</p>}
        {rels.map((r) => {
          const g = gates[r.recipe_id];
          return (
            <div key={r.recipe_id} className="bg-white rounded-xl border p-3 flex flex-wrap items-center gap-3" data-testid="pilot-release">
              <b>{r.recipe_code}</b><span>{r.product.sku} · {r.product.name}</span>
              <span className={`px-2 rounded text-xs ${r.recipe_status === "APPROVED" ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"}`}>{r.recipe_status}</span>
              {g && <span className={`px-2 rounded text-xs ${g.satisfied ? "bg-green-100 text-green-800" : "bg-red-100 text-red-800"}`}>
                {g.pilot_passed ? tx("Pilot passed") : g.waiver ? tx("Pilot waived") : tx("Pilot required")}</span>}
              {g?.waiver && <span className="text-xs text-gray-600">{g.waiver.name}: {g.waiver.reason}</span>}
              <PermissionGuard permission="production.create">
                {r.recipe_status !== "OBSOLETE" && <button onClick={() => { setErr(null); setCf({ planned_quantity: "", uom: "KG", target_warehouse_id: "", source_warehouse_id: "" }); setCreate(r); }} className="ml-auto bg-indigo-700 text-white rounded px-3 py-1.5">{tx("New pilot order")}</button>}
              </PermissionGuard>
              {g && !g.satisfied && hasExactPermission("quality.approve") && <button onClick={() => { setErr(null); setReason(""); setWaive(r); }} className="border border-gray-400 rounded px-3 py-1.5">{tx("Waive pilot")}</button>}
            </div>
          );
        })}
      </section>}

      <section aria-labelledby="pl-ord" className="space-y-2">
        <h2 id="pl-ord" className="font-semibold text-gray-800">{tx("Pilot orders")}</h2>
        <p className="text-gray-500">{tx("Approve, release, start and complete the order in")} <Link className="text-indigo-700 underline" href="/dashboard/production">{tx("Production")}</Link>.</p>
        <div className="bg-white rounded-xl border overflow-x-auto"><table className="w-full" data-testid="pilot-orders">
          <thead className="bg-gray-50 text-xs uppercase text-gray-500"><tr>{[tx("Order"), tx("Product"), tx("Planned"), tx("Actual"), tx("Status"), ""].map((h, i) => <th key={i} className="px-3 py-2 text-left font-medium">{h}</th>)}</tr></thead>
          <tbody className="divide-y">
            {orders.length === 0 && <tr><td colSpan={6} className="px-3 py-6 text-center text-gray-500">{tx("No pilot order yet.")}</td></tr>}
            {orders.map((o) => (
              <tr key={o.id}><td className="px-3 py-2 font-mono text-xs">{o.order_no}</td><td className="px-3 py-2">{o.product_sku}</td>
                <td className="px-3 py-2">{o.planned_quantity} {o.uom}</td><td className="px-3 py-2">{o.actual_quantity ?? "—"}</td><td className="px-3 py-2">{o.status}</td>
                <td className="px-3 py-2">{seesPilot && <button onClick={() => openOrder(o)} data-testid="m52-production-view" className="text-indigo-700 underline">{tx("Measurements and result")}</button>}</td></tr>
            ))}
          </tbody></table></div>
      </section>

      {open && (
        <section className="bg-white rounded-xl border p-4 space-y-3" aria-labelledby="pl-meas" data-testid="pilot-detail">
          <div className="flex justify-between"><h2 id="pl-meas" className="font-semibold text-gray-800">{tx("Pilot {no}", { no: open.order_no })}</h2>
            <button onClick={() => setOpen(null)} className="text-gray-600 underline">{tx("Close")}</button></div>
          {!loaded && <p className="text-gray-500">{tx("Loading…")}</p>}
          {loaded && res ? (
            <div className="space-y-1"><p><b>{verdictLabel(res.verdict)}</b> · {tx("yield {y}%", { y: res.yield_pct })} · {res.approver.name} ({res.approver.role}) · {new Date(res.approved_at).toLocaleString()}</p>
              {res.notes && <p>{res.notes}</p>}<p className="text-gray-500">{tx("The result is closed and cannot change.")}</p></div>
          ) : null}
          {loaded && <div className="space-y-2">
            {rows.map((r, i) => (
              <div key={i} className="grid grid-cols-2 sm:grid-cols-7 gap-2 items-center">
                {(["attribute", "value", "unit", "spec_min", "spec_max", "method"] as const).map((k) => {
                  const label = k === "attribute" ? tx("Attribute") : k === "value" ? tx("Value") : k === "unit" ? tx("Unit") : k === "spec_min" ? tx("Minimum") : k === "spec_max" ? tx("Maximum") : tx("Method");
                  return <input key={k} aria-label={`${label} ${i + 1}`} placeholder={label} disabled={!!res || rec?.status === "approved"} className="border rounded px-2 py-1.5 min-w-0"
                    value={r[k]} onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} />;
                })}
                {rec?.measurements[i]?.in_spec !== undefined && <span className={`px-2 rounded text-xs text-center ${rec.measurements[i].in_spec ? "bg-green-100 text-green-800" : "bg-red-100 text-red-800"}`}>{rec.measurements[i].in_spec ? tx("In specification") : tx("Out of specification")}</span>}
              </div>
            ))}
            {!res && <button onClick={() => setRows((rs) => [...rs, blankRow])} className="text-indigo-700 underline">{tx("+ Add measurement")}</button>}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              <input aria-label={tx("Scrap quantity")} placeholder={tx("Scrap quantity")} disabled={!!res} className="border rounded px-2 py-1.5" value={scrap.qty} onChange={(e) => setScrap({ ...scrap, qty: e.target.value })} />
              <input aria-label={tx("Scrap unit")} placeholder={tx("Scrap unit")} disabled={!!res} className="border rounded px-2 py-1.5" value={scrap.uom} onChange={(e) => setScrap({ ...scrap, uom: e.target.value })} />
              <input aria-label={tx("Scrap reason")} placeholder={tx("Scrap reason")} disabled={!!res} className="border rounded px-2 py-1.5" value={scrap.reason} onChange={(e) => setScrap({ ...scrap, reason: e.target.value })} />
              <input aria-label={tx("Notes")} placeholder={tx("Notes")} disabled={!!res} className="border rounded px-2 py-1.5" value={scrap.notes} onChange={(e) => setScrap({ ...scrap, notes: e.target.value })} />
            </div>
            {!res && hasExactPermission("production.edit") && <button onClick={saveMeasurements} className="bg-indigo-700 text-white rounded px-3 py-1.5">{tx("Save measurements")}</button>}
          </div>}
          {loaded && !res && hasExactPermission("quality.approve") && (
            <>
              <div className="border-t pt-3 flex flex-wrap items-end gap-2">
                <div><label htmlFor="pl-verdict" className="text-xs font-medium text-gray-600">{tx("QA verdict")}</label>
                  <select id="pl-verdict" className="mt-1 block border rounded px-2 py-1.5" value={verdict} onChange={(e) => setVerdict(e.target.value)}>
                    {VERDICTS.map((v) => <option key={v} value={v}>{verdictLabel(v)}</option>)}</select></div>
                <div className="grow"><label htmlFor="pl-vnotes" className="text-xs font-medium text-gray-600">{tx("Notes (needed for deviations)")}</label>
                  <input id="pl-vnotes" className="mt-1 block w-full border rounded px-2 py-1.5" value={vnotes} onChange={(e) => setVnotes(e.target.value)} /></div>
                <button onClick={approve} className="bg-emerald-700 text-white rounded px-3 py-1.5">{tx("Record QA verdict")}</button>
              </div>
            </>
          )}
        </section>
      )}

      {create && (
        <div role="dialog" aria-modal="true" aria-label={tx("New pilot order")} className="fixed inset-0 z-50 flex overflow-y-auto p-2 bg-black/40">
          <div className="bg-white rounded-xl shadow-xl w-full max-w-md p-6 space-y-3 m-auto">
            <h2 className="font-semibold text-gray-800">{tx("New pilot order")} · {create.recipe_code}</h2>
            <div className="grid grid-cols-2 gap-3">
              <div><label htmlFor="pc-qty" className="text-xs font-medium text-gray-600">{tx("Planned quantity")}</label>
                <input id="pc-qty" inputMode="decimal" className="mt-1 w-full border rounded px-2 py-1.5" value={cf.planned_quantity} onChange={(e) => setCf({ ...cf, planned_quantity: e.target.value })} /></div>
              <div><label htmlFor="pc-uom" className="text-xs font-medium text-gray-600">{tx("Unit")}</label>
                <select id="pc-uom" className="mt-1 w-full border rounded px-2 py-1.5" value={cf.uom} onChange={(e) => setCf({ ...cf, uom: e.target.value })}>{UOMS.map((u) => <option key={u}>{u}</option>)}</select></div>
            </div>
            <div><span className="text-xs font-medium text-gray-600">{tx("Finished goods warehouse")} *</span><EntityPicker kind="warehouse" label={tx("Finished goods warehouse")} value={cf.target_warehouse_id} onChange={(v) => setCf({ ...cf, target_warehouse_id: v })} /></div>
            <div><span className="text-xs font-medium text-gray-600">{tx("Raw material warehouse")} *</span><EntityPicker kind="warehouse" label={tx("Raw material warehouse")} value={cf.source_warehouse_id} onChange={(v) => setCf({ ...cf, source_warehouse_id: v })} /></div>
            {err && <p role="alert" className="text-red-700">{err}</p>}
            <div className="flex gap-2 justify-end"><button onClick={() => setCreate(null)} className="px-4 py-2 border rounded-lg">{tx("Cancel")}</button>
              <button onClick={createOrder} disabled={!cf.planned_quantity || !cf.target_warehouse_id || !cf.source_warehouse_id} className="px-4 py-2 bg-indigo-700 text-white rounded-lg disabled:opacity-50">{tx("Create pilot order")}</button></div>
          </div>
        </div>
      )}
      {waive && (
        <div role="dialog" aria-modal="true" aria-label={tx("Waive pilot")} className="fixed inset-0 z-50 flex overflow-y-auto p-2 bg-black/40">
          <div className="bg-white rounded-xl shadow-xl w-full max-w-md p-6 space-y-3 m-auto">
            <h2 className="font-semibold text-gray-800">{tx("Waive pilot")} · {waive.recipe_code}</h2>
            <p className="text-gray-600">{tx("Only possible when the formula content equals an approved recipe of this product (for example an equivalent supplier swap). A changed formula needs a pilot batch.")}</p>
            <div><label htmlFor="pw-reason" className="text-xs font-medium text-gray-600">{tx("Reason (at least 20 characters)")}</label>
              <textarea id="pw-reason" rows={3} className="mt-1 w-full border rounded px-2 py-1.5" value={reason} onChange={(e) => setReason(e.target.value)} /></div>
            {err && <p role="alert" className="text-red-700">{err}</p>}
            <div className="flex gap-2 justify-end"><button onClick={() => setWaive(null)} className="px-4 py-2 border rounded-lg">{tx("Cancel")}</button>
              <button onClick={doWaive} disabled={reason.trim().length < 20} className="px-4 py-2 bg-indigo-700 text-white rounded-lg disabled:opacity-50">{tx("Record waiver")}</button></div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function PilotPage() {
  return <RequirePermission permission="production.view"><Pilot /></RequirePermission>;
}
