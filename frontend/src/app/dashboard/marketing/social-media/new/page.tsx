"use client";

import { RequirePermission } from "@/components/PermissionGuard";
import LegacyReadOnlyNotice from "@/components/LegacyReadOnlyNotice";
import { tx } from "@/lib/i18n/core";

// M57.S01.T021 (audit E8): manual social-activity logging is closed; posts and metrics live in Social.
export default function NewSocialActivityPage() {
  return (
    <RequirePermission permission="social_media.view">
      <div className="min-h-screen bg-[#0b1120] p-6 text-white max-w-3xl mx-auto">
        <h1 className="text-2xl font-bold mb-4">{tx("Social Media Activity")}</h1>
        <LegacyReadOnlyNotice href="/dashboard/crm/social" label={tx("Social posts and metrics: open Social")} />
      </div>
    </RequirePermission>
  );
}
