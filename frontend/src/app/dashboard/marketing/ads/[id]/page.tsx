"use client";

import { useParams, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { marketingApi } from "@/lib/marketingApi";
import { RequirePermission } from "@/components/PermissionGuard";
import LegacyReadOnlyNotice from "@/components/LegacyReadOnlyNotice";
import { tx } from "@/lib/i18n/core";

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div>
      <p className="text-xs text-slate-400 mb-0.5">{label}</p>
      <p className="text-sm text-white">{value ?? <span className="text-slate-600">—</span>}</p>
    </div>
  );
}

export default function AdDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: ad, isLoading } = useQuery({
    queryKey: ["ad", id],
    queryFn: () => marketingApi.ads.get(id).then((r) => r.data),
    enabled: !!id,
  });

  if (isLoading) return <div className="p-8 text-slate-400">{tx("Loading...")}</div>;
  if (!ad) return <div className="p-8 text-red-400">{tx("Ad record not found.")}</div>;

  const roas = ad.spend && ad.revenue_generated && Number(ad.spend) > 0
    ? (Number(ad.revenue_generated) / Number(ad.spend)).toFixed(2)
    : null;

  return (
    <RequirePermission permission="ad_performance.view">
      <div className="min-h-screen bg-[#0b1120] p-6 text-white max-w-3xl mx-auto">
        <div className="mb-6">
          <button onClick={() => router.back()} className="text-slate-400 hover:text-white text-sm mb-2">
            {tx("← Ads Performance")}
          </button>
          <div className="flex items-start justify-between">
            <div>
              <h1 className="text-2xl font-bold">{ad.ad_name ?? ad.platform}</h1>
              <p className="text-slate-400 text-sm mt-1">{ad.platform} · {ad.ad_date}</p>
            </div>
            {roas && (
              <div className="text-right">
                <p className="text-xs text-slate-400">ROAS</p>
                <p className={`text-xl font-bold ${Number(roas) >= 3 ? "text-emerald-400" : Number(roas) >= 1 ? "text-yellow-400" : "text-red-400"}`}>
                  {roas}{tx("x")}
                </p>
              </div>
            )}
          </div>
        </div>

        {/* KPI strip */}
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-6">
          <div className="rounded-xl bg-[#131c2e] border border-slate-700/50 p-3">
            <p className="text-xs text-slate-400 mb-0.5">{tx("Spend")}</p>
            <p className="text-base font-bold text-red-400">{ad.spend ? `KES ${Number(ad.spend).toLocaleString()}` : "—"}</p>
          </div>
          <div className="rounded-xl bg-[#131c2e] border border-slate-700/50 p-3">
            <p className="text-xs text-slate-400 mb-0.5">{tx("Revenue")}</p>
            <p className="text-base font-bold text-emerald-400">{ad.revenue_generated ? `KES ${Number(ad.revenue_generated).toLocaleString()}` : "—"}</p>
          </div>
          <div className="rounded-xl bg-[#131c2e] border border-slate-700/50 p-3">
            <p className="text-xs text-slate-400 mb-0.5">{tx("Impressions")}</p>
            <p className="text-base font-bold">{ad.impressions?.toLocaleString() ?? "—"}</p>
          </div>
          <div className="rounded-xl bg-[#131c2e] border border-slate-700/50 p-3">
            <p className="text-xs text-slate-400 mb-0.5">{tx("Clicks")}</p>
            <p className="text-base font-bold">{ad.clicks?.toLocaleString() ?? "—"}</p>
          </div>
          <div className="rounded-xl bg-[#131c2e] border border-slate-700/50 p-3">
            <p className="text-xs text-slate-400 mb-0.5">{tx("Conversions")}</p>
            <p className="text-base font-bold">{ad.conversions?.toLocaleString() ?? "—"}</p>
          </div>
        </div>

        <div className="bg-[#131c2e] border border-slate-700/50 rounded-xl p-6 mb-6">
            <div className="grid grid-cols-2 gap-x-8 gap-y-5 mb-6">
              <Field label={tx("Platform")} value={ad.platform} />
              <Field label={tx("Ad Date")} value={ad.ad_date} />
              <Field label={tx("Ad Name")} value={ad.ad_name} />
              <Field label={tx("Campaign ID")} value={ad.campaign_id} />
              <Field label="CTR" value={ad.ctr ? `${Number(ad.ctr).toFixed(2)}%` : null} />
              <Field label={tx("CPC (KES)")} value={ad.cpc ? Number(ad.cpc).toLocaleString() : null} />
              <Field label={tx("Cost / Conversion")} value={ad.cost_per_conversion ? `KES ${Number(ad.cost_per_conversion).toLocaleString()}` : null} />
              <Field label={tx("Created")} value={ad.created_at ? new Date(ad.created_at).toLocaleDateString() : null} />
            </div>
            {ad.notes && (
              <div className="border-t border-slate-700/50 pt-4">
                <p className="text-xs text-slate-400 mb-1">{tx("Notes")}</p>
                <p className="text-sm text-slate-300">{ad.notes}</p>
              </div>
            )}
          </div>
        <LegacyReadOnlyNotice href="/dashboard/marketing/ads/campaigns" label={tx("Platform ad data: open the campaign builder")} />
      </div>
    </RequirePermission>
  );
}
