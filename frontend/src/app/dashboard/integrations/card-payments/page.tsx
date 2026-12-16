"use client";
// M60 G5: card provider set-up (Pesapal, Flutterwave, Stripe) and the card routing rule (KES -> Pesapal, USD -> Stripe by default).
// Keys go to PUT /payment-links/card/stripe/config (encrypted at rest, never shown again); routing to PUT /payment-links/card/routing (audited).
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";

type Cfg = { provider: string; mode: string; environment: string | null; consumer_key_set: boolean; ipn_registered: boolean; live_active: boolean; disabled_reasons: string[] };
type Routing = { by_currency: Record<string, string>; default: string | null; by_link: Record<string, string> };
const PROVIDERS = ["PESAPAL", "FLUTTERWAVE", "STRIPE"];
const NAMES: Record<string, string> = { PESAPAL: "Pesapal", FLUTTERWAVE: "Flutterwave", STRIPE: "Stripe" };
const base = "/api/v1/payment-links/card";
const detail = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail; return typeof d === "string" ? d : null; };

export default function CardPaymentsPage() {
  const qc = useQueryClient();
  const cfgs = useQuery<Cfg[]>({
    queryKey: ["card-config"],
    queryFn: async () => Promise.all(PROVIDERS.map(async (p) => (await apiClient.get(`${base}/config`, { params: { provider: p } })).data as Cfg)),
  });
  const routing = useQuery<Routing>({ queryKey: ["card-routing"], queryFn: async () => (await apiClient.get(`${base}/routing`)).data });
  const [stripe, setStripe] = useState<{ environment: string; publishable_key: string; secret_key: string } | null>(null);
  const [draft, setDraft] = useState<{ KES: string; USD: string; default: string } | null>(null);

  const saveStripe = useMutation({
    mutationFn: async () => (await apiClient.put(`${base}/stripe/config`, stripe)).data,
    onSuccess: () => { setStripe(null); qc.invalidateQueries({ queryKey: ["card-config"] }); },
  });
  const saveRouting = useMutation({
    mutationFn: async () => {
      const r = routing.data!;
      const by_currency = { ...r.by_currency };
      for (const c of ["KES", "USD"] as const) { if (draft![c]) by_currency[c] = draft![c]; else delete by_currency[c]; }
      return (await apiClient.put(`${base}/routing`, { by_currency, default: draft!.default || null, by_link: r.by_link })).data;
    },
    onSuccess: () => { setDraft(null); qc.invalidateQueries({ queryKey: ["card-routing"] }); },
  });

  if (cfgs.isError) return <div className="p-6 text-sm text-red-600">{tx("You do not have access to card payment settings.")}</div>;
  const r = routing.data;
  const view = draft ?? { KES: r?.by_currency.KES ?? "", USD: r?.by_currency.USD ?? "", default: r?.default ?? "" };
  const providerOptions = (blank: string) => (
    <>
      <option value="">{blank}</option>
      {PROVIDERS.map((p) => <option key={p} value={p}>{NAMES[p]}</option>)}
    </>
  );

  return (
    <div className="p-4 md:p-6 space-y-6 max-w-4xl" data-testid="card-payments-page">
      <div>
        <h2 className="text-lg font-semibold">{tx("Card payments")}</h2>
        <p className="text-sm text-gray-600">{tx("Which card provider takes which payment. Keys are stored encrypted and are never shown again.")}</p>
      </div>

      <section aria-label={tx("Card providers")} className="grid md:grid-cols-3 gap-3">
        {(cfgs.data ?? []).map((c) => (
          <div key={c.provider} className="border rounded-lg p-4 bg-white space-y-2" data-testid={`card-provider-${c.provider}`}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-sm">{NAMES[c.provider]}</span>
              <span className={`text-xs px-2 py-0.5 rounded ${c.mode === "LIVE" || c.mode === "SIMULATED" ? "bg-green-100 text-green-800" : "bg-amber-100 text-amber-900"}`}>
                {c.mode.toLowerCase().replace(/_/g, " ")}
              </span>
            </div>
            <p className="text-xs text-gray-600">{c.consumer_key_set ? tx("Keys saved") : tx("No keys saved")}{c.environment ? ` · ${c.environment.toLowerCase()}` : ""}</p>
            {c.disabled_reasons.slice(0, 2).map((d) => <p key={d} className="text-xs text-gray-600">• {d}</p>)}
            {c.provider === "STRIPE" ? (
              <button type="button" className="px-3 py-1.5 text-sm border rounded-lg hover:bg-gray-50"
                onClick={() => setStripe({ environment: "SANDBOX", publishable_key: "", secret_key: "" })}>
                {c.consumer_key_set ? tx("Change Stripe keys") : tx("Enter Stripe keys")}
              </button>
            ) : <p className="text-xs text-gray-600">{tx("Set up from an invoice's payment links.")}</p>}
          </div>
        ))}
      </section>

      <section aria-label={tx("Card routing")} className="border rounded-lg p-4 bg-white space-y-3" data-testid="card-routing">
        <h3 className="font-semibold text-sm">{tx("Card routing rule")}</h3>
        <p className="text-xs text-gray-600">{tx("Kenyan shilling payments go to Pesapal and US dollar payments to Stripe. A currency with no rule and no default is refused.")}</p>
        <div className="grid sm:grid-cols-3 gap-3">
          <label className="block text-sm"><span className="text-gray-700">{tx("KES payments")}</span>
            <select className="mt-1 w-full border rounded-lg px-3 py-2" value={view.KES} onChange={(e) => setDraft({ ...view, KES: e.target.value })}>{providerOptions(tx("No rule (refused)"))}</select></label>
          <label className="block text-sm"><span className="text-gray-700">{tx("USD payments")}</span>
            <select className="mt-1 w-full border rounded-lg px-3 py-2" value={view.USD} onChange={(e) => setDraft({ ...view, USD: e.target.value })}>{providerOptions(tx("No rule (refused)"))}</select></label>
          <label className="block text-sm"><span className="text-gray-700">{tx("Default for other cases")}</span>
            <select className="mt-1 w-full border rounded-lg px-3 py-2" value={view.default} onChange={(e) => setDraft({ ...view, default: e.target.value })}>{providerOptions(tx("None"))}</select></label>
        </div>
        {Object.keys(r?.by_link ?? {}).length > 0 && <p className="text-xs text-gray-600">{tx("{count} payment link(s) have their own provider.", { count: String(Object.keys(r!.by_link).length) })}</p>}
        {saveRouting.isError && <p role="alert" className="text-sm text-red-600">{detail(saveRouting.error) ?? tx("Something went wrong.")}</p>}
        {saveRouting.isSuccess && !draft && <p role="status" className="text-sm text-green-700">{tx("Routing saved.")}</p>}
        <button type="button" disabled={!draft || saveRouting.isPending} onClick={() => saveRouting.mutate()}
          className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded-lg disabled:opacity-50">
          {saveRouting.isPending ? tx("Saving…") : tx("Save routing")}
        </button>
      </section>

      <p className="text-xs text-gray-600">{tx("The Stripe webhook signing secret is entered under Provider Keys.")}</p>

      {stripe && (
        <div role="dialog" aria-modal="true" aria-label={tx("Stripe keys")} className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <form className="bg-white rounded-xl p-5 w-full max-w-lg space-y-3" onSubmit={(e) => { e.preventDefault(); saveStripe.mutate(); }}>
            <h3 className="font-semibold">{tx("Stripe keys")}</h3>
            <label className="block text-sm"><span className="text-gray-700">{tx("Environment")}</span>
              <select className="mt-1 w-full border rounded-lg px-3 py-2" value={stripe.environment} onChange={(e) => setStripe({ ...stripe, environment: e.target.value })}>
                <option value="SANDBOX">{tx("Test (sk_test_)")}</option><option value="LIVE">{tx("Live (sk_live_)")}</option>
              </select></label>
            <label className="block text-sm"><span className="text-gray-700">{tx("Publishable key")}</span>
              <input autoComplete="off" required minLength={8} value={stripe.publishable_key} onChange={(e) => setStripe({ ...stripe, publishable_key: e.target.value })} className="mt-1 w-full border rounded-lg px-3 py-2" /></label>
            <label className="block text-sm"><span className="text-gray-700">{tx("Secret key")}</span>
              <input type="password" autoComplete="off" required minLength={8} value={stripe.secret_key} onChange={(e) => setStripe({ ...stripe, secret_key: e.target.value })} className="mt-1 w-full border rounded-lg px-3 py-2" /></label>
            {saveStripe.isError && <p role="alert" className="text-sm text-red-600">{detail(saveStripe.error) ?? tx("Something went wrong.")}</p>}
            <div className="flex gap-2 pt-1">
              <button type="button" onClick={() => setStripe(null)} className="flex-1 py-2 border rounded-lg text-sm">{tx("Cancel")}</button>
              <button type="submit" disabled={saveStripe.isPending} className="flex-1 py-2 bg-blue-600 text-white rounded-lg text-sm disabled:opacity-50">{saveStripe.isPending ? tx("Saving…") : tx("Save keys")}</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
