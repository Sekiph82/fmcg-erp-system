"use client";
// M60 G7b: the reviewed stability studies FormuLab sent for a recipe (release) or a product.
import { useEffect, useState } from "react";
import { chainApi, Stability } from "@/lib/formulabChain";
import { tx } from "@/lib/i18n/core";

export function StabilityList({ recipeId, productId }: { recipeId?: string; productId?: string }) {
  const [rows, setRows] = useState<Stability[] | null>(null);
  useEffect(() => {
    const p = recipeId ? chainApi.stabilityOfRecipe(recipeId) : productId ? chainApi.stabilityOfProduct(productId) : null;
    if (!p) return;
    setRows(null);
    p.then(setRows).catch(() => setRows([]));
  }, [recipeId, productId]);
  if (rows === null) return <p className="text-sm text-gray-500">{tx("Loading…")}</p>;
  if (rows.length === 0) return <p className="text-sm text-gray-500">{tx("No reviewed stability study received from FormuLab yet.")}</p>;
  return (
    <ul className="space-y-2 text-sm" data-testid="stability-list">
      {rows.map((s) => (
        <li key={s.id} className="border rounded-lg p-3 space-y-1">
          <div className="flex flex-wrap items-center gap-2"><b>{s.study_id}</b>
            {s.formula_code && <span className="text-gray-600">{s.formula_code} {tx("Version")} {s.version_number}</span>}
            <span className={`px-2 rounded text-xs ${s.has_open_critical_failure ? "bg-red-100 text-red-800" : "bg-green-100 text-green-800"}`}>{s.has_open_critical_failure ? tx("Open critical failure") : s.status}</span>
            <span className="text-gray-500">{tx("Reviewed")} {new Date(s.reviewed_at).toLocaleDateString()}</span>
            {s.shelf_life_days ? <span>{tx("Shelf life {d} days", { d: String(s.shelf_life_days) })}</span> : null}
            {s.superseded ? <span className="px-2 rounded text-xs bg-gray-200 text-gray-800">{tx("Superseded by a corrected study")}</span> : null}
            {s.supersedes_study_id ? <span className="text-gray-600">{tx("Replaces study {id}", { id: s.supersedes_study_id })}</span> : null}</div>
          {s.failure_types.length > 0 && <p className="text-red-800">{tx("Failures")}: {s.failure_types.join(", ")}</p>}
          {s.conclusion && <p>{s.conclusion}</p>}
        </li>
      ))}
    </ul>
  );
}
