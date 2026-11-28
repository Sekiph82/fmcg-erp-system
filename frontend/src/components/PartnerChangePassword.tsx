"use client";
import { useState } from "react";
import { partnerFetch } from "@/lib/portalSelf";
import { tx } from "@/lib/i18n/core";

/** Signed-in distributor / supplier user changes their own password (current password required; other sessions end). */
export default function PartnerChangePassword({ base, onClose }: { base: "portal-self" | "supplier-self"; onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (next !== again) { setError(tx("The two new passwords do not match.")); return; }
    setBusy(true);
    try {
      await partnerFetch(base, "/password", { method: "POST", body: JSON.stringify({ current_password: current, new_password: next }) });
      setDone(true);
      setCurrent(""); setNext(""); setAgain("");
    } catch (err) { setError((err as Error).message); }
    setBusy(false);
  }

  return (
    <form onSubmit={submit} className="bg-white border rounded-lg p-4 space-y-3 max-w-md" aria-label={tx("Change password")}>
      <h2 className="font-semibold text-gray-800">{tx("Change password")}</h2>
      {error && <p role="alert" className="rounded p-2 text-sm bg-red-50 border border-red-200 text-red-700">{error}</p>}
      {done && <p role="status" className="rounded p-2 text-sm bg-emerald-50 border border-emerald-200 text-emerald-800">{tx("Password changed. Your other sessions were signed out.")}</p>}
      <label className="block text-sm">{tx("Current password")}
        <input type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} className="mt-1 w-full border rounded px-3 py-2" />
      </label>
      <label className="block text-sm">{tx("New password")}
        <input type="password" autoComplete="new-password" required minLength={10} value={next} onChange={(e) => setNext(e.target.value)} className="mt-1 w-full border rounded px-3 py-2" />
      </label>
      <p className="text-xs text-gray-500">{tx("At least 10 characters with an uppercase letter, a lowercase letter and a digit.")}</p>
      <label className="block text-sm">{tx("Repeat new password")}
        <input type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} className="mt-1 w-full border rounded px-3 py-2" />
      </label>
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className="px-3 py-2 text-sm bg-gray-900 text-white rounded disabled:opacity-50">{busy ? tx("Saving…") : tx("Change password")}</button>
        <button type="button" onClick={onClose} className="px-3 py-2 text-sm border rounded">{tx("Close")}</button>
      </div>
    </form>
  );
}
