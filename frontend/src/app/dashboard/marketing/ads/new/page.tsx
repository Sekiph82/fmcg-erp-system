"use client";

import { RequirePermission } from "@/components/PermissionGuard";
import LegacyReadOnlyNotice from "@/components/LegacyReadOnlyNotice";
import { tx } from "@/lib/i18n/core";

// M57.S01.T021 (audit E8): manual ad-performance logging is closed; platform data comes from the ads module.
export default function NewAdPage() {
  return (
    <RequirePermission permission="ad_performance.view">
      <div className="min-h-screen bg-[#0b1120] p-6 text-white max-w-3xl mx-auto">
        <h1 className="text-2xl font-bold mb-4">{tx("Ads Performance")}</h1>
        <LegacyReadOnlyNotice href="/dashboard/marketing/ads/campaigns" label={tx("Platform ad data: open the campaign builder")} />
      </div>
    </RequirePermission>
  );
}
