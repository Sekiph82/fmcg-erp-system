"use client";
// M57.S03.T005 review of FormuLab formula releases imported as DRAFT recipes: independent ERP production approval with a second factor.
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import { idpStepUp, stepUp, takeIdpStepUp } from "@/lib/twoFactor";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { ChainNav } from "@/components/formulab/ChainNav";
import { tx } from "@/lib/i18n/core";

type Rel = { id: string; release_id: string; recipe_id: string; recipe_code: string; recipe_status: string; product: { sku: string; name: string };
  formula_code: string; version_number: number; content_sha256: string; formulab_approver: string; approved_at: string; released_at: string;
  shelf_life_days: number | null; approved_claims: string[] | null; imported_at: string };
const err = (e: unknown) => {
  const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  if (typeof d === "string") return d;
  if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
  return tx("Something went wrong.");
};

function Review() {
  const [rows, setRows] = useState<Rel[] | null>(null);
  const [code, setCode] = useState<Record<string, string>>({});
  const [idpToken, setIdpToken] = useState<string | null>(null);   // from the POVU sign-in confirmation
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => { apiClient.get("/api/v1/recipes/formula-releases").then((r) => setRows(r.data)).catch((e) => setMsg(err(e))); }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const t = takeIdpStepUp("recipe.approve");
    if (t) { setIdpToken(t); setMsg(tx("Confirmed with your POVU sign-in for this action.")); }
  }, []);
  const approve = async (r: Rel) => {
    try {
      const token = idpToken ?? (await stepUp(code[r.id] ?? "", "recipe.approve")).stepup_token ?? "";
      await apiClient.post(`/api/v1/recipes/${r.recipe_id}/approve`, {}, { headers: { "X-Step-Up-Token": token } });
      setMsg(tx("Recipe {code} approved for production.", { code: r.recipe_code })); load();
    } catch (e) { setMsg(err(e)); }
  };
  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-4 text-sm">
      <ChainNav />
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("FormuLab formula releases")}</h1>
        <p className="text-gray-500 mt-1">{tx("Each approved FormuLab release arrives as a DRAFT recipe. Production use needs an ERP approval by someone other than the FormuLab approver, confirmed with a second factor. The composition is visible only with the recipe composition right.")}</p>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}
      {!rows && <p>{tx("Loading…")}</p>}
      {rows?.length === 0 && <p className="text-gray-500">{tx("No formula release imported yet.")}</p>}
      <div className="space-y-2" data-testid="formula-releases">
        {rows?.map((r) => (
          <div key={r.id} className="bg-white rounded-xl border p-3 space-y-1">
            <div className="flex flex-wrap gap-2 items-center"><b>{r.recipe_code}</b>
              <span className={`px-2 rounded text-xs ${r.recipe_status === "APPROVED" ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"}`}>{r.recipe_status}</span>
              <span>{r.product.sku} · {r.product.name}</span>
              <Link className="text-indigo-700 underline text-xs" href={`/dashboard/recipes/${r.recipe_id}`}>{tx("Open recipe")}</Link></div>
            <div className="text-xs text-gray-600">{tx("FormuLab {code} version {v}, approved by {who} on {date}", { code: r.formula_code, v: String(r.version_number), who: r.formulab_approver, date: new Date(r.approved_at).toLocaleDateString() })}</div>
            <div className="text-xs text-gray-500 break-all">{tx("Release digest")} {r.content_sha256}</div>
            {(r.shelf_life_days || r.approved_claims?.length) ? <div className="text-xs">{r.shelf_life_days ? tx("Shelf life {d} days", { d: String(r.shelf_life_days) }) : ""}{r.approved_claims?.length ? ` · ${tx("Claims")}: ${r.approved_claims.join(", ")}` : ""}</div> : null}
            {r.recipe_status === "DRAFT" && <PermissionGuard permission="recipe.approve">
              <div data-testid="m52-recipe-approve" className="flex gap-2 items-center pt-1"><input aria-label={tx("2FA code")} className="border rounded px-2 py-1 w-28" placeholder={tx("2FA code")} value={code[r.id] ?? ""} onChange={(e) => setCode({ ...code, [r.id]: e.target.value })} />
                <button className="bg-emerald-700 text-white rounded px-3 py-1 disabled:opacity-40" disabled={!idpToken && (code[r.id] ?? "").length < 6} onClick={() => approve(r)}>{tx("Approve for production")}</button>
                {!idpToken && <button className="border border-indigo-700 text-indigo-700 rounded px-3 py-1"
                  onClick={() => idpStepUp("recipe.approve", "/dashboard/recipes/formula-releases")}>{tx("Confirm with POVU sign-in")}</button>}</div>
            </PermissionGuard>}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function FormulaReleasesPage() {
  return <RequirePermission permission="recipe.view"><Review /></RequirePermission>;
}
