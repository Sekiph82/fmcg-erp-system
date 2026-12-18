"use client";
// M60 G7b: approved product claims (from the latest FormuLab release; same in every market), stability studies, and the claim-use flags
// the brand manager resolves (active use of a withdrawn claim, label text update).
import { useCallback, useEffect, useState } from "react";
import { EntityPicker } from "@/components/EntityPicker";
import { RequirePermission } from "@/components/PermissionGuard";
import { ChainNav } from "@/components/formulab/ChainNav";
import { useAuth } from "@/context/AuthContext";
import { StabilityList } from "@/components/formulab/StabilityList";
import { chainApi, errText, Claim, ClaimFlag } from "@/lib/formulabChain";
import { tx } from "@/lib/i18n/core";

const kindLabel = (k: string) => (k === "withdrawn_use" ? tx("Withdrawn claim still in use") : k === "label_text_update" ? tx("Label text update needed") : k);

function Claims() {
  const { hasExactPermission } = useAuth();
  const seesFlags = hasExactPermission("marketing.view");   // the flags list is the brand manager's (GET /claims/flags needs marketing.view)
  const [productId, setProductId] = useState("");
  const [withdrawn, setWithdrawn] = useState(false);
  const [claims, setClaims] = useState<Claim[] | null>(null);
  const [status, setStatus] = useState("open");
  const [flags, setFlags] = useState<ClaimFlag[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!productId) { setClaims(null); return; }
    chainApi.claims(productId, withdrawn).then(setClaims).catch((e) => setErr(errText(e)));
  }, [productId, withdrawn]);
  const loadFlags = useCallback(() => { if (seesFlags) chainApi.flags(status).then(setFlags).catch(() => setFlags(null)); }, [status, seesFlags]);
  useEffect(() => { loadFlags(); }, [loadFlags]);

  const resolve = async (f: ClaimFlag) => {
    try { await chainApi.resolveFlag(f.id); setErr(null); setMsg(tx("Flag resolved.")); loadFlags(); } catch (e) { setErr(errText(e)); }
  };

  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-5 text-sm">
      <ChainNav />
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("Claims and stability")}</h1>
        <p className="text-gray-500 mt-1">{tx("The claims a product may carry come from its latest FormuLab release and are the same in every market. Shop text, sales sheets and marketing copy use only these. A withdrawn claim flags every place it is still used.")}</p>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}
      {err && <p role="alert" className="text-red-700">{err}</p>}

      <section className="bg-white rounded-xl border p-4 space-y-3" aria-labelledby="cl-prod">
        <h2 id="cl-prod" className="font-semibold text-gray-800">{tx("Product claims")}</h2>
        <div className="grid gap-3 sm:grid-cols-[1fr_auto] items-end">
          <div><span className="text-xs font-medium text-gray-600">{tx("Product")}</span><EntityPicker kind="product" label={tx("Product")} value={productId} onChange={setProductId} /></div>
          <label className="flex items-center gap-2 pb-2"><input type="checkbox" checked={withdrawn} onChange={(e) => setWithdrawn(e.target.checked)} />{tx("Show withdrawn claims")}</label>
        </div>
        {claims && claims.length === 0 && <p className="text-gray-500">{tx("No claim recorded for this product.")}</p>}
        {claims && claims.length > 0 && (
          <div className="overflow-x-auto"><table className="w-full" data-testid="claims-table">
            <thead className="bg-gray-50 text-xs uppercase text-gray-500"><tr>{[tx("Claim"), tx("Status"), tx("Basis"), tx("Conditions"), tx("Version")].map((h) => <th key={h} className="px-3 py-2 text-left font-medium">{h}</th>)}</tr></thead>
            <tbody className="divide-y">{claims.map((c) => (
              <tr key={c.claim}><td className="px-3 py-2">{c.claim}</td>
                <td className="px-3 py-2"><span className={`px-2 rounded text-xs ${c.status === "approved" ? "bg-green-100 text-green-800" : "bg-red-100 text-red-800"}`}>{c.status === "approved" ? tx("Approved") : tx("Withdrawn")}</span></td>
                <td className="px-3 py-2">{c.detail === "supported_with_conditions" ? tx("Supported with conditions") : tx("Supported")}</td>
                <td className="px-3 py-2">{c.conditions.length ? c.conditions.join("; ") : "—"}</td><td className="px-3 py-2">{c.version}</td></tr>))}</tbody></table></div>
        )}
        {productId && <><h3 className="font-medium text-gray-800 pt-2">{tx("Stability studies")}</h3><StabilityList productId={productId} /></>}
      </section>

      {seesFlags && <section data-testid="m52-marketing-view" className="bg-white rounded-xl border p-4 space-y-3" aria-labelledby="cl-flags">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="cl-flags" className="font-semibold text-gray-800">{tx("Claim use flags")}</h2>
          <div><label htmlFor="cl-status" className="sr-only">{tx("Flag status")}</label>
            <select id="cl-status" className="border rounded px-2 py-1.5" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="open">{tx("Open")}</option><option value="resolved">{tx("Resolved")}</option></select></div>
        </div>
        {flags && flags.length === 0 && <p className="text-gray-500">{tx("No flags.")}</p>}
        {flags && flags.length > 0 && (
          <ul className="divide-y" data-testid="claim-flags">{flags.map((f) => (
            <li key={f.id} className="py-2 flex flex-wrap items-center gap-3">
              <span className="px-2 rounded text-xs bg-amber-100 text-amber-800">{kindLabel(f.kind)}</span>
              <span className="text-gray-600">{f.surface}</span><span className="grow min-w-[12rem]">{f.detail}</span>
              {f.status === "open" && hasExactPermission("marketing.approve") && <button onClick={() => resolve(f)} className="border border-indigo-700 text-indigo-700 rounded px-3 py-1">{tx("Resolve")}</button>}
            </li>))}</ul>
        )}
      </section>}
    </div>
  );
}

export default function ClaimsPage() {
  return <RequirePermission permission="recipe.view"><Claims /></RequirePermission>;
}
