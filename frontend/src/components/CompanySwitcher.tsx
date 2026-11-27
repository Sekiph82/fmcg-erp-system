"use client";

import { useEffect, useState } from "react";
import { companyApi, type MyCompany } from "@/lib/company";
import { getActiveCompanyId, setActiveCompanyId } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

/** M52.S01.T017: shows the active company and, when the user may work in several, switches it (every list reloads). */
export function CompanySwitcher({ className = "" }: { className?: string }) {
  const [companies, setCompanies] = useState<MyCompany[]>([]);
  const [active, setActive] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    companyApi.mine().then((rows) => {
      if (!alive) return;
      const stored = getActiveCompanyId();
      const chosen = rows.find((c) => c.id === stored) ?? rows.find((c) => c.is_default) ?? rows[0];
      if (stored && !rows.some((c) => c.id === stored)) setActiveCompanyId(null);   // access was withdrawn: back to the default
      setCompanies(rows);
      setActive(chosen?.id ?? null);
    }).catch(() => { /* no company access to list: the API default applies */ });
    return () => { alive = false; };
  }, []);

  if (companies.length === 0) return null;
  const current = companies.find((c) => c.id === active);
  if (companies.length === 1) {
    return <span className={`truncate text-[12px] text-slate-300 ${className}`} data-testid="company-name" title={tx("Company")}>{current?.name}</span>;
  }
  return (
    <select
      value={active ?? ""}
      onChange={(e) => { setActiveCompanyId(e.target.value); window.location.reload(); }}
      aria-label={tx("Switch company")}
      data-testid="company-switcher"
      className={`max-w-[11rem] rounded-md border border-cyan-500/20 bg-[#04152a] px-2 py-1 text-[12px] text-slate-200 ${className}`}
    >
      {companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
    </select>
  );
}
