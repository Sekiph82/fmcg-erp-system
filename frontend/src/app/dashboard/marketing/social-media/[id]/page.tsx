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

function fmt(n: number | null | undefined) {
  if (n == null) return "—";
  return n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1_000 ? `${(n / 1_000).toFixed(1)}K` : String(n);
}

export default function SocialActivityDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: activity, isLoading } = useQuery({
    queryKey: ["social-media", id],
    queryFn: () => marketingApi.social.get(id).then((r) => r.data),
    enabled: !!id,
  });

  if (isLoading) return <div className="p-8 text-slate-400">{tx("Loading...")}</div>;
  if (!activity) return <div className="p-8 text-red-400">{tx("Activity not found.")}</div>;

  const engagementRate =
    activity.reach && activity.engagements
      ? ((activity.engagements / activity.reach) * 100).toFixed(2)
      : null;

  return (
    <RequirePermission permission="social_media.view">
      <div className="min-h-screen bg-[#0b1120] p-6 text-white max-w-3xl mx-auto">
        <div className="mb-6">
          <button onClick={() => router.back()} className="text-slate-400 hover:text-white text-sm mb-2">
            {tx("← Social Media")}
          </button>
          <div className="flex items-start justify-between">
            <div>
              <h1 className="text-2xl font-bold">{activity.platform} · {activity.content_type ?? tx("Post")}</h1>
              <p className="text-slate-400 text-sm mt-1">{activity.published_date}</p>
            </div>
            {activity.post_url && (
              <a href={activity.post_url} target="_blank" rel="noopener noreferrer"
                className="px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 text-sm text-slate-300">
                {tx("View Post ↗")}
              </a>
            )}
          </div>
        </div>

        {/* KPI strip */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6">
          {[
            { label: tx("Impressions"), value: fmt(activity.impressions) },
            { label: tx("Reach"),       value: fmt(activity.reach) },
            { label: tx("Engagements"), value: fmt(activity.engagements) },
            { label: tx("Eng. Rate"),   value: engagementRate ? `${engagementRate}%` : "—" },
          ].map((k) => (
            <div key={k.label} className="rounded-xl bg-[#131c2e] border border-slate-700/50 p-3">
              <p className="text-xs text-slate-400 mb-0.5">{k.label}</p>
              <p className="text-lg font-bold">{k.value}</p>
            </div>
          ))}
        </div>

          <div className="bg-[#131c2e] border border-slate-700/50 rounded-xl p-6 mb-6">
            <div className="grid grid-cols-2 gap-x-8 gap-y-5 mb-6">
              <Field label={tx("Platform")} value={activity.platform} />
              <Field label={tx("Content Type")} value={activity.content_type} />
              <Field label={tx("Published")} value={activity.published_date} />
              <Field label={tx("Campaign ID")} value={activity.campaign_id} />
              <Field label={tx("Clicks")} value={activity.clicks?.toLocaleString()} />
              <Field label={tx("Shares")} value={activity.shares_count?.toLocaleString()} />
              <Field label={tx("Comments")} value={activity.comments_count?.toLocaleString()} />
              <Field label={tx("Saves")} value={activity.saves_count?.toLocaleString()} />
            </div>
            {activity.notes && (
              <div className="border-t border-slate-700/50 pt-4">
                <p className="text-xs text-slate-400 mb-1">{tx("Notes")}</p>
                <p className="text-sm text-slate-300">{activity.notes}</p>
              </div>
            )}
          </div>
        <LegacyReadOnlyNotice href="/dashboard/crm/social" label={tx("Social posts and metrics: open Social")} />
      </div>
    </RequirePermission>
  );
}
