"use client";
// M60 G7b: the FormuLab chain screens in one strip (shown on each of them); a link appears only with the screen's right.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "@/context/AuthContext";
import { tx } from "@/lib/i18n/core";

export function ChainNav() {
  const { hasPermission } = useAuth();
  const path = usePathname();
  const items = [
    { href: "/dashboard/recipes/formula-releases", label: tx("Formula releases"), permission: "recipe.view" },
    { href: "/dashboard/recipes/pilot", label: tx("Pilot batches"), permission: "production.view" },
    { href: "/dashboard/recipes/claims", label: tx("Claims and stability"), permission: "recipe.view" },
    { href: "/dashboard/shelf-life/retest-queue", label: tx("Lot CoA and retest"), permission: "inventory.view" },
    { href: "/dashboard/quality/sds", label: tx("Safety data sheets"), permission: "quality.view" },
    { href: "/dashboard/recipes/reconciliation", label: tx("FormuLab reconciliation"), permission: "integrations.view" },
  ].filter((i) => hasPermission(i.permission));
  return (
    <nav aria-label={tx("FormuLab chain")} className="flex flex-wrap gap-2 text-sm" data-testid="chain-nav">
      {items.map((i) => (
        <Link key={i.href} href={i.href} aria-current={path === i.href ? "page" : undefined}
          className={`rounded-full border px-3 py-1 ${path === i.href ? "bg-indigo-700 border-indigo-700 text-white" : "border-gray-300 text-indigo-700 hover:bg-indigo-50"}`}>
          {i.label}
        </Link>
      ))}
    </nav>
  );
}
