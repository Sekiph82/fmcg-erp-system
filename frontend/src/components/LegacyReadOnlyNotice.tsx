"use client";

import Link from "next/link";
import { tx } from "@/lib/i18n/core";

/** M57.S01.T021 (audit E8): a legacy marketing register is read-only history; new entries go to its successor module. */
export default function LegacyReadOnlyNotice({ href, label }: { href: string; label: string }) {
  return (
    <div className="mb-6 rounded-xl border border-amber-600/40 bg-amber-900/20 p-4 text-sm text-amber-200" role="note">
      <p className="font-semibold">{tx("Read-only history")}</p>
      <p className="mt-1 text-amber-100/80">
        {tx("This legacy register no longer takes new entries or changes; existing records stay visible here.")}{" "}
        <Link href={href} className="underline hover:text-white">{label}</Link>
      </p>
    </div>
  );
}
