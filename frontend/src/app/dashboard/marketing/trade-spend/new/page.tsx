"use client";

import { RequirePermission } from "@/components/PermissionGuard";
import LegacyReadOnlyNotice from "@/components/LegacyReadOnlyNotice";
import { tx } from "@/lib/i18n/core";

// M57.S01.T021 (audit E8): legacy trade-spend entry is closed; trade promotions, budgets and claims live in TPM.
export default function NewTradeSpendPage() {
  return (
    <RequirePermission permission="trade_spend.view">
      <div className="min-h-screen bg-[#0b1120] p-6 text-white max-w-3xl mx-auto">
        <h1 className="text-2xl font-bold mb-4">{tx("Trade Spend")}</h1>
        <LegacyReadOnlyNotice href="/dashboard/tpm" label={tx("Trade promotions, budgets and claims: open Trade Promotion Management")} />
      </div>
    </RequirePermission>
  );
}
