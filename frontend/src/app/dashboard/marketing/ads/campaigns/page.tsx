"use client";
// M48.S01.T001–T004 ad campaign builder: provider campaign trees created paused, second-person approvals bound to the
// budget version, fail-closed LIVE/SIMULATED gate, mutation ledger and reconciliation.
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/context/AuthContext";
import {
  adCampaignsApi, AdAccountControls, AdAccountInfo, AdAssetKind, AdAssetResult, AdCampaignTree, AdMutationRow, AdProvider, AdProviderInfo, AdTreeAction,
} from "@/lib/marketingApi";
import { tx, lx } from "@/lib/i18n/core";

const LABEL: Record<AdProvider, string> = lx(() => ({ meta: tx("Meta"), google: tx("Google Ads"), linkedin: tx("LinkedIn"), tiktok: tx("TikTok") }));
type Field = { k: string; label: string; list?: boolean; lines?: boolean; def?: string; type?: string };
const LINES = { list: true, lines: true };
const COMMON: Record<AdProvider, Field[]> = lx(() => ({
  meta: [{ k: "page_id", label: tx("Facebook Page id") }, { k: "link", label: tx("Link (https)") }, { k: "message", label: tx("Ad text") },
    { k: "headline", label: tx("Headline") }, { k: "country", label: tx("Country (2 letters)"), def: "KE" }],
  google: [{ k: "final_url", label: tx("Final URL (https)") }],
  linkedin: [{ k: "geo_urn", label: tx("Location URN (urn:li:geo:…)") },
    { k: "unit_cost", label: tx("Bid (unit cost)"), type: "number" }],
  tiktok: [{ k: "location_ids", label: tx("Location ids (comma separated)"), list: true }, { k: "identity_id", label: tx("Identity id") },
    { k: "ad_text", label: tx("Ad text (≤100)") }, { k: "landing_page_url", label: tx("Landing page (https)") }],
}));
const FORMAT_FIELDS: Record<AdProvider, Record<string, Field[]>> = lx(() => ({
  meta: {
    link: [],
    carousel: [{ k: "card_links", label: tx("Card links (https, one per line, 2–10 cards)"), ...LINES },
      { k: "card_images", label: tx("Card pictures (https, one per line, same count)"), ...LINES },
      { k: "card_titles", label: tx("Card titles (one per line, same count)"), ...LINES }],
    video: [{ k: "video_id", label: tx("Uploaded video id (must be ready)") }, { k: "thumbnail_url", label: tx("Video thumbnail (https)") }],
    collection: [{ k: "canvas_id", label: tx("Instant Experience id (made in Meta Ads Manager)") }, { k: "product_set_id", label: tx("Product set id (catalog)") }],
  },
  google: {
    rsa: [{ k: "headlines", label: tx("Headlines (3–15, one per line, ≤30 chars)"), ...LINES },
      { k: "descriptions", label: tx("Descriptions (2–4, one per line, ≤90 chars)"), ...LINES }, { k: "cpc_bid", label: tx("Max CPC bid"), type: "number" }],
    rda: [{ k: "headlines", label: tx("Headlines (1–5, one per line, ≤30 chars)"), ...LINES }, { k: "long_headline", label: tx("Long headline (≤90 chars)") },
      { k: "descriptions", label: tx("Descriptions (1–5, one per line, ≤90 chars)"), ...LINES }, { k: "business_name", label: tx("Business name (≤25 chars)") },
      { k: "marketing_image_assets", label: tx("Landscape image assets (customers/…/assets/…, one per line)"), ...LINES },
      { k: "square_image_assets", label: tx("Square image assets (customers/…/assets/…, one per line)"), ...LINES },
      { k: "cpc_bid", label: tx("Max CPC bid"), type: "number" }],
    demand_gen_carousel: [{ k: "business_name", label: tx("Business name (≤25 chars)") }, { k: "logo_asset", label: tx("Logo image asset (customers/…/assets/…)") },
      { k: "headline", label: tx("Headline (≤40 chars)") }, { k: "description", label: tx("Description (≤90 chars)") }, { k: "cta_text", label: tx("Call-to-action text (≤30 chars)") },
      { k: "carousel_card_assets", label: tx("Carousel card assets (2–10, one per line)"), ...LINES }],
    pmax: [{ k: "business_name", label: tx("Business name (≤25 chars)") }, { k: "headlines", label: tx("Headlines (3–15, one per line, ≤30 chars)"), ...LINES },
      { k: "long_headlines", label: tx("Long headlines (1–5, one per line, ≤90 chars)"), ...LINES },
      { k: "descriptions", label: tx("Descriptions (2–5, one per line, ≤90 chars)"), ...LINES },
      { k: "marketing_image_assets", label: tx("Landscape image assets (customers/…/assets/…, one per line)"), ...LINES },
      { k: "square_image_assets", label: tx("Square image assets (customers/…/assets/…, one per line)"), ...LINES },
      { k: "logo_assets", label: tx("Logo image assets (customers/…/assets/…, one per line)"), ...LINES }],
    demand_gen_video: [{ k: "business_name", label: tx("Business name (≤25 chars)") }, { k: "headlines", label: tx("Headlines (1–5, one per line, ≤40 chars)"), ...LINES },
      { k: "long_headlines", label: tx("Long headlines (1–5, one per line, ≤90 chars)"), ...LINES },
      { k: "descriptions", label: tx("Descriptions (1–5, one per line, ≤90 chars)"), ...LINES },
      { k: "video_assets", label: tx("YouTube video assets (link them under Creative assets first, one per line)"), ...LINES },
      { k: "logo_assets", label: tx("Logo image assets (customers/…/assets/…, one per line)"), ...LINES }],
  },
  linkedin: (() => { const post = [{ k: "share_urn", label: tx("Post URN (urn:li:share:…)") }];
    return { existing_post: post, carousel: post, single_video: post,
      message_ad: [{ k: "conversation_urn", label: tx("Sponsored conversation URN (urn:li:sponsoredConversation:…)") }] }; })(),
  tiktok: {
    single_video: [{ k: "video_id", label: tx("Uploaded video_id") }],
    carousel_ads: [{ k: "image_ids", label: tx("Uploaded image ids (2–35, comma separated)"), list: true }, { k: "music_id", label: tx("Music id (required for carousels)") }],
    spark_ads: [{ k: "tiktok_item_id", label: tx("Authorized TikTok post id (apply the creator's code under Creative assets)") }],
  },
}));
const GOOGLE_OBJECTIVE: Record<string, string> = { rsa: "SEARCH", rda: "DISPLAY", demand_gen_carousel: "DEMAND_GEN", demand_gen_video: "DEMAND_GEN", pmax: "PERFORMANCE_MAX" };
const ACTION_LABEL: Partial<Record<AdTreeAction, string>> = lx(() => ({
  validate: tx("Validate"), request_submit: tx("Request approval"), submit: tx("Submit (paused)"), request_resume: tx("Request resume approval"),
  resume: tx("Resume"), pause: tx("Pause"), request_budget: tx("Request budget approval"), reconcile: tx("Reconcile"),
  review: tx("Check provider review"),
}));
type Resp = { response?: { status?: number; headers?: Record<string, string>; data?: { detail?: unknown } } };
const err = (e: unknown) => {
  const d = (e as Resp).response?.data?.detail;
  return typeof d === "string" ? d : d && typeof d === "object" && "detail" in d ? String((d as { detail: unknown }).detail) : tx("Request failed.");
};
// 429: the wait the provider asked for (body retry_after, else the Retry-After header), shown as seconds and as a clock time.
const retryWait = (e: unknown): { seconds: number | null; at: string | null } | null => {
  const r = (e as Resp).response;
  if (r?.status !== 429) return null;
  const d = r.data?.detail;
  const s = Number(d && typeof d === "object" && "retry_after" in d ? (d as { retry_after: unknown }).retry_after : r.headers?.["retry-after"]);
  return s > 0 ? { seconds: s, at: new Date(Date.now() + s * 1000).toLocaleTimeString() } : { seconds: null, at: null };
};
const newKey = () => (typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
const input = "border rounded px-2 py-1 text-xs bg-white text-gray-900";

function ModeBadge({ mode }: { mode: "LIVE" | "SIMULATED" }) {
  return <span className={`text-[10px] font-semibold px-2 py-0.5 rounded ${mode === "LIVE" ? "bg-red-600 text-white" : "bg-amber-100 text-amber-900"}`}>{mode}</span>;
}

export default function AdCampaignBuilder() {
  const { user } = useAuth();
  const isAdmin = Boolean((user as { is_superuser?: boolean } | null)?.is_superuser);
  const [providers, setProviders] = useState<AdProviderInfo[]>([]);
  const [accounts, setAccounts] = useState<AdAccountInfo[]>([]);
  const [aid, setAid] = useState("");
  const [ctrl, setCtrl] = useState<AdAccountControls | null>(null);
  const [trees, setTrees] = useState<AdCampaignTree[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [wait, setWait] = useState<{ seconds: number | null; at: string | null } | null>(null);
  const acct = accounts.find((a) => a.id === aid);
  const prov = providers.find((p) => p.provider === acct?.provider);

  const load = useCallback(async () => {
    try {
      const [p, a] = await Promise.all([adCampaignsApi.providers(), adCampaignsApi.accounts()]);
      setProviders(p.data); setAccounts(a.data);
      const cur = aid || a.data[0]?.id || "";
      if (!aid && cur) setAid(cur);
      if (cur) {
        const [c, t] = await Promise.all([adCampaignsApi.controls(cur), adCampaignsApi.list(cur)]);
        setCtrl(c.data); setTrees(t.data);
      }
    } catch (e) { setMsg(err(e)); }
  }, [aid]);
  useEffect(() => { load(); }, [load]);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true); setMsg(null); setWait(null);
    try { await fn(); setMsg(ok); } catch (e) { setMsg(err(e)); setWait(retryWait(e)); }
    setBusy(false); load();
  };

  return (
    <div className="p-4 space-y-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-semibold">{tx("Ad campaign builder")}</h2>
        <Link href="/dashboard/crm/ads" className="text-xs underline">{tx("Ads reporting")}</Link>
        <Link href="/dashboard/marketing/ads/lifecycle" className="text-xs underline">{tx("All accounts: lifecycle, edits and reporting")}</Link>
      </div>
      <p className="text-xs text-gray-500">{tx("Campaigns are created on the platform paused (Meta/Google PAUSED, LinkedIn DRAFT, TikTok DISABLE) after a second person approves the exact version. Going live needs a separate resume approval. Changes run in SIMULATED mode unless provider traffic is live, ADS_LIVE_MUTATIONS is on, an admin activated the account and credentials are set.")}</p>
      {msg && <p role="status" className="text-xs border rounded p-2 bg-gray-50 text-gray-900">{msg}</p>}
      {wait && <p role="alert" data-testid="ads-retry-after" className="text-xs border border-amber-400 rounded p-2 bg-amber-50 text-amber-900">
        {wait.seconds ? tx("The platform is rate limiting this account. Wait {seconds} s and try again after {time}.", { seconds: wait.seconds, time: wait.at })
          : tx("The platform is rate limiting this account and did not say how long to wait. Try again in a minute.")}</p>}

      <section className="border rounded p-3 bg-white text-gray-900 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs" htmlFor="acct">{tx("Ad account")}</label>
          <select id="acct" className={input} value={aid} onChange={(e) => setAid(e.target.value)}>
            {accounts.length === 0 && <option value="">{tx("No ad accounts — add one under Ads reporting")}</option>}
            {accounts.map((a) => <option key={a.id} value={a.id}>{LABEL[a.provider]} · {a.name} ({a.currency})</option>)}
          </select>
          {ctrl && <ModeBadge mode={ctrl.mode} />}
          {ctrl && <span className="text-xs text-gray-500">{ctrl.transport === "http" ? tx("Adapter calls the configured endpoint") : tx("Nothing is sent (offline simulation)")}</span>}
        </div>
        {ctrl && ctrl.live_blockers.length > 0 && <ul className="text-xs text-amber-800 list-disc ml-5">{ctrl.live_blockers.map((b) => <li key={b}>{b}</li>)}</ul>}
        {ctrl && <p className="text-xs">{tx("Caps:")} {ctrl.daily_cap ?? tx("not set")} {tx("/ day,")} {ctrl.monthly_cap ?? tx("not set")} {tx("/ month · Members:")} {ctrl.members.join(", ") || tx("none")} {tx("· Activation:")} {ctrl.activated ? tx("on (by {activated_by})", { activated_by: ctrl.activated_by }) : tx("off")}</p>}
        {ctrl && acct && <AdminControls ctrl={ctrl} isAdmin={isAdmin} busy={busy} run={run} aid={acct.id} />}
      </section>

      {acct && prov && <Wizard key={acct.id} acct={acct} prov={prov} busy={busy} run={run} />}

      <section className="space-y-3">
        <h3 className="font-semibold">{tx("Campaigns")}</h3>
        {trees.length === 0 && <p className="text-xs text-gray-500">{tx("No campaigns on this account yet.")}</p>}
        {trees.map((t) => <TreeCard key={t.id} t={t} busy={busy} run={run} />)}
      </section>
    </div>
  );
}

function AdminControls({ ctrl, isAdmin, busy, run, aid }: { ctrl: AdAccountControls; isAdmin: boolean; busy: boolean; aid: string;
  run: (fn: () => Promise<unknown>, ok: string) => void }) {
  const [daily, setDaily] = useState(String(ctrl.daily_cap ?? ""));
  const [monthly, setMonthly] = useState(String(ctrl.monthly_cap ?? ""));
  const [members, setMembers] = useState(ctrl.members.join(", "));
  const why = isAdmin ? null : tx("Admins only.");
  return (
    <form className="flex flex-wrap gap-2 items-end" onSubmit={(e) => { e.preventDefault();
      run(() => adCampaignsApi.setControls(aid, { daily_cap: daily, monthly_cap: monthly, members: members.split(",").map((m) => m.trim()).filter(Boolean) }), tx("Controls saved.")); }}>
      <label className="text-xs">{tx("Daily cap")}<input aria-label={tx("Daily cap")} type="number" min="0.01" step="0.01" className={`${input} w-24 block`} value={daily} onChange={(e) => setDaily(e.target.value)} disabled={!isAdmin} /></label>
      <label className="text-xs">{tx("Monthly cap")}<input aria-label={tx("Monthly cap")} type="number" min="0.01" step="0.01" className={`${input} w-28 block`} value={monthly} onChange={(e) => setMonthly(e.target.value)} disabled={!isAdmin} /></label>
      <label className="text-xs">{tx("Members (usernames)")}<input aria-label={tx("Members")} className={`${input} w-64 block`} value={members} onChange={(e) => setMembers(e.target.value)} disabled={!isAdmin} /></label>
      <button className="border rounded px-3 py-1 text-xs disabled:opacity-50" disabled={!isAdmin || busy} title={why ?? ""}>{tx("Save controls")}</button>
      <button type="button" className="border rounded px-3 py-1 text-xs disabled:opacity-50" disabled={!isAdmin || busy} title={why ?? ""}
        onClick={() => run(() => adCampaignsApi.activate(aid, !ctrl.activated), ctrl.activated ? tx("Account deactivated.") : tx("Account activated (live still needs the global switches)."))}>
        {ctrl.activated ? tx("Deactivate live changes") : tx("Activate live changes")}</button>
      {why && <span className="text-xs text-gray-500">{why}</span>}
    </form>
  );
}

const ASSET_LABEL: Record<AdAssetKind, string> = lx(() => ({
  meta_video: tx("Meta video upload"), tiktok_video: tx("TikTok video upload"), tiktok_image: tx("TikTok image upload"),
  linkedin_post: tx("LinkedIn sponsored carousel / video post"), google_youtube_video: tx("Google: link a YouTube video"),
  tiktok_spark_auth: tx("TikTok Spark: apply a creator's authorization code"),
}));

// Async creative assets: start (the provider answers with an id at once), then poll the status until READY or FAILED.
function AssetPanel({ acct, kinds, onUse }: { acct: AdAccountInfo; kinds: AdAssetKind[]; onUse: (res: AdAssetResult) => void }) {
  const [kind, setKind] = useState<AdAssetKind>(kinds[0]);
  const [f, setF] = useState<Record<string, string>>({});
  const [res, setRes] = useState<AdAssetResult | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [wait, setWait] = useState<string | null>(null);
  const set = (k: string, v: string) => setF((o) => ({ ...o, [k]: v }));
  const fail = (e: unknown) => { setNote(err(e)); const w = retryWait(e); setWait(w ? (w.seconds ? tx("Wait {seconds} s (until {time}).", { seconds: w.seconds, time: w.at }) : tx("Rate limited; no wait time given.")) : null); };
  useEffect(() => {
    if (!res || res.state !== "PROCESSING") return;
    const t = setTimeout(() => { adCampaignsApi.assetStatus(acct.id, res.kind, res.ref).then((r) => setRes({ ...res, ...r.data })).catch(fail); }, 4000);
    return () => clearTimeout(t);
  }, [res, acct.id]);
  const start = () => {
    setNote(null); setWait(null); setRes(null);
    const body: Record<string, unknown> = kind === "linkedin_post"
      ? { kind, type: f.type || "carousel", organization_urn: f.organization_urn, commentary: f.commentary, video_urn: f.video_urn,
          cards: (f.cards ?? "").split("\n").map((l) => l.split("|").map((x) => x.trim())).filter((c) => c[0])
            .map((c) => ({ image_urn: c[0], landing_page: c[1], title: c[2] ?? "" })) }
      : kind === "google_youtube_video" ? { kind, youtube_video_id: f.youtube_video_id, title: f.title }
      : kind === "tiktok_spark_auth" ? { kind, auth_code: f.auth_code } : { kind, url: f.url, title: f.title };
    adCampaignsApi.startAsset(acct.id, body as { kind: AdAssetKind }).then((r) => setRes(r.data)).catch(fail);
  };
  return (
    <div className="border rounded p-2 space-y-2 md:col-span-3" aria-label={tx("Creative assets")}>
      <b className="text-xs">{tx("Creative assets")}</b>
      <p className="text-xs text-gray-500">{tx("Upload the video, images or sponsored post first. The platform processes them in the background; use the id only when it shows READY.")}</p>
      <div className="flex flex-wrap gap-2 items-end">
        <label className="text-xs">{tx("Asset")}<select aria-label={tx("Asset")} className={`${input} block`} value={kind} onChange={(e) => { setKind(e.target.value as AdAssetKind); setRes(null); }}>
          {kinds.map((k) => <option key={k} value={k}>{ASSET_LABEL[k]}</option>)}</select></label>
        {kind === "google_youtube_video" ? <>
          <label className="text-xs">{tx("YouTube video id (11 characters)")}<input aria-label={tx("YouTube video id (11 characters)")} maxLength={11} className={`${input} w-40 block`} value={f.youtube_video_id ?? ""} onChange={(e) => set("youtube_video_id", e.target.value)} /></label>
          <label className="text-xs">{tx("Title")}<input aria-label={tx("Title")} maxLength={100} className={`${input} w-48 block`} value={f.title ?? ""} onChange={(e) => set("title", e.target.value)} /></label></>
          : kind === "tiktok_spark_auth" ? <>
          <label className="text-xs">{tx("Authorization code from the post's creator")}<input aria-label={tx("Authorization code from the post's creator")} autoComplete="off" maxLength={200} className={`${input} w-72 block`} value={f.auth_code ?? ""} onChange={(e) => set("auth_code", e.target.value)} /></label></>
          : kind !== "linkedin_post" ? <>
          <label className="text-xs">{tx("File URL (https)")}<input aria-label={tx("File URL (https)")} className={`${input} w-72 block`} value={f.url ?? ""} onChange={(e) => set("url", e.target.value)} /></label>
          <label className="text-xs">{tx("Title")}<input aria-label={tx("Title")} maxLength={100} className={`${input} w-48 block`} value={f.title ?? ""} onChange={(e) => set("title", e.target.value)} /></label></> : <>
          <label className="text-xs">{tx("Type")}<select aria-label={tx("Type")} className={`${input} block`} value={f.type ?? "carousel"} onChange={(e) => set("type", e.target.value)}>
            <option value="carousel">{tx("Carousel")}</option><option value="video">{tx("Single video")}</option></select></label>
          <label className="text-xs">{tx("Organization URN")}<input aria-label={tx("Organization URN")} className={`${input} w-56 block`} value={f.organization_urn ?? ""} onChange={(e) => set("organization_urn", e.target.value)} /></label>
          <label className="text-xs">{tx("Post text")}<input aria-label={tx("Post text")} maxLength={600} className={`${input} w-56 block`} value={f.commentary ?? ""} onChange={(e) => set("commentary", e.target.value)} /></label>
          {(f.type ?? "carousel") === "video"
            ? <label className="text-xs">{tx("Video URN (urn:li:video:…)")}<input aria-label={tx("Video URN (urn:li:video:…)")} className={`${input} w-56 block`} value={f.video_urn ?? ""} onChange={(e) => set("video_urn", e.target.value)} /></label>
            : <label className="text-xs">{tx("Cards: image URN | landing page | title (one per line, 2–10)")}<textarea aria-label={tx("Cards: image URN | landing page | title (one per line, 2–10)")} rows={3} className={`${input} w-96 block`} value={f.cards ?? ""} onChange={(e) => set("cards", e.target.value)} /></label>}</>}
        <button type="button" className="border rounded px-3 py-1 text-xs" onClick={start}>{tx("Start upload")}</button>
      </div>
      {note && <p className="text-xs text-red-700">{note}</p>}
      {wait && <p role="alert" data-testid="ads-retry-after" className="text-xs text-amber-900">{wait}</p>}
      {res && <p className="text-xs" data-testid="ads-asset-status">{tx("Asset")} <span className="font-mono">{res.ref}</span> · <b>{res.state}</b>{res.simulated ? tx(" (simulated, nothing was sent)") : ""}
        {res.state === "PROCESSING" && tx(" — the platform is still processing it; checking again shortly.")}
        {res.state === "FAILED" && tx(" — the platform could not process it: {detail}", { detail: res.detail ?? tx("no reason returned") })}
        {res.state === "READY" && <button type="button" className="underline ml-2" onClick={() => onUse(res)}>{tx("Use in this campaign")}</button>}</p>}
    </div>
  );
}

function Wizard({ acct, prov, busy, run }: { acct: AdAccountInfo; prov: AdProviderInfo; busy: boolean;
  run: (fn: () => Promise<unknown>, ok: string) => void }) {
  const formats = prov.formats ?? [];
  const [format, setFormat] = useState(formats.find((f) => f.default)?.key ?? formats[0]?.key ?? "");
  const fields = useMemo(() => [...COMMON[acct.provider], ...(FORMAT_FIELDS[acct.provider][format] ?? [])], [acct.provider, format]);
  const [name, setName] = useState("");
  const [objective, setObjective] = useState(prov.objectives[0]);
  const [budget, setBudget] = useState(String(Math.max(20, !prov.min_budget_currency || prov.min_budget_currency === acct.currency ? prov.min_daily_budget ?? 0 : 0)));
  const [start, setStart] = useState("");
  const [spec, setSpec] = useState<Record<string, string>>({});
  const [key, setKey] = useState(newKey());
  const minApplies = prov.min_daily_budget !== null && (!prov.min_budget_currency || prov.min_budget_currency === acct.currency);
  const obj = acct.provider === "google" ? (GOOGLE_OBJECTIVE[format] ?? objective) : objective;
  const val = (f: Field) => spec[f.k] ?? f.def ?? "";
  const toSpec = () => {
    const out: Record<string, unknown> = { format };
    for (const f of fields) {
      const v = val(f);
      out[f.k] = f.list ? v.split(f.lines ? "\n" : ",").map((x) => x.trim()).filter(Boolean) : v.trim();
    }
    if (start) out.start_date = start;
    return out;
  };
  const use = ({ kind, ref, identity_id }: AdAssetResult) => setSpec((o) => ({
    ...o, ...(kind === "tiktok_spark_auth" ? { tiktok_item_id: ref, identity_id: identity_id ?? o.identity_id ?? "" } : kind === "meta_video" || kind === "tiktok_video" ? { video_id: ref } : kind === "tiktok_image" ? { image_ids: [o.image_ids, ref].filter(Boolean).join(",") }
      : kind === "google_youtube_video" ? { video_assets: [o.video_assets, ref].filter(Boolean).join("\n") } : { share_urn: ref }) }));
  return (
    <section className="border rounded p-3 bg-white text-gray-900 space-y-2">
      <h3 className="font-semibold">{tx("New")} {LABEL[acct.provider]} {tx("campaign")}</h3>
      <p className="text-xs text-gray-500">{tx("Creates:")} {prov.levels.map((l) => l.label).join(" → ")}{tx(". Only objectives this builder can complete from documented fields are offered.")}
        {!prov.write_tier_ok && tx(" LinkedIn Development tier: provider writes are refused until Standard tier.")}</p>
      {minApplies && <p className="text-xs text-gray-700">{tx("Minimum daily budget:")} {prov.min_daily_budget} {acct.currency}
        {prov.min_budget_currency ? "" : tx(" ({LABEL} documents {min_daily_budget} USD; applied as {min_daily_budget} {currency} because the local-currency minimum is not verified)", { LABEL: LABEL[acct.provider], min_daily_budget: prov.min_daily_budget, currency: acct.currency })}{tx(". Global guardrail:")} {prov.guardrail} {acct.currency}/day.</p>}
      {minApplies && (prov.min_daily_budget ?? 0) > prov.guardrail && <p role="alert" className="text-xs text-red-700">{tx("The provider minimum is above the global guardrail ADS_MAX_DAILY_BUDGET (")}{prov.guardrail}{tx("): no")} {LABEL[acct.provider]} {tx("campaign can be valid until the owner raises the guardrail.")}</p>}
      <form className="grid grid-cols-1 md:grid-cols-3 gap-2" onSubmit={(e) => { e.preventDefault();
        run(() => adCampaignsApi.create({ account_id: acct.id, idempotency_key: key, name, objective: obj, daily_budget: budget, spec: toSpec() })
          .then(() => { setName(""); setSpec({}); setKey(newKey()); }), tx("Campaign draft created (paused, not sent)."));
      }}>
        <label className="text-xs">{tx("Campaign name")}<input required maxLength={150} className={`${input} w-full block`} value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="text-xs">{tx("Creative format")}<select aria-label={tx("Creative format")} className={`${input} w-full block`} value={format} onChange={(e) => setFormat(e.target.value)}>
          {formats.map((f) => <option key={f.key} value={f.key} disabled={!f.built} title={f.reason ?? ""}>{f.label}{f.built ? "" : tx(" — unavailable")}</option>)}</select></label>
        <label className="text-xs">{tx("Objective")}<select className={`${input} w-full block`} value={obj} disabled={acct.provider === "google"} onChange={(e) => setObjective(e.target.value)}>
          {prov.objectives.map((o) => <option key={o} value={o}>{o}</option>)}</select></label>
        <label className="text-xs">{tx("Daily budget (")}{acct.currency})<input required type="number" min="0.01" step="0.01" className={`${input} w-full block`} value={budget} onChange={(e) => setBudget(e.target.value)} /></label>
        <label className="text-xs">{tx("Start date")}<input type="date" className={`${input} w-full block`} value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <ul className="md:col-span-3 text-xs space-y-0.5" aria-label={tx("Formats that are not available")}>
          {formats.filter((f) => !f.built).map((f) => <li key={f.key} className="text-red-700">✗ {f.label}: {f.reason}</li>)}</ul>
        {fields.map((f) => (
          <label key={f.k} className="text-xs">{f.label}
            {f.lines ? <textarea rows={3} className={`${input} w-full block`} value={val(f)} onChange={(e) => setSpec({ ...spec, [f.k]: e.target.value })} />
              : <input type={f.type ?? "text"} step={f.type === "number" ? "0.01" : undefined} className={`${input} w-full block`} value={val(f)} onChange={(e) => setSpec({ ...spec, [f.k]: e.target.value })} />}
          </label>))}
        {(prov.asset_kinds ?? []).length > 0 && <AssetPanel key={acct.id} acct={acct} kinds={prov.asset_kinds} onUse={use} />}
        <div className="md:col-span-3"><button className="border rounded px-3 py-1 text-xs bg-indigo-600 text-white disabled:opacity-50" disabled={busy || !name}>{tx("Create paused draft")}</button></div>
      </form>
    </section>
  );
}

function TreeCard({ t, busy, run }: { t: AdCampaignTree; busy: boolean; run: (fn: () => Promise<unknown>, ok: string) => void }) {
  const [budget, setBudget] = useState(String(t.daily_budget));
  const [ledger, setLedger] = useState<AdMutationRow[] | null>(null);
  const btn = (act: AdTreeAction, fn: () => Promise<unknown>, ok: string) => {
    const why = t.actions[act];
    return (
      <span key={act} className="inline-flex flex-col">
        <button className="border rounded px-2 py-1 text-xs disabled:opacity-40" disabled={busy || why !== null} title={why ?? ""} onClick={() => run(fn, ok)}>{ACTION_LABEL[act]}</button>
        {why && <span className="text-[10px] text-gray-500 max-w-[11rem]">{why}</span>}
      </span>);
  };
  return (
    <article className="border rounded p-3 bg-white text-gray-900 space-y-2">
      <header className="flex flex-wrap items-center gap-2">
        <b>{t.name}</b><ModeBadge mode={t.mode} />
        <span className="text-xs border rounded px-1">{t.status}</span>
        <span className="text-xs text-gray-500">{LABEL[t.provider]} · {t.objective} · {t.daily_budget} {t.currency}{tx("/day · budget v")}{t.budget_version} {tx("(sent v")}{t.budget_pushed})</span>
      </header>
      {t.last_error && <p className="text-xs text-red-700">{t.last_error}</p>}
      {t.pending_unknown > 0 && <p className="text-xs text-red-700">{t.pending_unknown} {tx("provider call(s) with unknown outcome — reconcile before anything else.")}</p>}
      {t.validation && <p className={`text-xs ${t.validation.ok ? "text-emerald-700" : "text-red-700"}`}>
        {t.validation.ok ? (t.validation.provider_checked ? tx("Checked by the platform's validate-only call.") : tx("Passed local checks (no platform validate-only for this provider)."))
          : tx("Not valid: {problems}", { problems: t.validation.problems.join(" ") })}</p>}

      <ul className="text-xs space-y-1" aria-label={tx("Campaign tree")}>
        {t.nodes.map((n, i) => (
          <li key={n.id} style={{ paddingLeft: `${i * 16}px` }} className="flex flex-wrap gap-2">
            <span className="text-gray-400">{i === 0 ? "■" : "└"}</span><b>{n.label}</b><span>{n.provider_name}</span>
            <span className="text-gray-500">{n.provider_id ? tx("id {provider_id}", { provider_id: n.provider_id }) : tx("not created")}</span>
            {n.provider_status && <span className="border rounded px-1">{n.provider_status}</span>}
            {n.review && n.review.state !== "OK" && <span data-testid="ads-review" className={n.review.state === "REJECTED" ? "text-red-700 font-semibold" : n.review.state === "WARNING" ? "text-amber-800" : "text-gray-600"}>
              {n.review.state === "PENDING" ? tx("Provider review pending.") : n.review.state === "REJECTED" ? tx("Provider rejected this ad:") : tx("Provider review found issues:")} {n.review.reason}</span>}
            {n.last_error && !n.review && <span className="text-red-700">{n.last_error}</span>}
          </li>))}
      </ul>

      <div className="flex flex-wrap gap-2 items-start">
        {btn("validate", () => adCampaignsApi.run(t.id, "validate"), tx("Validated."))}
        {btn("request_submit", () => adCampaignsApi.requestApproval(t.id, "SUBMIT"), tx("Approval requested."))}
        {btn("submit", () => adCampaignsApi.run(t.id, "submit"), tx("Submitted."))}
        {btn("request_resume", () => adCampaignsApi.requestApproval(t.id, "RESUME"), tx("Resume approval requested."))}
        {btn("resume", () => adCampaignsApi.run(t.id, "resume"), tx("Resume sent."))}
        {btn("pause", () => adCampaignsApi.run(t.id, "pause"), tx("Paused."))}
        {btn("request_budget", () => adCampaignsApi.requestApproval(t.id, "BUDGET"), tx("Budget approval requested."))}
        {btn("reconcile", () => adCampaignsApi.run(t.id, "reconcile"), tx("Reconciled by read-back."))}
        {btn("review", () => adCampaignsApi.run(t.id, "review"), tx("Provider review read."))}
      </div>

      <form className="flex flex-wrap gap-2 items-center" onSubmit={(e) => { e.preventDefault();
        run(() => adCampaignsApi.budget(t.id, budget), tx("New budget version saved; it needs approval.")); }}>
        <label className="text-xs">{tx("Daily budget")}<input aria-label={tx("Daily budget for {name}", { name: t.name })} type="number" min="0.01" step="0.01" className={`${input} w-24 ml-1`} value={budget} onChange={(e) => setBudget(e.target.value)} /></label>
        <button className="border rounded px-2 py-1 text-xs disabled:opacity-40" disabled={busy || t.actions.edit_budget !== null} title={t.actions.edit_budget ?? ""}>{tx("Edit budget (new version)")}</button>
        {t.actions.edit_budget && <span className="text-[10px] text-gray-500">{t.actions.edit_budget}</span>}
      </form>

      {t.approvals.length > 0 && <table className="text-xs min-w-full"><thead><tr className="text-left text-gray-500"><th>{tx("Approval")}</th><th>{tx("Version")}</th><th>{tx("Budget")}</th><th>{tx("Hash")}</th><th>{tx("Status")}</th><th>{tx("By")}</th><th /></tr></thead>
        <tbody>{t.approvals.map((a) => (
          <tr key={a.id} className="border-t"><td>{a.action}</td><td>{tx("v")}{a.budget_version}</td><td>{a.daily_budget}</td><td className="font-mono">{a.hash}</td>
            <td>{a.status}</td><td>{a.requested_by}{a.decided_by ? ` → ${a.decided_by}` : ""}</td>
            <td className="text-right">{a.status === "PENDING" && <>
              <button className="underline mr-2 disabled:opacity-40" disabled={busy || t.actions.approve !== null} title={t.actions.approve ?? ""} onClick={() => run(() => adCampaignsApi.decide(a.id, true), tx("Approved."))}>{tx("Approve")}</button>
              <button className="underline disabled:opacity-40" disabled={busy || t.actions.approve !== null} title={t.actions.approve ?? ""} onClick={() => run(() => adCampaignsApi.decide(a.id, false), tx("Rejected."))}>{tx("Reject")}</button>
              {t.actions.approve && <div className="text-[10px] text-gray-500">{t.actions.approve}</div>}</>}</td></tr>))}</tbody></table>}

      <button className="text-xs underline" onClick={async () => setLedger(ledger ? null : (await adCampaignsApi.mutations(t.id)).data)}>{ledger ? tx("Hide") : tx("Show")} {tx("provider call ledger")}</button>
      {ledger && <table className="text-xs min-w-full"><thead><tr className="text-left text-gray-500"><th>{tx("Operation")}</th><th>{tx("Mode")}</th><th>{tx("State")}</th><th>{tx("Provider id")}</th><th>{tx("Attempts")}</th><th>{tx("Error")}</th></tr></thead>
        <tbody>{ledger.map((m) => <tr key={m.id} className="border-t"><td>{m.operation}</td><td>{m.mode}</td><td>{m.state}</td><td>{m.provider_id ?? "—"}</td><td>{m.attempts}</td><td className="text-red-700">{m.error ?? ""}</td></tr>)}</tbody></table>}
    </article>
  );
}
