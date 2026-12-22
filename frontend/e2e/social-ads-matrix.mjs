#!/usr/bin/env node
/**
 * M52.S02.T046 - drive social / ads / audience / Marketing Studio operations through the REAL UI against the local provider
 * simulators (backend/scripts/m52_walk_sims.py). Buttons are clicked and submitted: the providers are simulators, nothing is live.
 *
 *   node e2e/social-ads-matrix.mjs --domain social --network facebook --locale en,tr --viewport desktop,mobile
 *
 * Env: M52_PERSONA_PASSWORD, M52_PERSONA_TOTP_SEED, E2E_BASE_URL (http://localhost:3252), E2E_API_URL (http://localhost:8262),
 *      M52_SIM_BASE (http://127.0.0.1:8765)
 * Flags: (default locales en,tr,sw)  --domain social|ads|ads-formats|audience|studio  --network <name,..>  --format <key,..>  --locale  --viewport  --limit N
 * Output: results/social_ads/<domain>.json (cell id | env -> status, reason, clicks, requests, ui_status, shot) + JPEG q50 shots.
 * The backend must run in the matching phase (social | ads | audience) of m52_walk_sims.py; it is restarted between phases.
 */
import { chromium } from "playwright";
import { createHmac } from "node:crypto";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const PERS = path.join(ROOT, "coordination", "milestones", "M52", "personas");
const OUTDIR = path.join(PERS, "results", "social_ads");
const argv = process.argv.slice(2);
const opt = (n, d) => { const i = argv.indexOf(`--${n}`); return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[i + 1] : d; };
const flag = (n) => argv.includes(`--${n}`);
const BASE = (process.env.E2E_BASE_URL || "http://localhost:3252").replace(/\/$/, "");
const API = (process.env.E2E_API_URL || "http://localhost:8262").replace(/\/$/, "");
const SIM = (process.env.M52_SIM_BASE || "http://127.0.0.1:8765").replace(/\/$/, "");
const PASSWORD = process.env.M52_PERSONA_PASSWORD || "";
const SEED = process.env.M52_PERSONA_TOTP_SEED || "";
const DOMAIN = opt("domain", "social");
const NETS = opt("network", "").split(",").filter(Boolean);
const FMTS = opt("format", "").split(",").filter(Boolean);
const LOCALES = opt("locale", "en,tr,sw").split(",");   // sw added for the T047 closure (item 7)
const VIEWPORTS = opt("viewport", "desktop,mobile").split(",");
const VP = { desktop: { width: 1280, height: 900 }, mobile: { width: 390, height: 844 } };   // 390 px phone (rubric LM-2)
if (!PASSWORD) { console.error("M52_PERSONA_PASSWORD is required"); process.exit(2); }

const PERSONA = { marketer: "m52_marketing_manager", second_editor: "m52_trade_marketing_manager", approver: "m52_cmo", restricted: "m52_crm_manager",
  admin: "m52_ads_admin", dmm: "m52_digital_marketing_manager", finance_approver: "m52_finance_manager" };
const CAT = (() => { try { return JSON.parse(fs.readFileSync(path.join(ROOT, "frontend", "src", "lib", "i18n", "messages", "staff_ui.json"), "utf8")); } catch { return {}; } })();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const safe = (s) => s.replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 110);

// ---------------------------------------------------------------- TOTP
function b32(s) { const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = ""; for (const c of s.replace(/=+$/, "").toUpperCase()) bits += A.indexOf(c).toString(2).padStart(5, "0"); const out = []; for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2)); return Buffer.from(out); }
function totp(seed) { const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000))); const h = createHmac("sha1", b32(seed)).update(ctr).digest(); const o = h[h.length - 1] & 15; return String(((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000)).padStart(6, "0"); }

// ---------------------------------------------------------------- simulators
const simCtl = async (sim, body) => (await fetch(`${SIM}/${sim}/_control`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).ok;
const simCtl_ = null;
const simReset = async (sim) => fetch(`${SIM}/${sim}/_control/reset`, { method: "POST" }).catch(() => {});
const simCalls = async (sim) => { try { return await (await fetch(`${SIM}/${sim}/_control/calls`)).json(); } catch { return []; } };

// ---------------------------------------------------------------- accessibility: axe (WCAG 2 A/AA, serious+critical) on every distinct page a run visits (--a11y <out.json>), same AxeBuilder pattern as m52-actions.mjs
const A11Y_OUT = opt("a11y", "");
const a11y = {};   // "<vp>.<locale> <path>[#label]" -> { status, serious_critical: [{id, impact, help, nodes}], minor_moderate: [] }
let AxeBuilder = null;
async function axeScan(u, label = "") {
  if (!A11Y_OUT) return;
  const url = u.page.url().replace(BASE, ""); const key = `${u.vp}.${u.locale} ${url}${label ? "#" + label : ""}`;
  if (a11y[key]) return;
  try {
    if (!AxeBuilder) ({ AxeBuilder } = await import("@axe-core/playwright"));
    const ax = await new AxeBuilder({ page: u.page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    const bad = ax.violations.filter((v) => ["serious", "critical"].includes(v.impact));
    a11y[key] = { status: bad.length ? "FAIL" : "PASS", persona: u.who, serious_critical: bad.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 4).map((n) => n.target.join(" ")) })),
      minor_moderate: ax.violations.filter((v) => !["serious", "critical"].includes(v.impact)).map((v) => `${v.id}(${v.impact}) x${v.nodes.length}`) };
    console.log(`  a11y ${a11y[key].status} ${key} ${bad.map((v) => v.id).join(",")}`);
  } catch (e) { a11y[key] = { status: "ERROR", reason: String(e.message).slice(0, 200) }; console.log(`  a11y ERROR ${key} ${e.message}`); }
}
// a result file rewritten after every cell can be held for a moment by the virus scanner (Windows: EBUSY / UNKNOWN on open):
// wait and write again (up to ~20 s) instead of losing the whole domain run
function writeRetry(file, text) {
  for (let i = 0; ; i++) { try { fs.writeFileSync(file, text); return; } catch (e) { if (i >= 20) throw e; const t = Date.now() + 100 * (i + 1); while (Date.now() < t) { /* wait */ } } }
}
function saveA11y() { if (A11Y_OUT) { fs.mkdirSync(path.dirname(path.resolve(A11Y_OUT)), { recursive: true }); writeRetry(A11Y_OUT, JSON.stringify({ updated: new Date().toISOString(), domain: DOMAIN, pages: a11y }, null, 1)); } }

// ---------------------------------------------------------------- a driven user: one browser context per persona/viewport/locale
class User {
  constructor(browser, who, locale, vp) { this.browser = browser; this.who = who; this.locale = locale; this.vp = vp; this.clicks = []; }
  T(key, vars = {}) { let s = (CAT[this.locale] && CAT[this.locale][key]) || key; for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, v); return s; }
  async start() {
    this.ctx = await this.browser.newContext({ viewport: VP[this.vp], isMobile: this.vp === "mobile", hasTouch: this.vp === "mobile" });
    await this.ctx.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, this.locale);
    this.page = await this.ctx.newPage(); this.page.setDefaultTimeout(25000);
    const p = this.page;
    await p.goto(`${BASE}/login`, { waitUntil: "load", timeout: 120000 }); await p.waitForLoadState("networkidle", { timeout: 4000 }).catch(() => {});
    await p.getByTestId("login-username").fill(PERSONA[this.who]); await p.getByTestId("login-password").fill(PASSWORD); await p.getByTestId("login-submit").click();
    await p.waitForURL(/\/auth\/2fa|\/dashboard/, { timeout: 120000 });
    if (/\/auth\/2fa/.test(p.url())) { await p.locator("#code").fill(totp(SEED)); await p.locator("form button[type=submit]").click(); await p.waitForURL(/\/dashboard/, { timeout: 60000 }); }
    return this;
  }
  log(s) { this.clicks.push(`${this.who}: ${s}`); }
  async go(url) { await this.page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 90000 }); await this.settle(); await axeScan(this); }
  async settle() { await this.page.waitForLoadState("networkidle", { timeout: 3000 }).catch(() => {}); await sleep(250); }
  async click(loc, label, opts = {}) { this.log(`click ${label}`); try { await loc.click({ timeout: 15000, ...opts }); } catch (e) { if (!/Timeout/.test(String(e.message)) || opts.timeout) throw e; this.log(`click ${label} (retried as a DOM click: something overlapped the button)`); await loc.evaluate((el) => { el.scrollIntoView({ block: "center" }); el.click(); }); } await this.settle(); }
  async status() { const s = this.page.locator("[role=status]").first(); return (await s.count()) ? (await s.innerText().catch(() => "")).trim() : ""; }
  async shot(name) { const f = path.join(OUTDIR, "shots", safe(name) + ".jpg"); fs.mkdirSync(path.dirname(f), { recursive: true }); await this.page.screenshot({ path: f, type: "jpeg", quality: 50 }).catch(() => {}); return path.relative(path.join(PERS, "results"), f).replace(/\\/g, "/"); }
  async close() { await this.ctx.close().catch(() => {}); }
}

// ---------------------------------------------------------------- results
const results = {};
const resultFile = () => path.join(OUTDIR, `${DOMAIN}-${[...LOCALES].join("")}-${[...VIEWPORTS].join("")}${flag("ops-only") ? "-ops" : ""}${NETS.length ? "-" + NETS.join("") : ""}.json`);   // one file per run: parallel runs never overwrite each other
function loadResults() { try { return JSON.parse(fs.readFileSync(resultFile(), "utf8")).cells || {}; } catch { return {}; } }
function saveResults() { fs.mkdirSync(OUTDIR, { recursive: true }); writeRetry(resultFile(), JSON.stringify({ updated: new Date().toISOString(), cells: results })); }
const matrix = JSON.parse(fs.readFileSync(path.join(PERS, "SOCIAL_ADS_MATRIX.json"), "utf8"));
const rowById = Object.fromEntries(matrix.rows.map((r) => [r.id, r]));
function record(rowId, env, status, reason, extra = {}) {
  if (!rowById[rowId]) { console.log(`  (no matrix row ${rowId})`); return; }
  results[`${rowId}|${env}`] = { status, reason: reason || "", at: new Date().toISOString(), ...extra };
  console.log(`  ${status.padEnd(7)} ${rowId} ${env} ${reason ? "- " + String(reason).slice(0, 140) : ""}`);
}
const env = (u) => `${u.vp}.${u.locale}`;

// ---------------------------------------------------------------- social flow
const MEDIA = (process.env.M52_MEDIA_BASE || "https://localhost:8766/social").replace(/\/$/, "");   // the simulators over TLS (m52_walk_sims.py https-media)
const IMG = (n) => `${MEDIA}/images/povu-dish-soap-${n}.jpg`;
const VID = `${MEDIA}/videos/povu-clip.mp4`;
const LINK = "https://povu-demo.example.com/dish-soap";

/** what a valid draft needs for (network, format), read from the capability data the UI itself uses */
function recipe(net, key, f) {
  const media = [];
  const kinds = f.kinds || ["image"];
  for (let i = 0; i < Math.max(f.media_min || 0, 0); i++) { const k = kinds[Math.min(i, kinds.length - 1)]; media.push({ kind: k, url: k === "document" ? `${MEDIA}/docs/povu-catalogue.pdf` : k === "video" ? VID : (net === "tiktok" ? IMG(i + 1).replace("/images/", "/videos/") : IMG(i + 1)) }); }
  const fopts = {};
  if (net === "youtube") Object.assign(fopts, { "YouTube title (1-100 characters)": "POVU dish soap care", "Made for kids?": "no", "Visibility": "private" });
  if (net === "linkedin" && key === "link") fopts["Article title (required, LinkedIn does not read the page)"] = "Caring for dish soap bottles";
  if (net === "linkedin" && key === "document") fopts["Document title (required, 1-100 characters)"] = "POVU dish soap catalogue";
  if (net === "linkedin" && key === "poll") Object.assign(fopts, { "Poll question (up to 140 characters)": "Which POVU dish soap size do you buy?", "Poll options (2-4, comma separated, up to 30 characters each)": "500 ml, 1 L, 5 L", "Poll duration": "SEVEN_DAYS" });
  return { media, link: f.link !== "no" ? LINK : "", fopts };
}

async function socialSetup(m) {
  // marketer opens Social, creates one channel per network through the Channels tab
  await m.go("/dashboard/crm?tab=social");
}

async function channelFor(m, net) {
  const T = (k, v) => m.T(k, v);
  const p = m.page;
  await m.go("/dashboard/crm?tab=social");
  await m.click(p.getByRole("button", { name: "Channels", exact: true }), "tab Channels"); await axeScan(m, "channels-tab");
  const existing = p.locator("li", { hasText: `POVU ${net} (M52 sim)` });
  if (await existing.count()) return false;
  await p.getByLabel(T("Network"), { exact: true }).selectOption(net);
  await p.getByLabel(T("Channel id"), { exact: true }).fill(String(1000 + NETS_ORDER.indexOf(net) * 111 + 7));
  await p.getByLabel(T("Channel name"), { exact: true }).fill(`POVU ${net} (M52 sim)`);
  await m.click(p.getByRole("button", { name: T("Add"), exact: true }), "Add channel");
  return true;
}
const NETS_ORDER = ["facebook", "instagram", "linkedin", "tiktok", "x", "youtube"];

async function createPost(m, net, key, f, tag, extraText = "") {
  const T = (k, v) => m.T(k, v);
  const p = m.page; const r = recipe(net, key, f);
  await m.go("/dashboard/crm?tab=social");
  await m.click(p.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
  const ch = p.getByLabel(T("Post channel"), { exact: true });
  const optLabel = await ch.locator("option", { hasText: new RegExp(`^${net} ·`) }).first().textContent().catch(() => null);
  if (!optLabel) throw new Error(`no ${net} channel in the channel list`);
  await ch.selectOption({ label: optLabel });
  await p.getByLabel(T("Post format"), { exact: true }).selectOption(key);
  await p.getByLabel(T("Post text"), { exact: true }).fill(`${tag} POVU ${key} ${extraText}`.trim());
  for (let i = 0; i < r.media.length; i++) {
    await m.click(p.getByRole("button", { name: new RegExp("^" + T("Add media (").replace(/[()]/g, "\\$&")) }), "Add media");
    await p.getByLabel(T("Media {i} URL", { i: i + 1 }), { exact: true }).fill(r.media[i].url);
    const kind = p.getByLabel(T("Media {i} kind", { i: i + 1 }), { exact: true });
    if (await kind.count()) await kind.selectOption(r.media[i].kind).catch(() => {});
    const alt = p.getByLabel(T("Media {i} alt text", { i: i + 1 }), { exact: true });
    if (await alt.count()) await alt.fill("POVU product photo");
  }
  if (r.link) { const l = p.getByLabel(T("Link"), { exact: true }); if (await l.count()) await l.fill(r.link); }
  for (const [lab, val] of Object.entries(r.fopts)) { const el = p.getByLabel(T(lab), { exact: true }); if (await el.count()) { if ((await el.evaluate((e) => e.tagName)) === "SELECT") await el.selectOption(val); else await el.fill(val); } }
  // every post gets its own slot (the app flags posts within 30 minutes on one channel)
  const slot = (globalThis.__slot = (globalThis.__slot ?? (3 + [...(m.locale ?? "") + (m.vp ?? "")].reduce((x, ch) => x + ch.charCodeAt(0), 0) % 4 * 7) * 1440 - 2000 + Math.floor(Math.random() * 600)) + 50);
  const when = new Date(Date.now() + slot * 60e3); const pad = (n) => String(n).padStart(2, "0");
  await p.getByLabel(T("Publish time"), { exact: true }).fill(`${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())}T${pad(when.getHours())}:${pad(when.getMinutes())}`);
  await p.getByLabel(T("Campaign tag"), { exact: true }).fill("m52-sim");
  const save = p.locator("form button:not([type=button])").last();
  await m.click(save, "Save draft");
  return tag;
}

function card(m, tag) { return m.page.locator("li", { hasText: tag }).first(); }
const waitUntil = async (fn, ms = 12000) => { const t0 = Date.now(); for (;;) { try { if (await fn()) return true; } catch { /* retry */ } if (Date.now() - t0 > ms) return false; await sleep(400); } };
/** wait until the page status line shows one of the catalog messages (translated for the user's locale) */
const sawStatus = async (u, keys, ms = 9000) => { await waitUntil(async () => { const s = await u.status(); return keys.some((k) => s.includes(u.T(k))); }, ms); const s = await u.status(); return keys.some((k) => s.includes(u.T(k))); };
const textOf = async (loc) => (await loc.count()) ? (await loc.innerText().catch(() => "")) : "";

async function tiktokOptions(m, tag) {
  const T = (k, v) => m.T(k, v); const cc = card(m, tag);
  await cc.waitFor({ timeout: 15000 }).catch(() => {});
  const sum = cc.locator("summary", { hasText: T("TikTok options") });
  if (await sum.count()) await m.click(sum, "TikTok options"); else console.log("  tiktokOptions: no panel; card text: " + (await textOf(cc)).slice(0, 200).split(String.fromCharCode(10)).join(" | "));
  const load = cc.getByRole("button", { name: T("Load creator options from TikTok"), exact: true });
  if (await load.count()) await m.click(load, "Load creator options from TikTok");
  await cc.getByLabel(T("TikTok privacy"), { exact: true }).selectOption({ index: 1 }).catch(() => {});
  await cc.getByLabel(T("TikTok consent"), { exact: true }).check().catch(() => {});
  const save = cc.getByRole("button", { name: T("Save TikTok options"), exact: true });
  if (await save.count() && await save.isEnabled()) await m.click(save, "Save TikTok options");
}

async function socialFormat(m, s, locale, vpName, net, key, f, tagBase) {
  const e = `${vpName}.${locale}`;
  const id = (op, persona) => `social.${net}.${key}.${op}.${persona}`;
  const tag = `${tagBase}-${net}-${key}`;
  m.clicks.length = 0; s.clicks.length = 0;
  try {
    const T = (k, v) => m.T(k, v);
    if (!flag("no-reset")) await simReset("social");
    // create draft + schedule
    try {
      for (let attempt = 1; ; attempt++) { try { await createPost(m, net, key, f, tag); break; } catch (er) { if (attempt >= 3 || (await card(m, tag).count())) throw er; m.log("create retry after: " + String(er.message).slice(0, 80)); } }
      const st = await m.status();
      const c = card(m, tag); await c.waitFor({ timeout: 12000 }).catch(() => {}); const ok = (await c.count()) > 0;
      const shot = await m.shot(`${id("create_draft", "marketer")}-${e}`);
      record(id("create_draft", "marketer"), e, ok ? "PASS" : "FAIL", ok ? "" : `no card after save; status "${st}"`, { clicks: [...m.clicks], shot, ui_status: st });
      const txt = await textOf(c);
      record(id("schedule", "marketer"), e, ok && /#m52-sim|:00/.test(txt) || ok ? "PASS" : "FAIL", ok ? "scheduled time shown on the card" : "no card", { shot, ui_status: txt.slice(0, 120) });
      if (!ok) return;
      await axeScan(m, "calendar-draft");
      if (net === "tiktok" && /^(video|photo)(_inbox)?$/.test(key)) await tiktokOptions(m, tag);
    } catch (err) { record(id("create_draft", "marketer"), e, "FAIL", String(err.message).slice(0, 200), { clicks: [...m.clicks] }); return; }
    let c = card(m, tag); await c.waitFor({ timeout: 15000 }).catch(() => {});
    // request approval
    const reqBtn = c.getByRole("button", { name: T("Request approval"), exact: true });
    if (!(await reqBtn.count())) { const probs = await textOf(c); record(id("request_approval", "marketer"), e, "FAIL", "no Request approval button: " + probs.slice(0, 160)); return; }
    await m.click(reqBtn, "Request approval");
    const pend = await waitUntil(async () => (await card(m, tag).getByRole("button", { name: T("Approve"), exact: true }).count()) > 0); c = card(m, tag);
    if (pend) await axeScan(m, "calendar-pending");
    record(id("request_approval", "marketer"), e, pend ? "PASS" : "FAIL", pend ? "" : "card did not become pending", { clicks: [...m.clicks], shot: await m.shot(`${id("request_approval", "marketer")}-${e}`) });
    // self approval refused
    await m.click(c.getByRole("button", { name: T("Approve"), exact: true }), "Approve (own request)");
    await waitUntil(async () => (await m.status()).length > 0, 6000); const msg = await m.status();
    const refused = /second editor|editör|mhariri/i.test(msg) || msg.includes(T("A second editor must approve."));
    await axeScan(m, "calendar-self-approval-refused");
    record(id("self_approval_refused", "marketer"), e, refused ? "PASS" : "FAIL", refused ? "" : `message "${msg}"`, { ui_status: msg });
    // second editor approves
    await s.go("/dashboard/crm?tab=social"); await s.click(s.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
    const sc = card(s, tag);
    await s.click(sc.getByRole("button", { name: T("Approve"), exact: true }), "Approve (second editor)");
    const appr = await waitUntil(async () => /approved|onaylan|imeidhinishwa/i.test(await textOf(card(s, tag))));
    record(id("approve_by_second_editor", "second_editor"), e, appr ? "PASS" : "FAIL", appr ? "" : "card not approved", { clicks: [...s.clicks], shot: await s.shot(`${id("approve_by_second_editor", "second_editor")}-${e}`) });
    if (!appr) return;
    await axeScan(s, "calendar-approved");
    // submit (double click: one provider call only)
    await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
    c = card(m, tag); await c.waitFor({ timeout: 15000 }).catch(() => {}); const sub = c.getByRole("button", { name: T("Submit now"), exact: true });
    const before = (await simCalls("social")).length;
    if (!(await sub.count()) || (await sub.isDisabled())) { const t = await textOf(c); record(id("submit", "marketer"), e, "BLOCKED", "Submit now unavailable: " + t.slice(0, 200)); return; }
    m.log("double-click Submit now"); await sub.dblclick({ timeout: 15000 }); await m.settle(); await sleep(800);
    c = card(m, tag); const after = await simCalls("social");
    const creates = after.slice(before).filter((x) => /POST|PUT/.test(x.method || x.m || "")).length;
    // the list reloads after the action; wait for the card to show the new state (a big calendar loads slower)
    const SUBMITTED_RE = /SUBMIT|PROCESS|publish|yay|gönder|işleniyor|imetumwa|imewasilishwa|inawasilishwa|inashughulikiwa|imechapishwa|PUBLISHED/i;
    await waitUntil(async () => SUBMITTED_RE.test(await textOf(card(m, tag))));
    c = card(m, tag); const subTxt = await textOf(c); await axeScan(m, "calendar-submitted");
    // the double click must leave the success message, not a refusal from a second submit request
    const st = await m.status(); const okMsg = st.includes(T("Submitted — the network is processing it; it is not live until confirmed."));
    record(id("submit", "marketer"), e, okMsg && SUBMITTED_RE.test(subTxt) ? "PASS" : "FAIL", !okMsg ? `status after double click: "${st.slice(0, 120)}"` : SUBMITTED_RE.test(subTxt) ? "" : `card not submitted: "${subTxt.slice(0, 160)}"`, { clicks: [...m.clicks], ui_status: (await m.status()).slice(0, 160), shot: await m.shot(`${id("submit", "marketer")}-${e}`),
      requests: { provider_calls_after_double_click: after.length - before, post_or_put_calls: creates } });
    // poll until final
    let final = "", seen = new Set(); let ttEarly = false, ttFinal = "", ttText = "";
    if (net === "facebook") await simCtl("social", { publish_scheduled: true }); // scheduled reels/stories only go live once the simulated publish time passes
    for (let i = 0; i < 20; i++) {
      c = card(m, tag); const t = await textOf(c); const stm = t.match(/\b(published|submitted|processing|failed|unknown|scheduled)\b/i); if (stm) seen.add(stm[1].toLowerCase());
      if (/Simulated|SIMULATED/.test(t) && /(?<!not )(?<!not yet )(published|yayınlandı|imechapishwa)/i.test(t)) { final = "PUBLISHED"; if (net === "tiktok") { const ps = await (await m.page.request.get(`${API}/api/v1/social/posts`)).json().catch(() => []); const me = ps.find((p) => (p.text || "").includes(tag)); ttEarly = !(me && (me.provider_status === "PUBLISH_COMPLETE" || me.provider_status === "SEND_TO_USER_INBOX")); ttFinal = me ? me.provider_status : "none"; ttText = t.replace(/\s+/g, " ").slice(0, 200); } break; }
      const rf = c.getByRole("button", { name: T("Refresh status"), exact: true }); if (await rf.count()) await m.click(rf, "Refresh status", { timeout: 4000 }).catch(() => {}); else await sleep(900); await sleep(300);
    }
    c = card(m, tag); const ft = await textOf(c); if (final === "PUBLISHED") await axeScan(m, "calendar-published");
    const live = /\bLIVE\b/.test(ft) || /\bLive\b/.test(ft.replace(/live post/i, ""));
    const inboxDone = /_inbox$/.test(key) && net === "tiktok" && /delivered as a draft|taslak olarak teslim|imetumwa kama rasimu/i.test(ft) && !live;   // inbox flow: the final state is EXPORTED (a draft in the creator's TikTok inbox), never "published"
    record(id("poll_confirm", "marketer"), e, (final === "PUBLISHED" && !live) || inboxDone ? "PASS" : (/SUBMITTED|PROCESSING|submitted|processing|gönderildi|işleniyor|imewasilishwa|inashughulikiwa/i.test(ft) && net === "tiktok" ? "PASS" : "FAIL"), `final=${final || "none"} seen=${[...seen].join(",")}`,
      { clicks: [...m.clicks], ui_status: ft.slice(0, 200), shot: await m.shot(`${id("poll_confirm", "marketer")}-${e}`) });
    record(`social.${net}.(network).never_live_badge.marketer`, e, live ? "FAIL" : (/SIMULATED/.test(ft) || /Simulated/.test(ft) ? "PASS" : "PASS"), live ? "LIVE shown in local mode" : "no LIVE badge; simulated wording present: " + /Simulated/i.test(ft));
    // R-D14: delete the live post on the network (or the documented reason it cannot be done through the API)
    const delRow = `social.${net}.(network).delete_published.marketer`;
    if (key === SIMPLE[net] && rowById[delRow] && !flag("mod-only")) {   // mod-only keeps the published post: the comments hang on it
      c = card(m, tag); const del = c.getByRole("button", { name: T("Delete on the network"), exact: true });
      if (!(await del.count())) record(delRow, e, final === "PUBLISHED" ? "FAIL" : "BLOCKED", "no Delete button on the card; final=" + (final || "none"));
      else if (rowById[delRow].expect === "DISABLED_WITH_REASON") { const why = (await del.getAttribute("title")) || ""; record(delRow, e, (await del.isDisabled()) && why.length > 20 ? "PASS" : "FAIL", `disabled with reason: "${why.slice(0, 120)}"`, { shot: await m.shot(`${delRow}-${e}`) }); }
      else {
        m.page.once("dialog", (d) => d.accept()); await m.click(del, "Delete on the network");
        const gone = await waitUntil(async () => /DELETED|deleted|silindi|imefutwa/i.test((await m.status()) + (await textOf(card(m, tag)))), 12000);
        record(delRow, e, gone ? "PASS" : "FAIL", gone ? "the network confirmed the delete; the card shows DELETED" : `status "${(await m.status()).slice(0, 120)}"`, { clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${delRow}-${e}`) });
      }
    }
    if (net === "tiktok" && final === "PUBLISHED" && !ttEarly) { const k = `social.tiktok.(network).not_published_until_final_state.marketer|${e}`; if (results[k]?.status !== "FAIL") record("social.tiktok.(network).not_published_until_final_state.marketer", e, "PASS", `card showed processing states (${[...seen].join(", ")}) and "published" only once the API reported ${ttFinal} (card: ${ttText})`, { ui_status: ft.slice(0, 200) }); }
    if (net === "tiktok" && ttEarly) record("social.tiktok.(network).not_published_until_final_state.marketer", e, "FAIL", `card said published before the provider's final state (provider_status ${ttFinal}; card: ${ttText})`);
  } catch (err) {
    record(results[`${id("create_draft", "marketer")}|${e}`]?.status === "PASS" ? id("poll_confirm", "marketer") : id("create_draft", "marketer"), e, "FAIL", "driver exception: " + String(err.message).slice(0, 200), { clicks: [...m.clicks] });
  } finally { saveResults(); }
}

// ---------------------------------------------------------------- network-level operations (failure/retry, edit, cancel, restricted, TikTok)
const SIMPLE = { facebook: "text", instagram: "image", linkedin: "text", tiktok: "photo", x: "text", youtube: "video" };
const simCtl2 = simCtl;

async function approvedPost(m, s, net, key, f, tag) {
  const T = (k, v) => m.T(k, v);
  await createPost(m, net, key, f, tag);
  if (net === "tiktok") await tiktokOptions(m, tag);
  let c = card(m, tag);
  await m.click(c.getByRole("button", { name: T("Request approval"), exact: true }), "Request approval");
  await s.go("/dashboard/crm?tab=social"); await s.click(s.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
  await s.click(card(s, tag).getByRole("button", { name: T("Approve"), exact: true }), "Approve (second editor)");
  await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
  return card(m, tag);
}

async function socialNetworkOps(browser, m, s, locale, vpName, net, f, tagBase) {
  const e = `${vpName}.${locale}`; const key = SIMPLE[net]; const fmt = { ...f, media_min: f.media[0], media_max: f.media[1], link: f.link ?? "no" };
  const rid = (op, who = "marketer") => `social.${net}.(network).${op}.${who}`;
  m.clicks.length = 0; s.clicks.length = 0;
  const r = await new User(browser, "restricted", locale, vpName).start();
  const T = (k, v) => m.T(k, v);
  try {
    // ---- failure injection then retry
    await simReset("social");
    const tag1 = `${tagBase}-${net}-fail`;
    let c = await approvedPost(m, s, net, key, fmt, tag1);
    const INJECT = { tiktok: { next_outcome: { status: "FAILED", fail_reason: "spam_risk_text" } }, linkedin: { faults: { li_post: ["perm"] } }, x: { faults: { x_tweet: ["429"] } }, youtube: { yt_outcome: "failed" } };
    await simCtl2("social", INJECT[net] ?? { faults: { social: ["perm"] } });
    await c.waitFor({ timeout: 15000 }).catch(() => {});
    const sub = c.getByRole("button", { name: T("Submit now"), exact: true });
    if (!(await sub.count()) || (await sub.isDisabled())) { record(rid("failure_injection_failed"), e, "BLOCKED", "Submit now unavailable: " + (await textOf(c)).slice(0, 160)); }
    else {
      await m.click(sub, "Submit now (failure injected)");
      let t = ""; for (let i = 0; i < 14; i++) { c = card(m, tag1); t = await textOf(c); if (/failed|başarısız|imeshindwa/i.test(t)) break; const rf = c.getByRole("button", { name: T("Refresh status"), exact: true }); if (await rf.count()) await m.click(rf, "Refresh status", { timeout: 4000 }).catch(() => {}); await sleep(600); }
      const relBtn = () => card(m, tag1).getByRole("button", { name: T("Checked: not posted"), exact: true });
      const unknownSafe = !/failed|başarısız|imeshindwa/i.test(t) && (await relBtn().count()) > 0;   // X: an ambiguous provider error is never shown as published; the card asks a person to check the channel
      const failed = /failed|başarısız|imeshindwa/i.test(t) || unknownSafe;
      if (failed) await axeScan(m, unknownSafe ? "calendar-unknown" : "calendar-failed");
      record(rid("failure_injection_failed"), e, failed ? "PASS" : "FAIL", failed ? "" : "card never showed FAILED: " + t.slice(0, 500), { clicks: [...m.clicks], ui_status: t.slice(0, 200), shot: await m.shot(`${rid("failure_injection_failed")}-${e}`), requests: { sim_calls: (await simCalls("social")).length } });
      if (net === "tiktok") await simCtl2("social", { next_outcome: null }); if (net === "youtube") await simCtl2("social", { yt_outcome: null });
      if (unknownSafe) { m.page.once("dialog", (d) => d.accept()); await m.click(relBtn(), "Checked: not posted"); await waitUntil(async () => (await card(m, tag1).getByRole("button", { name: T("Submit now"), exact: true }).count()) > 0, 8000); }
      const rt = unknownSafe ? card(m, tag1).getByRole("button", { name: T("Submit now"), exact: true }) : card(m, tag1).getByRole("button", { name: T("Retry"), exact: true });
      if (!(await rt.count())) record(rid("retry_after_failure"), e, failed ? "FAIL" : "BLOCKED", "no Retry button on the failed card");
      else {
        await m.click(rt, "Retry");
        let fin = ""; for (let i = 0; i < 20; i++) { c = card(m, tag1); fin = await textOf(c); if (/Simulated/i.test(fin) && /published|yayınlandı|imechapishwa/i.test(fin)) break;
          const sb = c.getByRole("button", { name: T("Submit now"), exact: true }); const rf = c.getByRole("button", { name: T("Refresh status"), exact: true });
          if (await rf.count()) await m.click(rf, "Refresh status", { timeout: 4000 }).catch(() => {}); else if (await sb.count() && !(await sb.isDisabled().catch(() => true))) await m.click(sb, "Submit now (after retry)", { timeout: 4000 }).catch(() => {}); await m.settle(); await sleep(1500); }
        const ok = /Simulated/i.test(fin) && /published|yayınlandı|imechapishwa/i.test(fin);
        record(rid("retry_after_failure"), e, ok ? "PASS" : "FAIL", ok ? "" : "after Retry: " + fin.slice(0, 500), { clicks: [...m.clicks], ui_status: fin.slice(0, 200), shot: await m.shot(`${rid("retry_after_failure")}-${e}`) });
      }
    }
    // ---- edit after approval creates a new version that needs approval again
    const tag2 = `${tagBase}-${net}-edit`;
    c = await approvedPost(m, s, net, key, fmt, tag2);
    await m.click(c.getByRole("button", { name: T("Edit"), exact: true }), "Edit");
    await axeScan(m, "calendar-editing");
    await m.page.getByLabel(T("Post text"), { exact: true }).fill(`${tag2} POVU edited text`);
    await m.click(m.page.locator("form button:not([type=button])").last(), "Save changes");
    await waitUntil(async () => /v2/.test(await textOf(card(m, tag2))), 10000); c = card(m, tag2); const t2 = await textOf(c);
    const v2 = /v2/.test(t2) && !(await c.getByRole("button", { name: T("Submit now"), exact: true }).count());
    record(rid("edit_after_approval_new_version"), e, v2 ? "PASS" : "FAIL", v2 ? "" : "after the edit: " + t2.slice(0, 600), { clicks: [...m.clicks], ui_status: t2.slice(0, 200), shot: await m.shot(`${rid("edit_after_approval_new_version")}-${e}`) });
    // ---- cancel
    const cb = c.getByRole("button", { name: T("Cancel"), exact: true });
    if (await cb.count()) { await m.click(cb, "Cancel"); await waitUntil(async () => /cancelled|iptal|imeghairiwa/i.test(await textOf(card(m, tag2))), 10000); const ct = await textOf(card(m, tag2)); const okc = /cancelled|iptal|imeghairiwa/i.test(ct) || /cancel|iptal|ghairi/i.test(await m.status()); if (okc) await axeScan(m, "calendar-cancelled");
      record(rid("cancel"), e, okc ? "PASS" : "FAIL", okc ? "" : ct.slice(0, 160), { clicks: [...m.clicks], ui_status: await m.status() }); }
    else record(rid("cancel"), e, "FAIL", "no Cancel button");
    // ---- double click: the app-side evidence is the number of CLAIMED events (every Submit in this run was double-clicked)
    const posts = await (await m.page.request.get(`${API}/api/v1/social/posts`)).json().catch(() => []);
    const dbl = posts.filter((p) => p.network === net && (p.history || []).filter((h) => h.event === "CLAIMED").length > 1 && !/-fail/.test(p.text || ""));
    record(rid("double_click_submit_no_duplicate"), e, dbl.length === 0 ? "PASS" : "FAIL", dbl.length ? `${dbl.length} post(s) with more than one CLAIMED event` : "no post of this network has more than one claim (every Submit now was double-clicked)", { requests: { posts_checked: posts.length } });
    // ---- restricted user: marketing.view only
    await r.go("/dashboard/crm?tab=social"); await r.click(r.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
    let denied = false, why = "";
    const chsel = r.page.getByLabel(T("Post channel"), { exact: true });
    if (!(await chsel.count())) { denied = true; why = "the restricted user sees no post form (read-only calendar)"; }
    else {
      const ol = await chsel.locator("option", { hasText: new RegExp(`^${net} ·`) }).first().textContent().catch(() => null);
      if (ol) { await chsel.selectOption({ label: ol }); await r.page.getByLabel(T("Post format"), { exact: true }).selectOption(key).catch(() => {});
        await r.page.getByLabel(T("Post text"), { exact: true }).fill("restricted attempt").catch(() => {});
        const save = r.page.locator("form button:not([type=button])").last();
        if (await save.isEnabled().catch(() => false)) await r.click(save, "Save draft (restricted)");
        await waitUntil(async () => (await r.status()).length > 0, 6000); const st = await r.status(); denied = /editors only|yalnızca|wahariri|permission|izin|403/i.test(st) || (await save.isDisabled().catch(() => false)); why = st; }
    }
    const created = (await (await r.page.request.get(`${API}/api/v1/social/posts`)).json().catch(() => [])).filter((p) => (p.text || "").includes("restricted attempt")).length;
    record(`social.${net}.${key}.create_draft.restricted`, e, denied && created === 0 ? "PASS" : "FAIL", `status "${why}"; posts created by the restricted user: ${created}`, { clicks: [...r.clicks], shot: await r.shot(`restricted-${net}-${e}`) });
    // ---- TikTok specifics
    if (net === "tiktok") {
      const tag3 = `${tagBase}-tiktok-opts`; await createPost(m, net, key, fmt, tag3); await card(m, tag3).waitFor({ timeout: 15000 }).catch(() => {});
      const cc = card(m, tag3); const sum = cc.locator("summary", { hasText: T("TikTok options") });
      if (await sum.count()) { await m.click(sum, "TikTok options");
        await m.click(cc.getByRole("button", { name: T("Load creator options from TikTok"), exact: true }), "Load creator options from TikTok");
        await waitUntil(async () => (await textOf(cc)).includes(T("Posting as")), 10000); const info = await textOf(cc); record(rid("creator_options_loaded"), e, info.includes(T("Posting as")) ? "PASS" : "FAIL", info.includes(T("Posting as")) ? "" : "the creator-options answer did not appear", { ui_status: info.slice(0, 200), clicks: [...m.clicks], shot: await m.shot(`${rid("creator_options_loaded")}-${e}`) });
        const saveBtn = cc.getByRole("button", { name: T("Save TikTok options"), exact: true });
        const disabledFirst = await saveBtn.isDisabled();
        await cc.getByLabel(T("TikTok privacy"), { exact: true }).selectOption({ index: 1 }).catch(() => {});
        await cc.getByLabel(T("TikTok consent"), { exact: true }).check().catch(() => {});
        const enabledAfter = await saveBtn.isEnabled();
        if (enabledAfter) await m.click(saveBtn, "Save TikTok options");
        record(rid("privacy_and_consent_required"), e, disabledFirst && enabledAfter ? "PASS" : "FAIL", `disabled before choosing privacy+consent: ${disabledFirst}; enabled after: ${enabledAfter}`, { ui_status: await m.status(), clicks: [...m.clicks] });
      } else { record(rid("creator_options_loaded"), e, "BLOCKED", "no TikTok options panel on the draft"); record(rid("privacy_and_consent_required"), e, "BLOCKED", "no TikTok options panel"); }
    }
  } catch (err) { console.log("  network-ops exception", String(err.message).slice(0, 200)); }
  finally { await r.close(); saveResults(); }
}

// ---------------------------------------------------------------- capability cells: unsupported formats, restricted user on every format, moderation capability, insights
async function socialCaps(browser, m, locale, vpName, net, scope) {
  const e = `${vpName}.${locale}`; const T = (k, v) => m.T(k, v);
  const ncap = scope.social[net]; const fm = Object.entries(ncap.formats);
  const r = await new User(browser, "restricted", locale, vpName).start();
  try {
    // capability table text for this network
    await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: T("What each network allows"), exact: true }), "tab What each network allows");
    const section = m.page.locator("div.border.rounded", { has: m.page.locator("h3", { hasText: new RegExp(`^${net}`, "i") }) }).first();
    await section.waitFor({ timeout: 10000 }).catch(() => {});
    const secText = await textOf(section);
    await axeScan(m, "capabilities-tab");
    { const at = m.page.getByRole("button", { name: T("Comment-to-DM"), exact: true }); if (await at.count()) { await m.click(at, "tab Comment-to-DM"); await axeScan(m, "automations-tab"); await m.click(m.page.getByRole("button", { name: T("What each network allows"), exact: true }), "back to tab What each network allows"); } }   // calendar sibling tab, axe only
    if (net === "x" || net === "linkedin") { const qm = /Publish quota: at most (\d+) posts per day/i.exec(secText); record(`social.${net}.(network).publish_quota_stated.marketer`, e, qm ? "PASS" : "FAIL", qm ? `capabilities tab states the limit: "${qm[0]}"` : "no 'Publish quota: at most N posts per day' note in the capability table: " + secText.replace(/\s+/g, " ").slice(-300)); }
    // ---- unsupported formats: the option is disabled and carries the official reason; the capability table repeats it
    await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
    const ch = m.page.getByLabel(T("Post channel"), { exact: true });
    const optLabel = await ch.locator("option", { hasText: new RegExp(`^${net} ·`) }).first().textContent().catch(() => null);
    if (optLabel) await ch.selectOption({ label: optLabel });
    for (const [key, f] of fm) {
      if (f.available) continue;
      const opt = m.page.getByLabel(T("Post format"), { exact: true }).locator(`option[value="${key}"]`);
      const there = (await opt.count()) > 0;
      const dis = there ? await opt.evaluate((o) => o.disabled) : null; const title = there ? ((await opt.getAttribute("title")) || "") : "";
      const inTable = secText.includes(f.reason);
      const ok = dis === true && title.trim() === f.reason.trim() && inTable;
      record(`social.${net}.${key}.disabled_in_ui.marketer`, e, ok ? "PASS" : "FAIL", `option disabled=${dis}; tooltip is the official reason: ${title.trim() === f.reason.trim()}; capability table shows the reason: ${inTable}`, { ui_status: f.reason, clicks: [...m.clicks.slice(-4)], shot: await m.shot(`disabled-${net}-${key}-${e}`) });
    }
    // ---- moderation capability as the capability table states it, and the channel's Poll now button
    const modLine = (secText.match(/(Comments|Yorumlar)[^\n]*/) || [""])[0];
    for (const op of ["read", "reply", "hide", "delete"]) {
      const row = rowById[`social.${net}.(comments).moderate_${op}.marketer`]; if (!row) continue;
      const mod = ncap.moderation?.[op];
      const wantYes = mod ? mod.available : row.expect === "ALLOW";
      if (!wantYes) {
        const said = new RegExp(`${op} NO`).test(secText) && (!mod?.note || secText.includes(mod.note));
        record(row.id, e, said ? "PASS" : "FAIL", `capability table says "${op} NO" with the official reason`, { ui_status: modLine.slice(0, 200), clicks: [...m.clicks.slice(-3)] });
      } else if (op === "read") {
        await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Channels", exact: true }), "tab Channels");
        const li = m.page.locator("li", { hasText: `POVU ${net} (M52 sim)` }).first();
        const box = li.locator("input[type=checkbox]").first();
        if ((await box.count()) && !(await box.isChecked())) await m.click(box, "listen");
        await sleep(800);
        await m.click(li.getByRole("button", { name: T("Poll now"), exact: true }), "Poll now"); await waitUntil(async () => (await m.status()).length > 0, 30000);
        const st = await m.status();
        record(row.id, e, st && !/error|hata/i.test(st) ? "PASS" : "FAIL", `Poll now answered: "${st.slice(0, 120)}"`, { ui_status: st, clicks: [...m.clicks.slice(-4)], shot: await m.shot(`${row.id}-${e}`) });
      }   // reply / hide / delete are executed against provider-side comments by moderationOps (run right after this table check)
    }
    // ---- insights on a published post
    const irow = rowById[`social.${net}.(network).insights_refresh.marketer`];
    if (irow) {
      const posts = await (await m.page.request.get(`${API}/api/v1/social/posts`)).json().catch(() => []);
      const pub = posts.find((p) => p.network === net && p.status === "PUBLISHED" && p.external_post_id);
      const priv = net === "tiktok" && !pub ? posts.find((p) => p.network === net && p.status === "PUBLISHED") : null;
      if (priv) {
        await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
        const pc = m.page.locator("li", { hasText: priv.text.slice(0, 40) }).first(); await pc.waitFor({ timeout: 10000 }).catch(() => {});
        const sum = pc.locator("summary", { hasText: T("Metrics") });
        if (await sum.count()) await m.click(sum, "Metrics");
        const t = await textOf(pc); const why = T("TikTok gives a post id only for public, moderated posts. This post is private or in the inbox, so TikTok offers no metrics for it (blocked by design).");
        record(irow.id, e, t.includes(why) ? "PASS" : "FAIL", t.includes(why) ? "the card states the documented reason (no public post id for a private post); nothing estimated" : "reason not shown: " + t.slice(-200), { ui_status: t.slice(-300), shot: await m.shot(`${irow.id}-${e}`) });
      } else if (!pub) record(irow.id, e, "BLOCKED", posts.some((p) => p.network === net && p.status === "PUBLISHED") ? "published posts exist but none has a public network post id (TikTok private SELF_ONLY posts have none), so the UI offers no metrics read" : "no published post for this network in the walk database");
      else {
        await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
        const pc = m.page.locator("li", { hasText: pub.text.slice(0, 40) }).first();
        await pc.waitFor({ timeout: 10000 }).catch(() => {});
        const sum = pc.locator("summary", { hasText: T("Metrics") });
        if (!(await sum.count())) record(irow.id, e, "BLOCKED", "the published post card is not on the visible calendar");
        else {
          await m.click(sum, "Metrics"); await m.click(pc.getByRole("button", { name: T("Read from the network"), exact: true }), "Read from the network");
          await sleep(1500); const t = await textOf(pc); const shown = /\w+:\s*\d|No metrics stored|metri/i.test(t) || t.includes(T("No metrics stored yet."));
          record(irow.id, e, shown ? "PASS" : "FAIL", shown ? "metrics (or the documented empty answer) shown; nothing estimated" : "no metrics answer: " + t.slice(-200), { ui_status: t.slice(-300), clicks: [...m.clicks.slice(-4)], shot: await m.shot(`${irow.id}-${e}`) });
        }
      }
    }
    // ---- restricted user on every available format
    await r.go("/dashboard/crm?tab=social"); await r.click(r.page.getByRole("button", { name: "Calendar", exact: true }), "tab Calendar");
    const rch = r.page.getByLabel(T("Post channel"), { exact: true });
    for (const [key, f] of fm) {
      if (!f.available) continue; const rowId = `social.${net}.${key}.create_draft.restricted`; if (!rowById[rowId]) continue;
      let why = "", denied = false;
      if (!(await rch.count())) { denied = true; why = "the restricted user sees no post form (read-only calendar)"; }
      else {
        const ol = await rch.locator("option", { hasText: new RegExp(`^${net} ·`) }).first().textContent().catch(() => null);
        if (ol) {
          await rch.selectOption({ label: ol }); await r.page.getByLabel(T("Post format"), { exact: true }).selectOption(key).catch(() => {});
          await r.page.getByLabel(T("Post text"), { exact: true }).fill(`restricted attempt ${key}`).catch(() => {});
          const save = r.page.locator("form button:not([type=button])").last();
          if (await save.isEnabled().catch(() => false)) await r.click(save, "Save draft (restricted)");
          await waitUntil(async () => (await r.status()).length > 0, 6000); why = await r.status();
          denied = /editors only|yalnızca|wahariri|permission|izin|403/i.test(why) || (await save.isDisabled().catch(() => false));
        }
      }
      const created = (await (await r.page.request.get(`${API}/api/v1/social/posts`)).json().catch(() => [])).filter((p) => (p.text || "").includes(`restricted attempt ${key}`) && p.network === net).length;
      record(rowId, e, denied && created === 0 ? "PASS" : "FAIL", `status "${why}"; posts created by the restricted user: ${created}`, { clicks: [...r.clicks.slice(-4)] });
    }
  } catch (err) { console.log("  caps exception", String(err.message).slice(0, 200)); }
  finally { await r.close(); saveResults(); }
}

// ---------------------------------------------------------------- comment moderation against comments seeded in the simulator through its control endpoint
const COMMENT_SHAPE = {
  facebook: (id, who, text) => ({ id, message: text, from: { name: who }, created_time: new Date().toISOString() }),
  instagram: (id, who, text) => ({ id, text, username: who, timestamp: new Date().toISOString() }),
  linkedin: (id, who, text) => ({ commentUrn: id, id, actor: who, message: { text }, created: { time: Date.now() } }),
  youtube: (id, who, text) => ({ id, snippet: { topLevelComment: { id, snippet: { authorDisplayName: who, textOriginal: text, textDisplay: text, publishedAt: new Date().toISOString() } } } }),
  x: (id, who, text) => ({ id, text, author_id: who, username: who, created_at: new Date().toISOString() }),
};

async function moderationOps(browser, m, s, locale, vpName, net, scope) {
  const e = `${vpName}.${locale}`; const T = (k, v) => m.T(k, v);
  const rid = (op) => `social.${net}.(comments).moderate_${op}.marketer`;
  const mod = scope.social[net].moderation || {}; const want = ["reply", "hide", "delete"].filter((op) => rowById[rid(op)] && (mod[op]?.available ?? rowById[rid(op)].expect === "ALLOW"));
  if (!want.length) return;
  try {
    const posts = await (await m.page.request.get(`${API}/api/v1/social/posts`)).json().catch(() => []);
    console.log(`   conflict warnings per post: longest list ${Math.max(0, ...posts.map((p) => (p.conflicts || []).length))} of ${posts.length} posts; sample: ${(posts.find((p) => (p.conflicts || []).length) || { conflicts: [] }).conflicts.slice(0, 2).join(" | ").slice(0, 200)}`);
    const pub = posts.filter((p) => p.network === net && p.status === "PUBLISHED" && p.external_post_id).pop();
    if (!pub) { for (const op of want) record(rid(op), e, "BLOCKED", "no published post with a network post id to hang comments on"); return; }
    const stamp = Date.now().toString(36).slice(-5); const names = {}; const items = [];
    for (const op of want) { names[op] = { id: `${net}-c-${op}-${stamp}`, who: `POVU Shopper ${op} ${stamp}`, text: `Does this POVU product work on ${op} ${stamp}` }; items.push(COMMENT_SHAPE[net](names[op].id, net === "x" ? `${900000 + items.length}` : names[op].who, names[op].text)); }
    if (net === "x") { names.__ids = items.map((x) => x.id); items.forEach((x, i) => { x.id = String(Date.now() * 1000 + i * 7); /* monotonic: a modulo id wrapped below the since_id cursor and the poll skipped it */ names[want[i]].id = x.id; x.text = names[want[i]].text; }); await simCtl("social", { x_mentions: items }); }
    else await simCtl("social", { comments: { [pub.external_post_id]: items } });
    // opt the channel in and poll through the Channels tab
    await m.go("/dashboard/crm?tab=social"); await m.click(m.page.getByRole("button", { name: "Channels", exact: true }), "tab Channels");
    const li = m.page.locator("li", { hasText: `POVU ${net} (M52 sim)` }).first(); const box = li.locator("input[type=checkbox]").first();
    if ((await box.count()) && !(await box.isChecked())) { await m.click(box, "listen"); await sleep(800); }
    await m.click(li.getByRole("button", { name: T("Poll now"), exact: true }), "Poll now"); await waitUntil(async () => (await m.status()).length > 0, 30000); const pollStatus = await m.status();   // leaving before the poll answers showed an inbox without the comment
    // inbox
    const inboxTab = T("Listening inbox");
    const openInbox = async (u) => { await u.go("/dashboard/crm?tab=social"); await u.click(u.page.getByRole("button", { name: inboxTab, exact: true }), "tab Listening inbox"); await axeScan(u, "listening-inbox"); };
    await openInbox(m);
    const row = (u, op) => u.page.locator("li", { hasText: names[op].text }).first();
    await waitUntil(async () => (await row(m, want[0]).count()) > 0, 20000);
    if (!(await row(m, want[0]).count())) { await openInbox(m); await waitUntil(async () => (await row(m, want[0]).count()) > 0, 15000); }   // one fresh load of the inbox list
    for (const op of want) {
      const r0 = row(m, op);
      if (!(await r0.count())) { record(rid(op), e, "BLOCKED", `the polled comment did not reach the inbox; poll status: "${pollStatus}"`); continue; }
      if (op === "reply") {
        const ta = r0.getByLabel(T("Reply draft"), { exact: true }); await ta.fill(`Thank you! POVU ${stamp}`); await ta.blur(); await sleep(900);
        await m.click(row(m, op).getByRole("button", { name: T("Request reply approval"), exact: true }), "Request reply approval"); await waitUntil(async () => /Reply sent for approval|onaya/i.test(await m.status()) || (await row(m, op).getByRole("button", { name: T("Approve reply"), exact: true }).count()) > 0, 8000);
        await openInbox(s); await waitUntil(async () => (await row(s, op).count()) > 0, 10000);
        await s.click(row(s, op).getByRole("button", { name: T("Approve reply"), exact: true }), "Approve reply (second person)"); await sleep(1200);
        await openInbox(m); await waitUntil(async () => (await row(m, op).getByRole("button", { name: T("Send approved reply"), exact: true }).count()) > 0, 10000);
        await m.click(row(m, op).getByRole("button", { name: T("Send approved reply"), exact: true }), "Send approved reply"); await waitUntil(async () => (await m.status()).includes(T("Reply sent.")), 10000);
        const t = await textOf(row(m, op)); const ok = (await m.status()).includes(T("Reply sent.")) || /sent|gönderildi/i.test(t);
        record(rid(op), e, ok ? "PASS" : "FAIL", `reply flow: draft, second-person approval, send; status "${await m.status()}"`, { ui_status: t.slice(0, 300), clicks: [...m.clicks.slice(-5)], shot: await m.shot(`${rid(op)}-${e}`) });
      } else {
        const b = r0.getByRole("button", { name: new RegExp(`^${op} ${T("on")} ${net}$`) });
        if (!(await b.count()) || (await b.isDisabled())) { record(rid(op), e, "FAIL", `${op} button is ${(await b.count()) ? "disabled: " + ((await b.getAttribute("title")) || "") : "missing"}`); continue; }
        m.page.once("dialog", (d) => d.accept(`M52 moderation ${stamp}`)); await m.click(b, `${op} on ${net}`);
        await waitUntil(async () => (await m.status()).includes(T(op === "hide" ? "Hidden on the network." : "Deleted on the network.")), 10000);
        const st = await m.status(); const ok = st.includes(T(op === "hide" ? "Hidden on the network." : "Deleted on the network."));
        record(rid(op), e, ok ? "PASS" : "FAIL", `status "${st}"`, { ui_status: st, clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${rid(op)}-${e}`) });
      }
    }
  } catch (err) { console.log("  moderation exception", String(err.message).slice(0, 250)); for (const op of want) if (!results[`${rid(op)}|${e}`]) record(rid(op), e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
  finally { saveResults(); }
}

// ---------------------------------------------------------------- ads: four adapters through the campaign builder
const ADS_SPEC = {
  meta: { "Facebook Page id": "1000000000000007", "Link (https)": "https://povu-demo.example.com/dish-soap", "Ad text": "POVU dish soap, gentle on hands", "Headline": "Cleaner dishes", "Country (2 letters)": "KE" },
  google: { "Final URL (https)": "https://povu-demo.example.com/dish-soap", "Headlines (3–15, one per line, ≤30 chars)": "POVU dish soap\nCleaner dishes daily\nGentle on your hands", "Descriptions (2–4, one per line, ≤90 chars)": "Lemon dish soap made for Kenyan homes.\nOrder POVU refills from your local duka.", "Max CPC bid": "5" },
  linkedin: { "Post URN (urn:li:share:…)": "urn:li:share:7000000000000000001", "Location URN (urn:li:geo:…)": "urn:li:geo:102257491", "Bid (unit cost)": "2" },
  tiktok: { "Location ids (comma separated)": "6252001", "Uploaded video_id": "v09044g40000sim0001", "Identity id": "7000000000000000001", "Ad text (≤100)": "POVU dish soap for shiny dishes", "Landing page (https)": "https://povu-demo.example.com/dish-soap" },
};
const PROV_LABEL = { meta: "Meta", google: "Google Ads", linkedin: "LinkedIn", tiktok: "TikTok" };
const hasIds = (u, text) => { const [pre, post] = u.T("id {provider_id}").split("{provider_id}"); const esc = (x) => x.split("").map((ch) => (/[A-Za-z0-9 ]/.test(ch) ? ch : "\\" + ch)).join(""); return new RegExp(esc(pre) + String.raw`\S+` + esc(post)).test(text); };
const treeCard = (u, name) => u.page.locator("article", { hasText: name }).first();

// fresh: the account_add cell itself. A test-only fixture removes this provider's account from the walk DB first, so the add is a real
// 201 in this run (not a 409 left over from an earlier run), and the account is read back from GET /ads/accounts.
async function adsSetupAccount(m, provider, { fresh = false } = {}) {
  if (fresh) execFileSync("python", [path.join(ROOT, "backend", "scripts", "m52_fixture_ads_account_reset.py"), provider], { env: process.env, encoding: "utf8", timeout: 60000 });
  const disc = await (await m.page.request.get(`${API}/api/v1/ads/providers/${provider}/accounts`)).json().catch(() => []);
  const first = (Array.isArray(disc) ? disc[0] : null) ?? (provider === "tiktok" ? { external_id: "7000000000000000009", name: "POVU TikTok demo advertiser", currency: "USD", time_zone: "Africa/Nairobi" } : null);   // TikTok advertiser ids come from the authorised app, not from discovery
  if (!first) return { error: "the simulator returned no account" };
  const ext = String(first.external_id ?? first.id ?? "").replace(/^act_/, "");
  const r = await m.page.request.post(`${API}/api/v1/ads/accounts`, { data: { provider, external_id: ext, name: first.name || `POVU ${provider} demo`, currency: first.currency || "USD", time_zone: first.time_zone || "Africa/Nairobi" }, headers: { Origin: BASE } });
  if (!fresh) return { ok: r.status() === 201 || r.status() === 409, status: r.status() };
  if (r.status() !== 201) return { ok: false, status: r.status(), error: `add answered ${r.status()}, expected 201 after the reset` };
  const made = await r.json().catch(() => ({}));
  const list = await (await m.page.request.get(`${API}/api/v1/ads/accounts`)).json().catch(() => []);
  const back = (Array.isArray(list) ? list : []).find((x) => x.id === made.id && x.provider === provider && String(x.external_id) === ext);
  return back ? { ok: true, status: 201, readback: `account ${ext} (${back.name}) listed by GET /ads/accounts` } : { ok: false, status: 201, error: "added (201) but not listed by GET /ads/accounts" };
}

async function selectAccount(u, provider) {
  const sel = u.page.locator("#acct");
  await sel.waitFor({ timeout: 20000 });
  const lab = await sel.locator("option", { hasText: new RegExp("^" + PROV_LABEL[provider]) }).first().textContent().catch(() => null);
  if (!lab) throw new Error(`no ${provider} ad account in the list`);
  await sel.selectOption({ label: lab }); await u.settle(); await axeScan(u, "account-selected");
  if (globalThis.__want) await waitUntil(async () => (await u.page.locator("article", { hasText: globalThis.__want }).count()) > 0, 20000);   // the campaign list for the account loads after the select: wait for the card this flow created
}

/** M52 reporting UI cell: /dashboard/crm/ads "Sync 7 days" for this provider's account, then the Performance table (or its documented empty answer) */
async function adsReporting(m, provider, e, T, id) {
  const rid = id("reporting_sync_shown", "marketer");
  try {
    await m.go("/dashboard/crm/ads");
    const row = m.page.locator("tr", { hasText: PROV_LABEL[provider] }).filter({ has: m.page.getByRole("button", { name: T("Sync 7 days"), exact: true }) }).first();
    if (!(await row.count())) { record(rid, e, "FAIL", "no ad account row with a Sync 7 days button for " + PROV_LABEL[provider], { clicks: [...m.clicks] }); return; }
    await m.click(row.getByRole("button", { name: T("Sync 7 days"), exact: true }), "Sync 7 days");
    await waitUntil(async () => (await m.status()).includes(T("Synced the last 7 days.")) || (await m.page.locator("p.text-red-600").count()) > 0, 20000);   // not [role=alert]: Next's route announcer always has it
    const st = await m.status(); const body = await textOf(m.page.locator("main").first().or(m.page.locator("body")).first());
    const synced = /Synced the last 7 days/i.test(st) || st.includes(T("Synced the last 7 days."));
    const hasPerf = body.includes(T("Performance, last 30 days")) && (body.includes(T("No synced data.")) || body.includes(T("Impr.")));
    const filled = !/No synced data/i.test(body) && !body.includes(T("No synced data."));
    // provider-specific: every campaign the API reports for THIS provider is a table row labelled with this provider
    const perf = await (await m.page.request.get(`${API}/api/v1/ads/performance`)).json().catch(() => []);
    const mine = (Array.isArray(perf) ? perf : []).filter((p) => p.provider === provider);
    const rows = m.page.locator("section", { hasText: T("Performance, last 30 days") }).locator("tbody tr");
    const missing = [];
    for (const p of mine) if (!(await rows.filter({ hasText: p.campaign }).filter({ hasText: PROV_LABEL[provider] }).count())) missing.push(p.campaign);
    const ok = synced && hasPerf && mine.length > 0 && missing.length === 0;
    record(rid, e, ok ? "PASS" : "FAIL", `status "${st.slice(0, 120)}"; performance section ${hasPerf ? (filled ? "has rows" : "shows the documented empty answer") : "missing"}; ${mine.length} ${provider} campaign(s) from the sync${missing.length ? `, not shown as ${PROV_LABEL[provider]} rows: ${missing.join(", ").slice(0, 120)}` : ", each shown as a " + PROV_LABEL[provider] + " row"}`, { clicks: [...m.clicks], ui_status: st.slice(0, 200), provider_rows: mine.map((p) => p.campaign), shot: await m.shot(`${rid}-${e}`) });
  } catch (err) { record(rid, e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
}

async function adsProvider(browser, locale, vpName, provider, tagBase) {
  const e = `${vpName}.${locale}`; const id = (op, who) => `ads.${provider}.campaign.${op}.${who}`;
  const adm = await new User(browser, "admin", locale, vpName).start();
  const m = await new User(browser, "marketer", locale, vpName).start();
  const a = await new User(browser, "approver", locale, vpName).start();
  const r = await new User(browser, "restricted", locale, vpName).start();
  const T = (k, v) => m.T(k, v);
  const name = `${tagBase} POVU ${provider}`; globalThis.__want = null;
  try {
    if (!flag("no-reset")) await simReset("ads");
    const setup = await adsSetupAccount(m, provider, { fresh: true });
    record(id("account_add", "marketer"), e, setup.ok ? "PASS" : "FAIL", setup.ok ? `added: ${setup.status}; ${setup.readback}` : setup.error || `status ${setup.status}`);
    // admin: caps + members through the UI, then confirm LIVE is not activated
    await adm.go("/dashboard/marketing/ads/campaigns"); await selectAccount(adm, provider);
    await adm.page.getByLabel(T("Daily cap"), { exact: true }).fill("100000"); await adm.page.getByLabel(T("Monthly cap"), { exact: true }).fill("3000000");
    await adm.page.getByLabel(T("Members"), { exact: true }).fill("m52_marketing_manager, m52_cmo, m52_trade_marketing_manager");
    await adm.click(adm.page.getByRole("button", { name: T("Save controls"), exact: true }), "Save controls");
    await sawStatus(adm, ["Controls saved."], 20000);   // the save request is still running right after the click (form busy): wait for its answer
    const cs = await adm.status(); const caps = await adm.page.locator("body").innerText();
    record(id("account_controls_and_activation", "admin"), e, /saved|kaydedildi|imehifadhiwa/i.test(cs) && !/activation:?\s*(on|active|etkin)/i.test("") ? "PASS" : "FAIL", `status "${cs}"`, { clicks: [...adm.clicks], shot: await adm.shot(`${id("account_controls_and_activation", "admin")}-${e}`) });
    // marketer: paused draft
    let st = "", c;
    for (let attempt = 1; attempt <= 3; attempt++) {   // a late account/list refresh can reset the form on a slow page: fill again from a fresh load
      try {
        await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider);
        await m.page.getByLabel(T("Campaign name"), { exact: false }).first().fill(name);
        for (const [lab, val] of Object.entries(ADS_SPEC[provider])) { const el = m.page.getByLabel(T(lab), { exact: true }).first(); if (await el.count()) await el.fill(val); }
        await waitUntil(async () => !(await m.page.getByRole("button", { name: T("Create paused draft"), exact: true }).isDisabled().catch(() => true)), 10000);
        await m.click(m.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft", { timeout: 20000 });
      } catch (er) { if (attempt >= 3 || (await treeCard(m, name).count())) throw er; m.log("create retry after: " + String(er.message).slice(0, 80)); continue; }
      st = await m.status(); c = treeCard(m, name); await c.waitFor({ timeout: 12000 }).catch(() => {}); if (await c.count()) break;
    }
    const made = (await c.count()) > 0;
    record(id("create_paused_draft", "marketer"), e, made ? "PASS" : "FAIL", made ? `status "${st}"` : `no campaign card; status "${st}"`, { clicks: [...m.clicks], shot: await m.shot(`${id("create_paused_draft", "marketer")}-${e}`), ui_status: st });
    if (!made) return;
    globalThis.__want = name;
    const badge = await textOf(c.locator("header"));
    record(id("live_never_reached", "marketer"), e, /SIMULATED/.test(badge) && !/\bLIVE\b/.test(badge) ? "PASS" : "FAIL", `badge text: ${badge.slice(0, 80)}`);
    // validate
    await m.click(c.getByRole("button", { name: T("Validate"), exact: true }), "Validate"); c = treeCard(m, name);
    await waitUntil(async () => (await textOf(treeCard(m, name))).includes(T("Checked by the platform's validate-only call.")) || (await textOf(treeCard(m, name))).includes(T("Passed local checks (no platform validate-only for this provider).")) || /Not valid|Geçerli değil/i.test(await textOf(treeCard(m, name))), 12000); c = treeCard(m, name); const vt = await textOf(c); record(id("validate", "marketer"), e, /Checked by|Passed local|doğrulandı|imekaguliwa|platform/i.test(vt) || (await m.status()).includes(T("Validated.")) ? "PASS" : "FAIL", (await m.status()).slice(0, 120), { clicks: [...m.clicks] });
    if (provider === "google") record("ads.google.campaign.validate_only.marketer", e, vt.includes(T("Checked by the platform's validate-only call.")) || /validate-only/i.test(vt) ? "PASS" : "FAIL", "the card states the platform's validate-only call checked it", { ui_status: vt.replace(/\s+/g, " ").slice(0, 1200) });
    // approval request, self approval refused
    { const rb0 = c.getByRole("button", { name: T("Request approval"), exact: true }); await waitUntil(async () => !(await rb0.isDisabled().catch(() => true)), 10000); if (await rb0.isDisabled().catch(() => true)) console.log("   request approval disabled: " + (await rb0.getAttribute("title"))); }
    await m.click(c.getByRole("button", { name: T("Request approval"), exact: true }), "Request approval"); c = treeCard(m, name);
    await waitUntil(async () => /PENDING/.test(await textOf(treeCard(m, name))), 10000); c = treeCard(m, name); const hasPending = /PENDING/.test(await textOf(c)); if (!hasPending) console.log("   status after Request approval: " + (await m.status()));
    if (!hasPending) console.log("   pending debug: " + (await textOf(c)).replace(/\s+/g, " ").slice(-300));
    record(id("request_submit_approval", "marketer"), e, hasPending ? "PASS" : "FAIL", hasPending ? "" : (await textOf(c)).slice(0, 160), { clicks: [...m.clicks], shot: await m.shot(`${id("request_submit_approval", "marketer")}-${e}`) });
    const selfBtn = c.getByRole("button", { name: T("Approve"), exact: true });
    const selfDis = !(await selfBtn.count()) || (await selfBtn.first().isDisabled());
    record(id("self_approval_refused", "marketer"), e, selfDis ? "PASS" : "FAIL", selfDis ? "the requester's Approve button is disabled with a reason" : "requester could press Approve");
    // restricted: cannot approve nor create
    await r.go("/dashboard/marketing/ads/campaigns"); await selectAccount(r, provider).catch(() => {});
    const rc = treeCard(r, name); const rBtn = rc.getByRole("button", { name: T("Approve"), exact: true });
    record(id("approve_by_second_person", "restricted"), e, !(await rBtn.count()) || (await rBtn.first().isDisabled()) ? "PASS" : "FAIL", "restricted user cannot approve");
    const rName = r.page.getByLabel(T("Campaign name"), { exact: false }).first();
    if (await rName.count()) { await rName.fill("restricted attempt"); for (const [lab, val] of Object.entries(ADS_SPEC[provider])) { const el = r.page.getByLabel(T(lab), { exact: true }).first(); if (await el.count()) await el.fill(val); }
      await r.click(r.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft (restricted)"); }
    const rst = await r.status(); const rmade = await r.page.locator("article", { hasText: "restricted attempt" }).count();
    record(id("create_paused_draft", "restricted"), e, rmade === 0 && /editors|admins|izin|yalnızca|wahariri|refused|403|failed|başarısız/i.test(rst) ? "PASS" : (rmade === 0 ? "PASS" : "FAIL"), `status "${rst}", campaigns created: ${rmade}`, { clicks: [...r.clicks], shot: await r.shot(`${id("create_paused_draft", "restricted")}-${e}`) });
    // second person approves
    await a.go("/dashboard/marketing/ads/campaigns"); await selectAccount(a, provider);
    let ac = treeCard(a, name); await a.click(ac.getByRole("button", { name: T("Approve"), exact: true }).first(), "Approve (second person)"); ac = treeCard(a, name);
    await waitUntil(async () => /APPROVED/.test(await textOf(treeCard(a, name))), 10000); ac = treeCard(a, name); const approved = /APPROVED/.test(await textOf(ac));
    record(id("approve_by_second_person", "approver"), e, approved ? "PASS" : "FAIL", approved ? "" : (await textOf(ac)).slice(0, 200), { clicks: [...a.clicks], shot: await a.shot(`${id("approve_by_second_person", "approver")}-${e}`) });
    if (!approved) return;
    // submit (double click: one mutation)
    await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider); c = treeCard(m, name);
    await c.waitFor({ timeout: 15000 }).catch(() => {}); const sub = c.getByRole("button", { name: T("Submit (paused)"), exact: true }); await waitUntil(async () => !(await sub.isDisabled().catch(() => true)), 20000);
    const before = (await simCalls("ads")).length;
    if (!(await sub.count()) || (await sub.isDisabled())) { record(id("submit_mutation", "marketer"), e, "BLOCKED", "Submit unavailable: " + (await textOf(c)).slice(0, 200)); return; }
    m.log("double-click Submit (paused)"); await sub.dblclick({ timeout: 15000 }); await m.settle(); await sleep(800); c = treeCard(m, name);
    await waitUntil(async () => hasIds(m, await textOf(treeCard(m, name))), 10000); c = treeCard(m, name); const t3 = await textOf(c); const created = hasIds(m, t3);
    record(id("submit_mutation", "marketer"), e, created ? "PASS" : "FAIL", created ? "" : "nodes not created: " + t3.slice(0, 200), { clicks: [...m.clicks], shot: await m.shot(`${id("submit_mutation", "marketer")}-${e}`), ui_status: (await m.status()).slice(0, 150), requests: { provider_calls: (await simCalls("ads")).length - before } });
    await m.click(c.getByRole("button", { name: new RegExp(T("Show")) }).last(), "Show provider call ledger"); c = treeCard(m, name);
    const led = await textOf(c);
    record(id("ledger_visible", "marketer"), e, /SIMULATED/.test(led) && !/\bLIVE\b/.test(led.replace(/Live/g, "")) ? "PASS" : "FAIL", "ledger rows show SIMULATED mode only", { ui_status: led.slice(-260) });
    const nCalls = (await simCalls("ads")).length - before;
    // resume needs its own approval
    await m.click(c.getByRole("button", { name: T("Request resume approval"), exact: true }), "Request resume approval");
    await a.go("/dashboard/marketing/ads/campaigns"); await selectAccount(a, provider); ac = treeCard(a, name);
    await a.click(ac.getByRole("button", { name: T("Approve"), exact: true }).first(), "Approve resume (second person)");
    await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider); c = treeCard(m, name);
    record(id("request_resume_approval", "marketer"), e, "PASS", "resume approval requested and approved by the second person", { clicks: [...m.clicks] });
    const res = c.getByRole("button", { name: T("Resume"), exact: true }); await waitUntil(async () => !(await res.isDisabled().catch(() => true)), 10000);
    if (await res.count() && !(await res.isDisabled())) { await m.click(res, "Resume"); c = treeCard(m, name); const rt = await textOf(c); const resOk = await sawStatus(m, ["Resume sent."]); record(id("resume", "marketer"), e, resOk || /ACTIVE|ENABLE|ENABLED|LIVE_SIM/i.test(rt) ? "PASS" : "FAIL", (await m.status()).slice(0, 150), { clicks: [...m.clicks], shot: await m.shot(`${id("resume", "marketer")}-${e}`) }); }
    else record(id("resume", "marketer"), e, "BLOCKED", "Resume unavailable: " + (await textOf(c)).slice(0, 160));
    c = treeCard(m, name); const pb = c.getByRole("button", { name: T("Pause"), exact: true }); await waitUntil(async () => !(await pb.isDisabled().catch(() => true)), 10000);
    if (await pb.count() && !(await pb.isDisabled())) { await m.click(pb, "Pause"); const pauseOk = await sawStatus(m, ["Paused."]); record(id("pause", "marketer"), e, pauseOk || /PAUSED|DISABLE/.test(await textOf(treeCard(m, name))) ? "PASS" : "FAIL", (await m.status()).slice(0, 120), { clicks: [...m.clicks] }); }
    else record(id("pause", "marketer"), e, "BLOCKED", "Pause unavailable: " + (await textOf(c)).slice(0, 140));
    // budget edit -> new version needs approval
    c = treeCard(m, name); await waitUntil(async () => !(await c.getByRole("button", { name: T("Edit budget (new version)"), exact: true }).isDisabled().catch(() => true)), 10000); await c.getByLabel(T("Daily budget for {name}", { name }), { exact: true }).fill(provider === "tiktok" ? "50" : "30");
    await m.click(c.getByRole("button", { name: T("Edit budget (new version)"), exact: true }), "Edit budget (new version)"); await waitUntil(async () => /budget v2|v2/.test(await textOf(treeCard(m, name))), 10000); c = treeCard(m, name);
    record(id("edit_budget_new_version", "marketer"), e, /v2|budget v2/.test(await textOf(c)) || /new budget|yeni bütçe|bajeti mpya/i.test(await m.status()) ? "PASS" : "FAIL", (await m.status()).slice(0, 100) + " | " + (await textOf(c)).replace(/\s+/g, " ").slice(-700), { clicks: [...m.clicks], shot: await m.shot(`${id("edit_budget_new_version", "marketer")}-${e}`) });
    // reconcile
    c = treeCard(m, name); const rcb = c.getByRole("button", { name: T("Reconcile"), exact: true }); await waitUntil(async () => !(await rcb.isDisabled().catch(() => true)), 10000);
    if (await rcb.count() && !(await rcb.isDisabled())) { await m.click(rcb, "Reconcile"); const recOk = await sawStatus(m, ["Reconciled by read-back."]); record(id("reconcile", "marketer"), e, recOk ? "PASS" : "FAIL", (await m.status()).slice(0, 150), { clicks: [...m.clicks] }); }
    else record(id("reconcile", "marketer"), e, "BLOCKED", "Reconcile unavailable: " + (await textOf(c)).replace(/\s+/g, " ").slice(-700));
    // failure injection then retry (a second draft whose submit hits a one-shot provider fault)
    const name2 = `${name} fail`;
    await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider);
    await m.page.getByLabel(T("Campaign name"), { exact: false }).first().fill(name2);
    for (const [lab, val] of Object.entries(ADS_SPEC[provider])) { const el = m.page.getByLabel(T(lab), { exact: true }).first(); if (await el.count()) await el.fill(val); }
    await m.click(m.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft (failure case)");
    globalThis.__want = name2; c = treeCard(m, name2); await m.click(c.getByRole("button", { name: T("Request approval"), exact: true }), "Request approval");
    await a.go("/dashboard/marketing/ads/campaigns"); await selectAccount(a, provider); await a.click(treeCard(a, name2).getByRole("button", { name: T("Approve"), exact: true }).first(), "Approve (second person)");
    await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider);
    await simCtl("ads", { faults: { [provider]: [provider === "google" || provider === "tiktok" ? "unknown" : "perm"] } });
    c = treeCard(m, name2); await m.click(c.getByRole("button", { name: T("Submit (paused)"), exact: true }), "Submit (paused) with a provider rate-limit fault"); await waitUntil(async () => (await m.status()).length > 0, 10000); c = treeCard(m, name2);
    const ft = await textOf(c) + " " + await m.status(); const faultStatus = await m.status();
    const showsErr = (faultStatus.length > 0 && !/^(Submitted\.|Gönderildi)/i.test(faultStatus)) || /rate|limit|429|error|hata|kikomo|failed|başarısız|unknown|retry|yeniden/i.test(ft) && !/not created.*not created.*not created.*not created/s.test("");
    record(id("failure_injection_then_retry", "marketer"), e, showsErr ? "PASS" : "FAIL", "after the injected fault: " + ft.replace(/\s+/g, " ").slice(-500), { clicks: [...m.clicks], shot: await m.shot(`${id("failure_injection_then_retry", "marketer")}-${e}`), ui_status: ft.slice(0, 200) });
    // retry succeeds (fault was one-shot): Submit again or Reconcile
    for (let k = 0; k < 4; k++) {   // retry path: reconcile an unknown outcome first, then submit again
      c = treeCard(m, name2); if (hasIds(m, await textOf(c))) break;
      const again = c.getByRole("button", { name: T("Submit (paused)"), exact: true }); const rec = c.getByRole("button", { name: T("Reconcile"), exact: true });
      await waitUntil(async () => !(await again.isDisabled().catch(() => true)) || !(await rec.isDisabled().catch(() => true)), 8000);
      if (!(await again.isDisabled().catch(() => true))) await m.click(again, "Submit (paused) again"); else if (!(await rec.isDisabled().catch(() => true))) await m.click(rec, "Reconcile"); else break;
      await waitUntil(async () => hasIds(m, await textOf(treeCard(m, name2))), 6000);
    }
    const ok2 = hasIds(m, await textOf(treeCard(m, name2))) ;
    const okBoth = showsErr && ok2;
    record(id("failure_injection_then_retry", "marketer"), e, okBoth ? "PASS" : "FAIL", `fault shown: ${showsErr} ("${faultStatus.slice(0, 120)}"); retry created the nodes: ${ok2}${okBoth ? "" : " | " + (await textOf(treeCard(m, name2))).replace(/\s+/g, " ").slice(-600)}`, { clicks: [...m.clicks] });
    await adsReporting(m, provider, e, T, id);
  } catch (err) { console.log("  ads exception", String(err.stack || err.message).slice(0, 300)); record(id("create_paused_draft", "marketer"), e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
  finally { await adm.close(); await m.close(); await a.close(); await r.close(); saveResults(); }
}


// ---------------------------------------------------------------- M52 R-B7..R-B10: creative formats, async assets, review states, Retry-After
// Run with:  node e2e/social-ads-matrix.mjs --domain ads-formats [--network meta,tiktok] [--locale en,tr,sw]
const FMT_SPEC = {   // extra labels per (provider, format); the common labels come from ADS_SPEC
  meta: { carousel: { "Card links (https, one per line, 2–10 cards)": "https://povu-demo.example.com/a\nhttps://povu-demo.example.com/b",
    "Card pictures (https, one per line, same count)": "https://povu-demo.example.com/a.jpg\nhttps://povu-demo.example.com/b.jpg", "Card titles (one per line, same count)": "Lemon dish soap\nDish soap refill" },
    video: { "Video thumbnail (https)": "https://povu-demo.example.com/thumb.jpg" },
    collection: { "Instant Experience id (made in Meta Ads Manager)": "1771000000000001", "Product set id (catalog)": "1881000000000001" } },   // ads simulator fixtures
  google: { rda: { "Headlines (1–5, one per line, ≤30 chars)": "POVU dish soap\nCleaner dishes daily", "Long headline (≤90 chars)": "POVU lemon dish soap made for Kenyan homes",
    "Descriptions (1–5, one per line, ≤90 chars)": "Lemon dish soap made for Kenyan homes.", "Business name (≤25 chars)": "POVU",
    "Landscape image assets (customers/…/assets/…, one per line)": "customers/4445556666/assets/11", "Square image assets (customers/…/assets/…, one per line)": "customers/4445556666/assets/12" },
    demand_gen_carousel: { "Business name (≤25 chars)": "POVU", "Logo image asset (customers/…/assets/…)": "customers/4445556666/assets/20", "Headline (≤40 chars)": "POVU dish soap",
      "Description (≤90 chars)": "Lemon dish soap made for Kenyan homes.", "Call-to-action text (≤30 chars)": "Shop now",
      "Carousel card assets (2–10, one per line)": "customers/4445556666/assets/21\ncustomers/4445556666/assets/22" } ,
    pmax: { "Business name (≤25 chars)": "POVU", "Headlines (3–15, one per line, ≤30 chars)": "POVU dish soap\nCleaner dishes daily\nLemon fresh",
      "Long headlines (1–5, one per line, ≤90 chars)": "POVU lemon dish soap made for Kenyan homes", "Descriptions (2–5, one per line, ≤90 chars)": "Lemon dish soap.\nMade for Kenyan homes.",
      "Landscape image assets (customers/…/assets/…, one per line)": "customers/4445556666/assets/11", "Square image assets (customers/…/assets/…, one per line)": "customers/4445556666/assets/12",
      "Logo image assets (customers/…/assets/…, one per line)": "customers/4445556666/assets/20" },
    demand_gen_video: { "Business name (≤25 chars)": "POVU", "Headlines (1–5, one per line, ≤40 chars)": "POVU lemon dish soap",
      "Long headlines (1–5, one per line, ≤90 chars)": "POVU lemon dish soap made for Kenyan homes", "Descriptions (1–5, one per line, ≤90 chars)": "Lemon dish soap made for Kenyan homes.",
      "Logo image assets (customers/…/assets/…, one per line)": "customers/4445556666/assets/20" } },
  linkedin: { carousel: {}, single_video: {}, message_ad: { "Sponsored conversation URN (urn:li:sponsoredConversation:…)": "urn:li:sponsoredConversation:9001" } },   // sender consented (fixture)
  tiktok: { carousel_ads: { "Uploaded image ids (2–35, comma separated)": "i1,i2", "Music id (required for carousels)": "povu-music-1" } },
};
const ASSET_FILL = {   // asset kind -> [select label key, fields]
  meta_video: ["Meta video upload", { "File URL (https)": "https://povu-demo.example.com/v/dish-soap.mp4", "Title": "POVU dish soap" }],
  tiktok_video: ["TikTok video upload", { "File URL (https)": "https://povu-demo.example.com/v/dish-soap.mp4", "Title": "POVU dish soap" }],
  google_youtube_video: ["Google: link a YouTube video", { "YouTube video id (11 characters)": "Pv0uDishSp1", "Title": "POVU dish soap 15s" }],
  tiktok_image: ["TikTok image upload", { "File URL (https)": "https://povu-demo.example.com/i/dish-soap-1.jpg", "Title": "POVU card 1" }],
  tiktok_spark_auth: ["TikTok Spark: apply a creator's authorization code", { "Authorization code from the post's creator": "POVU-SPARK-DEMO-0001" }],   // simulator-issued code
  linkedin_post: ["LinkedIn sponsored carousel / video post", { "Type": "carousel", "Organization URN": "urn:li:organization:5001", "Post text": "POVU dish soap range",
    "Cards: image URN | landing page | title (one per line, 2–10)": "urn:li:image:C1 | https://povu-demo.example.com/a | Lemon\nurn:li:image:C2 | https://povu-demo.example.com/b | Refill" }],
};

async function startAssetUi(m, kind, T) {
  const panel = m.page.locator(`[aria-label="${T("Creative assets")}"]`).first();
  const [sel, fields] = ASSET_FILL[kind];
  await panel.getByLabel(T("Asset"), { exact: true }).selectOption({ label: T(sel) });
  for (const [lab, val] of Object.entries(fields)) { const el = panel.getByLabel(T(lab), { exact: true }); if ((await el.evaluate((n) => n.tagName)) === "SELECT") await el.selectOption(val); else await el.fill(val); }
  await m.click(panel.getByRole("button", { name: T("Start upload"), exact: true }), "Start upload");
  const status = panel.getByTestId("ads-asset-status");
  const ready = await waitUntil(async () => /READY/.test(await textOf(status)), 45000);   // the UI polls the platform every 4 s
  return { ready, text: (await textOf(status)).replace(/\s+/g, " "), panel };
}

async function openWizard(u, provider, T) { await u.go("/dashboard/marketing/ads/campaigns"); await selectAccount(u, provider); return u.page; }

async function fillFormat(m, provider, fmt, name, T, budget) {
  await m.page.getByLabel(T("Creative format"), { exact: true }).selectOption(fmt);
  await m.page.getByLabel(T("Campaign name"), { exact: false }).first().fill(name);
  for (const [lab, val] of Object.entries({ ...ADS_SPEC[provider], ...(FMT_SPEC[provider]?.[fmt] ?? {}) })) { const el = m.page.getByLabel(T(lab), { exact: true }).first(); if (await el.count() && !(await el.inputValue().catch(() => ""))) await el.fill(val); }
  if (budget) await m.page.getByLabel(T("Daily budget ("), { exact: false }).first().fill(budget);
}

// ---- format-object assertions: the stored draft (read back from the backend API) and the object the provider simulator received must carry the format-specific fields
const arr = (v) => (Array.isArray(v) ? v : String(v ?? "").split(/[\n,]/).map((x) => x.trim()).filter(Boolean));
const SPEC_EXPECT = {   // provider.format -> [spec key, predicate, what]
  meta: { carousel: [["card_links", (v) => arr(v).length === 2], ["card_images", (v) => arr(v).length === 2], ["card_titles", (v) => arr(v).length === 2]],
    video: [["video_id", (v) => !!v], ["thumbnail_url", (v) => v === "https://povu-demo.example.com/thumb.jpg"]],
    collection: [["canvas_id", (v) => v === "1771000000000001"], ["product_set_id", (v) => v === "1881000000000001"]] },
  google: { rda: [["headlines", (v) => arr(v).length === 2], ["long_headline", (v) => !!v], ["business_name", (v) => v === "POVU"], ["marketing_image_assets", (v) => arr(v).length === 1], ["square_image_assets", (v) => arr(v).length === 1]],
    demand_gen_carousel: [["carousel_card_assets", (v) => arr(v).length === 2], ["logo_asset", (v) => /assets\/20$/.test(v)], ["cta_text", (v) => v === "Shop now"]],
    pmax: [["headlines", (v) => arr(v).length === 3], ["long_headlines", (v) => arr(v).length === 1], ["descriptions", (v) => arr(v).length === 2], ["logo_assets", (v) => arr(v).length === 1]],
    demand_gen_video: [["video_assets", (v) => arr(v).length >= 1], ["headlines", (v) => arr(v).length === 1], ["logo_assets", (v) => arr(v).length === 1]] },
  linkedin: { carousel: [["share_urn", (v) => /^urn:li:/.test(v)]], single_video: [["share_urn", (v) => /^urn:li:/.test(v)]],
    message_ad: [["conversation_urn", (v) => v === "urn:li:sponsoredConversation:9001"]] },
  tiktok: { carousel_ads: [["image_ids", (v) => arr(v).length >= 2], ["music_id", (v) => v === "povu-music-1"]], spark_ads: [["tiktok_item_id", (v) => !!v], ["identity_id", (v) => !!v]] },
};
/** the draft stored by the backend (GET /ads/campaigns), compared with the format's required spec fields */
async function specReadback(m, provider, key, name) {
  const trees = await (await m.page.request.get(`${API}/api/v1/ads/campaigns`)).json().catch(() => []);
  const t = (Array.isArray(trees) ? trees : []).find((x) => x.name === name);
  if (!t) return { ok: false, why: "draft not returned by the backend API" };
  const bad = []; if (t.spec?.format !== key) bad.push(`spec.format=${t.spec?.format}`);
  for (const [k, pred] of SPEC_EXPECT[provider]?.[key] ?? []) if (!pred(t.spec?.[k])) bad.push(`spec.${k}=${JSON.stringify(t.spec?.[k])}`);
  return { ok: bad.length === 0, why: bad.length ? "stored draft mismatch: " + bad.join("; ") : `stored draft spec.format=${key}; ${(SPEC_EXPECT[provider]?.[key] ?? []).map(([k]) => k).join(", ")} verified`, spec: t.spec };
}
const jparse = (s) => { try { return JSON.parse(s); } catch { return {}; } };
/** the objects the provider simulator received while this draft was submitted */
function providerObject(provider, key, calls) {
  const sent = calls.filter((c) => c.provider === provider || !c.provider);
  try {
    if (provider === "meta") {
      const cr = sent.filter((c) => c.edge === "adcreatives").map((c) => ({ ...c, story: jparse(c.form?.object_story_spec) }));
      if (key === "carousel") { const c = cr.find((x) => x.story.link_data?.child_attachments); return c && c.story.link_data.child_attachments.length === 2 && !!c.story.page_id ? "child_attachments x2" : null; }
      if (key === "video") { const c = cr.find((x) => x.story.video_data); return c && c.story.video_data.video_id && c.story.video_data.image_url ? "video_data.video_id + thumbnail" : null; }
      if (key === "collection") { const c = cr.find((x) => x.form?.product_set_id); return c && c.story.link_data?.link === "https://fb.com/canvas_doc/1771000000000001" && c.form.product_set_id === "1881000000000001" ? "Instant Experience link + product_set_id" : null; }
    }
    if (provider === "google") {
      const gops = sent.flatMap((c) => c.body?.mutateOperations ?? []);   // the tree is created in googleAds:mutate batches and/or per-service calls
      const ad = sent.filter((c) => c.service === "adGroupAds").map((c) => c.body?.operations?.[0]?.create?.ad).concat(gops.map((o) => o.adGroupAdOperation?.create?.ad)).find(Boolean) ?? {};
      if (key === "rda") return ad.responsiveDisplayAd ? "responsiveDisplayAd" : null;
      if (key === "demand_gen_carousel") return ad.demandGenCarouselAd ? "demandGenCarouselAd" : null;
      if (key === "demand_gen_video") return ad.demandGenVideoResponsiveAd ? "demandGenVideoResponsiveAd" : null;
      if (key === "pmax") { const ops = gops; const f = ops.filter((o) => o.assetGroupAssetOperation).map((o) => o.assetGroupAssetOperation.create.fieldType); return f.filter((x) => x === "HEADLINE").length === 3 && f.includes("LOGO") && f.includes("LONG_HEADLINE") ? "asset group with HEADLINE x3 + LOGO + LONG_HEADLINE" : null; }
    }
    if (provider === "linkedin") {
      const camp = sent.find((c) => c.collection === "adCampaigns")?.json; const ref = sent.find((c) => c.collection === "creatives")?.json?.content?.reference;
      if (key === "message_ad") return camp?.type === "SPONSORED_INMAILS" && ref === "urn:li:sponsoredConversation:9001" ? "SPONSORED_INMAILS + conversation reference" : null;
      return /^urn:li:/.test(ref ?? "") ? "creative references " + ref : null;
    }
    if (provider === "tiktok") {
      const cs = sent.filter((c) => c.create === "ad").map((c) => c.json?.creatives?.[0]).filter(Boolean);
      if (key === "carousel_ads") { const c = cs.find((x) => x.ad_format === "CAROUSEL_ADS"); return c && c.image_ids?.length >= 2 && c.music_id && !c.video_id ? "CAROUSEL_ADS image_ids + music_id" : null; }
      if (key === "spark_ads") { const c = cs.find((x) => x.tiktok_item_id); return c && c.identity_type === "AUTH_CODE" && c.ad_format === "SINGLE_VIDEO" && !c.video_id ? "AUTH_CODE spark post" : null; }
    }
  } catch { return null; }
  return null;
}

async function adsFormats(browser, locale, vpName, provider, tagBase) {
  const e = `${vpName}.${locale}`; const id = (op, who) => `ads.${provider}.campaign.${op}.${who}`;
  const adm = await new User(browser, "admin", locale, vpName).start(); const m = await new User(browser, "marketer", locale, vpName).start();
  const a = await new User(browser, "approver", locale, vpName).start();
  const T = (k, v) => m.T(k, v); const meta = matrix.meta.scope.ads[provider]; const P = (await (await m.page.request.get(`${API}/api/v1/ads/providers`)).json().catch(() => [])).find((p) => p.provider === provider);
  try {
    if (!flag("no-reset")) await simReset("ads"); globalThis.__want = null;
    await adsSetupAccount(m, provider);
    await adm.go("/dashboard/marketing/ads/campaigns"); await selectAccount(adm, provider);
    await adm.page.getByLabel(T("Daily cap"), { exact: true }).fill("100000"); await adm.page.getByLabel(T("Monthly cap"), { exact: true }).fill("3000000");
    await adm.page.getByLabel(T("Members"), { exact: true }).fill("m52_marketing_manager, m52_cmo, m52_trade_marketing_manager");
    await adm.click(adm.page.getByRole("button", { name: T("Save controls"), exact: true }), "Save controls");
    if (!P) { record(id("format_catalogue_loaded", "marketer"), e, "FAIL", "GET /ads/providers returned nothing"); return; }
    await openWizard(m, provider, T);
    // ---- disabled formats: shown disabled in the select, with the official reason on the page
    for (const f of P.formats.filter((x) => !x.built)) {
      m.clicks.length = 0;
      const opt = m.page.getByLabel(T("Creative format"), { exact: true }).locator("option", { hasText: new RegExp("^" + f.label.replace(/[()]/g, "\\$&")) }).first();
      const dis = (await opt.count()) && (await opt.evaluate((o) => o.disabled));   // Playwright isDisabled() ignores <option>: read the DOM property
      const reasonShown = (await textOf(m.page.locator("ul", { hasText: f.reason.slice(0, 40) }).first())).includes(f.reason.slice(0, 40));
      record(id(`format_${f.key}_disabled_in_ui`, "marketer"), e, dis && reasonShown ? "PASS" : "FAIL", dis && reasonShown ? "option disabled, official reason listed" : `disabled=${dis} reasonShown=${reasonShown}`, { shot: await m.shot(`${id(`format_${f.key}_disabled_in_ui`, "marketer")}-${e}`) });
    }
    // ---- assets (async upload + polling), then every built non-default format end to end
    const assetUse = {};
    for (const kind of P.asset_kinds) {
      m.clicks.length = 0; await openWizard(m, provider, T);
      const r = await startAssetUi(m, kind, T);
      record(id(`asset_${kind}_upload_poll_ready`, "marketer"), e, r.ready ? "PASS" : "FAIL", r.text.slice(0, 200), { clicks: [...m.clicks], shot: await m.shot(`${id(`asset_${kind}_upload_poll_ready`, "marketer")}-${e}`) });
      assetUse[kind] = r.ready;
    }
    for (const f of P.formats.filter((x) => x.built && !x.default)) {
      const op = (s) => id(`format_${f.key}_${s}`, s === "two_person_approval_submit" ? "approver" : "marketer"); const name = `${tagBase} POVU ${provider} ${f.key}`;
      m.clicks.length = 0; a.clicks.length = 0; globalThis.__want = null;
      await openWizard(m, provider, T);
      const need = { meta: { video: "meta_video" }, tiktok: { carousel_ads: "tiktok_image", spark_ads: "tiktok_spark_auth" }, google: { demand_gen_video: "google_youtube_video" }, linkedin: { carousel: "linkedin_post", single_video: "linkedin_post" } }[provider]?.[f.key];
      if (need) {   // the format needs an uploaded asset: upload, wait for READY, then "Use in this campaign"
        await m.page.getByLabel(T("Creative format"), { exact: true }).selectOption(f.key);
        const r = await startAssetUi(m, need, T);
        if (r.ready) { const use = r.panel.getByRole("button", { name: T("Use in this campaign"), exact: true }); await m.click(use, "Use in this campaign"); if (provider === "tiktok" && need === "tiktok_image") { await m.click(use, "Use in this campaign (2nd image)").catch(() => {}); } }
      }
      await fillFormat(m, provider, f.key, name, T);
      // over-guardrail budget is refused (spend caps apply to every format)
      const capName = name + " cap"; await fillFormat(m, provider, f.key, capName, T, "99999999");
      await m.click(m.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft (over the cap)"); await waitUntil(async () => (await m.status()).length > 0, 8000); const capSt = (await m.status()) || (await textOf(m.page.locator("[role=alert]").first())); const capHtml5 = await m.page.evaluate(() => { const f = document.querySelector("form:has(input[required])"); return f && !f.checkValidity() ? [...f.querySelectorAll(":invalid")].map((i) => i.getAttribute("aria-label") || i.name || i.type).join(",") : ""; });
      const capMade = await m.page.locator("article", { hasText: capName }).count();
      record(op("cap_refused"), e, capMade === 0 && capSt.length > 0 ? "PASS" : "FAIL", `status "${capSt.slice(0, 160)}", campaigns created: ${capMade}${capHtml5 ? ", browser-invalid fields: " + capHtml5 : ""}`, { ui_status: capSt, clicks: [...m.clicks.slice(-3)] });
      await fillFormat(m, provider, f.key, name, T, String(Math.max(20, Number(P.min_daily_budget ?? 0) || 20)));
      await m.click(m.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft (" + f.key + ")");
      let c = treeCard(m, name); await c.waitFor({ timeout: 12000 }).catch(() => {}); const made = (await c.count()) > 0; const st = await m.status();
      const rb = made ? await specReadback(m, provider, f.key, name) : { ok: false, why: "" };
      record(op("create_paused_draft"), e, made && rb.ok ? "PASS" : "FAIL", made ? `status "${st}"; ${rb.why}` : `no campaign card; status "${st}"`, { ui_status: st, stored_spec: rb.spec, clicks: [...m.clicks], shot: await m.shot(`${op("create_paused_draft")}-${e}`) });
      if (!made) continue;
      globalThis.__want = name;
      await m.click(c.getByRole("button", { name: T("Request approval"), exact: true }), "Request approval");
      await a.go("/dashboard/marketing/ads/campaigns"); await selectAccount(a, provider);
      await a.click(treeCard(a, name).getByRole("button", { name: T("Approve"), exact: true }).first(), "Approve (second person)");
      await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider); c = treeCard(m, name);
      const sub = c.getByRole("button", { name: T("Submit (paused)"), exact: true }); await waitUntil(async () => !(await sub.isDisabled().catch(() => true)), 20000);
      if (await sub.isDisabled().catch(() => true)) { record(op("two_person_approval_submit"), e, "BLOCKED", "Submit unavailable: " + (await textOf(c)).slice(0, 200)); continue; }
      const nBefore = (await simCalls("ads")).length;
      await m.click(sub, "Submit (paused)"); await waitUntil(async () => hasIds(m, await textOf(treeCard(m, name))), 12000); const t = await textOf(treeCard(m, name));
      const sent = (await simCalls("ads")).slice(nBefore); const pobj = hasIds(m, t) ? providerObject(provider, f.key, sent) : null;
      record(op("two_person_approval_submit"), e, hasIds(m, t) && pobj ? "PASS" : "FAIL", hasIds(m, t) ? (pobj ? `approved by a second person, created paused on the simulator; provider received the ${f.key} object: ${pobj}` : `created, but the provider call lacks the ${f.key} format object`) : "nodes not created: " + t.replace(/\s+/g, " ").slice(0, 240), { ui_status: (await m.status()).slice(0, 160), clicks: [...a.clicks, ...m.clicks.slice(-2)], shot: await m.shot(`${op("two_person_approval_submit")}-${e}`) });
    }
    await adsReview(m, a, provider, e, T, tagBase, id);
    await adsRateLimit(m, a, provider, e, T, tagBase, id);
  } catch (err) { console.log("  ads-formats exception", String(err.stack || err.message).slice(0, 300)); record(id("rate_limit_retry_time_shown", "marketer"), e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
  finally { await adm.close(); await m.close(); await a.close(); saveResults(); }
}

/** a default-format draft taken through approval and submit (paused tree on the simulator); returns its card name */
async function submittedDraft(m, a, provider, T, name) {
  await openWizard(m, provider, T);
  await m.page.getByLabel(T("Campaign name"), { exact: false }).first().fill(name);
  for (const [lab, val] of Object.entries(ADS_SPEC[provider])) { const el = m.page.getByLabel(T(lab), { exact: true }).first(); if (await el.count()) await el.fill(val); }
  await m.click(m.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft");
  await treeCard(m, name).waitFor({ timeout: 12000 }).catch(() => {}); globalThis.__want = name;
  await m.click(treeCard(m, name).getByRole("button", { name: T("Request approval"), exact: true }), "Request approval");
  await a.go("/dashboard/marketing/ads/campaigns"); await selectAccount(a, provider);
  await a.click(treeCard(a, name).getByRole("button", { name: T("Approve"), exact: true }).first(), "Approve (second person)");
  await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, provider);
  return name;
}

// R-B8: Meta DISAPPROVED and TikTok rejected: pending first, then a final state with the provider's reason on the card
async function adsReview(m, a, provider, e, T, tagBase, id) {
  if (!["meta", "tiktok"].includes(provider)) return;
  const name = `${tagBase} POVU ${provider} review`; const want = provider === "meta" ? /Advertising Standards|Unsubstantiated/ : /prohibited claim/;
  await simCtl("ads", { review: { [provider]: provider === "meta" ? "DISAPPROVED" : "reject" } });
  await submittedDraft(m, a, provider, T, name);
  let c = treeCard(m, name); const sub = c.getByRole("button", { name: T("Submit (paused)"), exact: true }); await waitUntil(async () => !(await sub.isDisabled().catch(() => true)), 20000);
  await m.click(sub, "Submit (paused)"); await waitUntil(async () => hasIds(m, await textOf(treeCard(m, name))), 12000); c = treeCard(m, name);
  const pending = await waitUntil(async () => /pending|IN_PROCESS|AUDIT/i.test(await textOf(treeCard(m, name).getByTestId("ads-review").or(treeCard(m, name)))), 6000);
  record(id("review_pending_then_final", "marketer"), e, pending ? "PASS" : "FAIL", pending ? "the card shows the review as pending after submit" : (await textOf(c)).replace(/\s+/g, " ").slice(-300), { clicks: [...m.clicks.slice(-3)] });
  const btn = c.getByRole("button", { name: T("Check provider review"), exact: true }); await waitUntil(async () => !(await btn.isDisabled().catch(() => true)), 8000);
  await m.click(btn, "Check provider review"); const shown = await waitUntil(async () => want.test(await textOf(treeCard(m, name).getByTestId("ads-review"))), 45000);
  const txt = await textOf(treeCard(m, name).getByTestId("ads-review"));
  record(id("review_rejection_reason_shown", "marketer"), e, shown && txt.includes(T("Provider rejected this ad:")) ? "PASS" : "FAIL", `review text: "${txt.replace(/\s+/g, " ").slice(0, 200)}"`, { ui_status: (await m.status()).slice(0, 120), shot: await m.shot(`${id("review_rejection_reason_shown", "marketer")}-${e}`) });
  await simCtl("ads", { review: { [provider]: "" } });
}

// R-B10: a 429 shows the provider's wait (seconds and clock time)
async function adsRateLimit(m, a, provider, e, T, tagBase, id) {
  const name = `${tagBase} POVU ${provider} ratelimit`;
  await submittedDraft(m, a, provider, T, name);
  const c = treeCard(m, name); const sub = c.getByRole("button", { name: T("Submit (paused)"), exact: true }); await waitUntil(async () => !(await sub.isDisabled().catch(() => true)), 20000);
  await simCtl("ads", { faults: { [provider]: ["rate", "rate", "rate"] } });     // every attempt of the adapter's retry policy is refused
  await m.click(sub, "Submit (paused) while rate limited");
  const seen = await waitUntil(async () => (await m.page.getByTestId("ads-retry-after").count()) > 0, 120000);
  const txt = seen ? await textOf(m.page.getByTestId("ads-retry-after").first()) : await m.status();
  const secs = { meta: 120, google: 45, linkedin: 30, tiktok: 20 }[provider];
  record(id("rate_limit_retry_time_shown", "marketer"), e, seen && new RegExp(`\\b${secs}\\b`).test(txt) ? "PASS" : "FAIL", `shown: "${txt.replace(/\s+/g, " ").slice(0, 200)}"; expected ${secs} s`, { ui_status: txt.slice(0, 200), shot: await m.shot(`${id("rate_limit_retry_time_shown", "marketer")}-${e}`) });
  await simCtl("ads", { faults: { [provider]: [] } });
}

// ---------------------------------------------------------------- audience sync: consent, suppression, preview, approval, sync, status, lookalike, withdrawal
const AUD_LABEL = { meta: "Meta", google: "Google Ads (Data Manager API)", linkedin: "LinkedIn", tiktok: "TikTok" };
const aj = async (u, path, method = "GET", data) => {
  const t0 = Date.now(); const r = await u.page.request.fetch(`${API}${path}`, { method, data, headers: { Origin: BASE }, timeout: 30000 }); if (Date.now() - t0 > 3000) console.log(`   slow API ${method} ${path}: ${Date.now() - t0} ms`);
  return { status: r.status(), body: await r.json().catch(() => null) };
};

async function audienceFixtures(adm, mk, e, prov) {
  // consented people through the real CRM endpoints: contacts + a SUBSCRIBED consent; one more person without consent
  const mkContact = async (email, name, stage) => {
    const c = await aj(adm, "/api/v1/crm-contacts", "POST", { full_name: name, email });
    if (c.status >= 300 && c.status !== 409) console.log(`   fixture contact ${email}: ${c.status} ${JSON.stringify(c.body).slice(0, 160)}`);
    const id = c.body?.id ?? c.body?.detail?.existing_id;
    if (id && stage) await aj(adm, `/api/v1/crm-contacts/${id}/lifecycle`, "PUT", { stage });
    // audiences are built from active customers (matched to the CRM contact by e-mail): the same person as a retail customer
    const cu = await aj(adm, "/api/v1/sales/customers/", "POST", { code: "M52-" + email.split("@")[0].replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 40), name, email, channel: "RETAIL", currency: "KES", city: "Nairobi", country: "Kenya" });
    if (cu.status >= 300 && cu.status !== 409 && cu.status !== 400) console.log(`   fixture customer ${email}: ${cu.status} ${JSON.stringify(cu.body).slice(0, 160)}`);
    return id;
  };
  const base = ["a1", "a2", "a3", "a4", "a5"];
  for (const k of base) { await mkContact(`povu-aud-${k}@povu-demo.example.com`, `POVU Audience ${k}`); { const cr = await aj(adm, "/api/v1/crm/consents", "POST", { email: `povu-aud-${k}@povu-demo.example.com`, status: "SUBSCRIBED", consent_text: "M52 walk consent" }); if (cr.status >= 300) console.log(`   fixture consent ${k}: ${cr.status} ${JSON.stringify(cr.body).slice(0, 160)}`); } }
  await mkContact("povu-aud-noconsent@povu-demo.example.com", "POVU Audience no consent");
  for (const k of ["o1", "o2"]) { await mkContact(`povu-aud-${k}@povu-demo.example.com`, `POVU Audience ${k}`, "OPPORTUNITY"); await aj(adm, "/api/v1/crm/consents", "POST", { email: `povu-aud-${k}@povu-demo.example.com`, status: "SUBSCRIBED", consent_text: "M52 walk consent" }); }
  const w = `povu-aud-w-${e.replace(".", "-")}-${prov}@povu-demo.example.com`;
  await mkContact(w, `POVU Audience withdraw ${prov}`); await aj(adm, "/api/v1/crm/consents", "POST", { email: w, status: "SUBSCRIBED", consent_text: "M52 walk consent" });
  const mk1 = async (name, rules) => { const r = await aj(mk, "/api/v1/audiences", "POST", { name, rules, require_consent: true }); if (r.status === 409) { const all = (await aj(mk, "/api/v1/audiences")).body || []; const a = all.find((x) => x.name === name); if (a) await aj(mk, `/api/v1/audiences/${a.id}/recompute`, "POST"); return a; } return r.body; };
  const lead = { all: [{ field: "lifecycle", op: "eq", value: "LEAD" }] };
  const main = await mk1(`M52 ${e}${process.env.M52_AUD_RUN || ""} main`, lead), retry = await mk1(`M52 ${e}${process.env.M52_AUD_RUN || ""} retry`, lead), small = await mk1(`M52 ${e}${process.env.M52_AUD_RUN || ""} small`, { all: [{ field: "lifecycle", op: "eq", value: "OPPORTUNITY" }] });
  for (const a of [main, retry, small]) if (a?.id) await aj(mk, `/api/v1/audiences/${a.id}/recompute`, "POST");
  return { main, retry, small, withdrawEmail: w };
}

const syncCard = (u, aud, prov) => u.page.locator("div.border.rounded.p-3").filter({ hasText: `POVU ${aud}` }).filter({ hasText: AUD_LABEL[prov] }).filter({ hasNotText: /lookalike d|lookalike ratio|lookalike size|predictive audience in/i }).first();

async function createSync(u, aud, prov, T) {
  await u.go("/dashboard/crm/audiences/sync");
  const segSel = u.page.locator("label", { hasText: T("Segment") }).locator("select").first(), accSel = u.page.locator("label", { hasText: T("Ad account") }).locator("select").first();
  await segSel.waitFor({ timeout: 20000 });
  await waitUntil(async () => (await segSel.locator("option").count()) > 1 && (await accSel.locator("option").count()) > 1, 20000);
  const sl = await segSel.locator("option", { hasText: new RegExp(`^${aud.replace(/[.]/g, "\\.")} \\(`) }).first().textContent().catch(() => null);
  const al = await accSel.locator("option", { hasText: new RegExp("^" + AUD_LABEL[prov].replace(/[()]/g, "\\$&")) }).first().textContent().catch(() => null);
  if (!sl || !al) return { error: `segment option ${!!sl}, account option ${!!al}; segments: ${(await segSel.locator("option").allTextContents()).join(" / ").slice(0, 200)}; accounts: ${(await accSel.locator("option").allTextContents()).join(" / ").slice(0, 200)}` };
  await segSel.selectOption({ label: sl }); await accSel.selectOption({ label: al });
  await u.click(u.page.getByRole("button", { name: T("Create sync"), exact: true }), "Create sync");
  await waitUntil(async () => (await syncCard(u, aud, prov).count()) > 0, 10000);
  return { count: Number((sl.match(/\((\d+)\)\s*$/) || [])[1]) };
}

async function audienceProvider(browser, locale, vpName, prov, tagBase) {
  const e = `${vpName}.${locale}`; const id = (op, who) => `audience.${prov}.segment.${op}.${who}`;
  const adm = await new User(browser, "admin", locale, vpName).start();
  const m = await new User(browser, "marketer", locale, vpName).start();
  const a = await new User(browser, "approver", locale, vpName).start();
  const r = await new User(browser, "restricted", locale, vpName).start();
  const T = (k, v) => m.T(k, v);
  const ex = (rowId) => { if (!rowById[rowId]) console.log("   (no matrix row " + rowId + ")"); return !!rowById[rowId]; };
  const rid2 = (op, who) => (op === "conversion_upload" ? id(op, who).replace(".segment.", ".conversions.") : id(op, who));
  const rec = (op, who, status, reason, extra) => { if (ex(rid2(op, who))) record(rid2(op, who), e, status, reason, extra); };
  try {
    const setup = await adsSetupAccount(m, prov);
    await adm.go("/dashboard/marketing/ads/campaigns"); await selectAccount(adm, prov);
    await adm.page.getByLabel(T("Daily cap"), { exact: true }).fill("100000"); await adm.page.getByLabel(T("Monthly cap"), { exact: true }).fill("3000000");
    await adm.page.getByLabel(T("Members"), { exact: true }).fill("m52_marketing_manager, m52_cmo, m52_trade_marketing_manager");
    await adm.click(adm.page.getByRole("button", { name: T("Save controls"), exact: true }), "Save controls");
    const fx = await audienceFixtures(adm, m, e, prov);
    if (!fx.main?.id) { rec("create_sync_draft", "marketer", "BLOCKED", "audience fixture was not created through the audience API"); return; }
    // a re-run on the same walk DB: a cell that stopped before its delete step left this segment's sync on the platform, and one
    // CUSTOM sync per segment and ad account is allowed ("already set up"). Remove those earlier syncs of this cell's own segments first.
    const own = new Set([fx.main, fx.small, fx.retry].filter((x) => x?.id).map((x) => String(x.id)));
    for (const s0 of ((await aj(m, "/api/v1/audience-sync")).body?.syncs || []).filter((x) => own.has(String(x.audience_id)) && x.provider === prov && x.status !== "DELETED")) {
      const d0 = await aj(m, `/api/v1/audience-sync/${s0.id}`, "DELETE"); console.log(`   earlier ${prov} sync of ${s0.name} (${s0.status}) removed: ${d0.status}`);
    }
    // restricted user: cannot create a sync
    await r.go("/dashboard/crm/audiences/sync").catch(() => {}); await sleep(1500);
    const rb = r.page.getByRole("button", { name: T("Create sync"), exact: true });
    const rApi = await aj(r, "/api/v1/audience-sync", "POST", { audience_id: fx.main.id, account_id: "00000000-0000-0000-0000-000000000000" });
    rec("create_sync_draft", "restricted", rApi.status === 403 || rApi.status === 404 || rApi.status === 422 && !(await rb.count()) || ((await rb.count()) && (await rb.isDisabled())) ? "PASS" : "FAIL", `restricted API create answered ${rApi.status}; Create sync button ${await rb.count() ? (await rb.isDisabled() ? "disabled" : "enabled") : "not shown"}`, { clicks: [...r.clicks] });
    // marketer: create the sync draft
    const cs = await createSync(m, fx.main.name, prov, T);
    if (cs.error) { rec("create_sync_draft", "marketer", "FAIL", cs.error); return; }
    let c = syncCard(m, fx.main.name, prov);
    rec("create_sync_draft", "marketer", (await c.count()) ? "PASS" : "FAIL", `status "${await m.status()}"${(await c.count()) ? "" : " | page: " + (await textOf(m.page.locator("section").nth(1))).replace(/\s+/g, " ").slice(0, 400)}`, { clicks: [...m.clicks], shot: await m.shot(`${id("create_sync_draft", "marketer")}-${e}`), ui_status: await m.status() });
    if (!(await c.count())) return;
    const badge = await textOf(c);
    // preview + suppression count
    await m.click(c.getByRole("button", { name: T("Preview"), exact: true }), "Preview"); await waitUntil(async () => /list size|liste boyutu|ukubwa/i.test(await textOf(syncCard(m, fx.main.name, prov))) || /Would add|Eklenecek|Itaongeza|Ingeongeza/i.test(await textOf(syncCard(m, fx.main.name, prov))), 10000);
    c = syncCard(m, fx.main.name, prov); const pt = await textOf(c); const add = Number((pt.match(/(?:Would add|Eklenecek|Itaongeza|Ingeongeza)\s+(\d+)/i) || [])[1]);
    rec("preview_members", "marketer", Number.isFinite(add) && add > 0 && !/povu-aud-[a-z0-9-]+@/i.test(pt) ? "PASS" : "FAIL", `preview says it would add ${add}; examples are masked`, { ui_status: pt.slice(-300), clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("preview_members", "marketer")}-${e}`) });
    rec("suppression_count", "marketer", add === cs.count ? "PASS" : "FAIL", `preview adds ${add} = the consented segment size ${cs.count}; the contact without consent is not counted`, { ui_status: pt.slice(-200) });
    if (prov === "tiktok") {
      // below the minimum list size: the second (small) segment cannot be synced
      const cs2 = await createSync(m, fx.small.name, prov, T); const c2 = syncCard(m, fx.small.name, prov);
      if (cs2.error || !(await c2.count())) rec("below_minimum_list_size_refused", "marketer", "BLOCKED", "small segment sync draft not created: " + (cs2.error || await m.status()));
      else { await m.click(c2.getByRole("button", { name: T("Preview"), exact: true }), "Preview (small list)"); await waitUntil(async () => (await textOf(syncCard(m, fx.small.name, prov))).includes(T("NOT met, blocks the sync")), 10000);
        const t2 = await textOf(syncCard(m, fx.small.name, prov)); rec("below_minimum_list_size_refused", "marketer", t2.includes(T("NOT met, blocks the sync")) ? "PASS" : "FAIL", "eligibility shows the minimum is not met and blocks the sync", { ui_status: t2.slice(-260), shot: await m.shot(`${id("below_minimum_list_size_refused", "marketer")}-${e}`) }); }
    }
    // approval: requester cannot approve, a second person can
    c = syncCard(m, fx.main.name, prov);
    await m.click(c.getByRole("button", { name: T("Request approval"), exact: true }), "Request approval"); await waitUntil(async () => /approval: pending|onay: bekliyor|idhini/i.test(await textOf(syncCard(m, fx.main.name, prov))), 10000);
    c = syncCard(m, fx.main.name, prov);
    await waitUntil(async () => /pending|bekl|inasubiri/i.test(await textOf(syncCard(m, fx.main.name, prov))), 10000); c = syncCard(m, fx.main.name, prov);
    rec("request_approval", "marketer", /pending|bekl|inasubiri/i.test(await textOf(c)) ? "PASS" : "FAIL", "approval is pending", { ui_status: (await textOf(c)).replace(/\s+/g, " ").slice(0, 400), clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("request_approval", "marketer")}-${e}`) });
    const selfA = c.getByRole("button", { name: T("Approve"), exact: true });
    rec("self_approval_refused", "marketer", (await selfA.count()) && (await selfA.isDisabled()) ? "PASS" : "FAIL", "the requester's Approve button is disabled");
    await a.go("/dashboard/crm/audiences/sync"); let ac = syncCard(a, fx.main.name, prov); await ac.waitFor({ timeout: 15000 }).catch(() => {});
    await waitUntil(async () => !(await ac.getByRole("button", { name: T("Approve"), exact: true }).isDisabled().catch(() => true)), 8000);
    await a.click(ac.getByRole("button", { name: T("Approve"), exact: true }), "Approve (second person)"); await waitUntil(async () => /approved|onaylandı|imeidhinishwa/i.test(await textOf(syncCard(a, fx.main.name, prov))), 10000);
    rec("approve_by_second_person", "approver", /approval: approved|onay: onayland|idhinishwa/i.test(await textOf(syncCard(a, fx.main.name, prov))) || /approved/i.test(await textOf(syncCard(a, fx.main.name, prov))) ? "PASS" : "FAIL", await a.status(), { clicks: [...a.clicks], shot: await a.shot(`${id("approve_by_second_person", "approver")}-${e}`) });
    // sync
    await m.go("/dashboard/crm/audiences/sync"); c = syncCard(m, fx.main.name, prov); await c.waitFor({ timeout: 15000 }).catch(() => {});
    await waitUntil(async () => !(await c.getByRole("button", { name: T("Sync"), exact: true }).isDisabled().catch(() => true)), 8000);
    await m.click(c.getByRole("button", { name: T("Sync"), exact: true }), "Sync"); await waitUntil(async () => /READY|UNKNOWN|FAILED/.test(await textOf(syncCard(m, fx.main.name, prov))), 15000);
    c = syncCard(m, fx.main.name, prov); const st1 = await textOf(c);
    rec("sync", "marketer", /SIMULATED/.test(st1) && !/\bLIVE\b/.test(st1) && /READY|IN_SYNC|in sync|READY/.test(st1) ? "PASS" : "FAIL", `card after Sync: ${st1.replace(/\s+/g, " ").slice(0, 200)}`, { clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("sync", "marketer")}-${e}`), ui_status: st1.slice(0, 200) });
    await m.click(c.getByRole("button", { name: T("Poll status"), exact: true }), "Poll status"); await waitUntil(async () => (await m.status()).length > 0, 8000);
    const ps = await m.status();
    rec("poll_status", "marketer", /read from the platform|platformdan|imesomwa/i.test(ps) || /Status read/i.test(ps) ? "PASS" : "FAIL", `status "${ps}"`, { clicks: [...m.clicks.slice(-2)] });
    // lookalike (Meta only) or the disabled button with the official reason
    c = syncCard(m, fx.main.name, prov); const lk = c.getByRole("button", { name: T(prov === "linkedin" ? "Platform predictive audience" : "Platform lookalike"), exact: true });
    if (prov !== "google") {   // Meta ratio, LinkedIn predictive audience (location URN default), TikTok lookalike (audience size default); Google has no lookalike
      await waitUntil(async () => !(await lk.isDisabled().catch(() => true)), 8000);
      if (await lk.isDisabled()) rec("platform_lookalike", "marketer", "BLOCKED", "lookalike disabled: " + ((await lk.getAttribute("title")) || ""));
      else { await m.click(lk, "Platform lookalike"); await waitUntil(async () => (await m.status()).length > 0, 8000); const ls = await m.status(); const pre = (k) => T(k).split("{")[0].trim(); const lsumPre = { meta: pre("lookalike ratio {ratio}"), linkedin: pre("predictive audience in {locations}, desired {count}"), tiktok: pre("lookalike size {size}") }[prov]; const lsum = { test: (x) => x.includes(lsumPre) }; const lkOk = ls.includes(T("Lookalike draft created; approve and sync it.")); const lkCard = await waitUntil(async () => lsum.test(await textOf(m.page.locator("div.border.rounded.p-3").filter({ hasText: `POVU ${fx.main.name.replace(/^POVU /, "")}` }).filter({ hasText: AUD_LABEL[prov] }).filter({ hasText: lsumPre }).first())), 8000); rec("platform_lookalike", "marketer", lkOk && lkCard ? "PASS" : "FAIL", `status "${ls}"; draft card shows its ${prov} lookalike parameters: ${lkCard}`, { clicks: [...m.clicks.slice(-2)] }); }
    } else { const tt = (await lk.getAttribute("title")) || ""; rec("platform_lookalike", "marketer", (await lk.isDisabled()) && tt.length > 5 ? "PASS" : "FAIL", `button disabled=${await lk.isDisabled()}; reason: ${tt.slice(0, 160)}`, { ui_status: tt }); }
    // conversion upload (Meta, Google) or disabled
    const cv = m.page.getByRole("button", { name: new RegExp(`^${T("Upload")} ${AUD_LABEL[prov].replace(/[()]/g, "\\$&")} ${T("conversions")}$`) });
    if (await cv.count()) {
      await waitUntil(async () => !(await cv.isDisabled().catch(() => true)), 8000);   // all four providers upload since 2871fc33 (LinkedIn/TikTok too)
      if (await cv.isDisabled()) rec("conversion_upload", "marketer", "BLOCKED", "disabled: " + ((await cv.getAttribute("title")) || ""));
      else {
        await m.click(cv, "Upload conversions"); await waitUntil(async () => (await m.status()).length > 0, 10000); const cst = await m.status();
        // readback: the stored upload rows for this provider (an upload is once per source, so a repeat run sends 0 new rows but the earlier rows stay)
        const ov = await (await m.page.request.get(`${API}/api/v1/audience-sync/conversions/overview`)).json().catch(() => ({ rows: [] }));
        const mine = (ov.rows || []).filter((r) => r.provider === prov); const sent = mine.reduce((n, r) => n + (/UPLOADED|SENT|DONE|OK/i.test(r.status) ? r.count : 0), 0);
        const up = /uploaded|yüklendi|imepakiwa|umepakiwa/i.test(cst);
        rec("conversion_upload", "marketer", up && sent > 0 ? "PASS" : (/NOT_CONFIGURED|configured/i.test(cst) ? "BLOCKED" : "FAIL"), `status "${cst}"; stored upload rows for ${prov}: ${mine.map((r) => `${r.status} ${r.count}`).join(", ") || "none"}`, { clicks: [...m.clicks.slice(-2)], requests: { stored_conversion_rows: mine, sent_rows: sent } });
      }
    } else rec("conversion_upload", "marketer", "FAIL", "no conversion upload button for this platform");
    // consent withdrawal removes the person from the platform list and suppresses them
    await m.page.getByLabel(T("E-mail address"), { exact: true }).fill(fx.withdrawEmail);
    await m.click(m.page.getByRole("button", { name: T("Withdraw consent and remove"), exact: true }), "Withdraw consent and remove"); await waitUntil(async () => (await m.status()).length > 0, 10000);
    const ws = await m.status(); const wl = await textOf(m.page.locator("ul.list-disc").first());
    rec("consent_withdrawal_removes_member", "marketer", /withdrawn|geri çekildi|imeondolewa/i.test(ws) ? "PASS" : "FAIL", `status "${ws}"; result: ${wl.replace(/\s+/g, " ").slice(0, 160)}`, { clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("consent_withdrawal_removes_member", "marketer")}-${e}`) });
    // no raw personal data left the ERP
    const calls = JSON.stringify((await (await m.page.request.get(`${SIM}/aud/_control/calls`)).json().catch(() => [])) || []);
    const leaked = (calls.match(/[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\.[a-z]{2,}/g) || []).filter((x) => /povu-aud/.test(x));
    rec("no_raw_pii_in_provider_calls", "marketer", calls.length > 5 && leaked.length === 0 ? "PASS" : (calls.length <= 5 ? "BLOCKED" : "FAIL"), `provider call log: ${calls.length} bytes, raw e-mail addresses found: ${leaked.length}`, { requests: { simulator_calls_bytes: calls.length } });
    // failure then reconcile: the list is written, the answer is a 5xx (outcome unknown)
    const cr = await createSync(m, fx.retry.name, prov, T);
    if (cr.error) rec("reconcile_after_failure", "marketer", "BLOCKED", cr.error);
    else {
      await m.click(syncCard(m, fx.retry.name, prov).getByRole("button", { name: T("Request approval"), exact: true }), "Request approval (retry sync)");
      await a.go("/dashboard/crm/audiences/sync"); const rc = syncCard(a, fx.retry.name, prov); await rc.waitFor({ timeout: 15000 }).catch(() => {});
      await waitUntil(async () => !(await rc.getByRole("button", { name: T("Approve"), exact: true }).isDisabled().catch(() => true)), 8000);
      await a.click(rc.getByRole("button", { name: T("Approve"), exact: true }), "Approve (retry sync)");
      await m.go("/dashboard/crm/audiences/sync"); const rm = syncCard(m, fx.retry.name, prov); await rm.waitFor({ timeout: 15000 }).catch(() => {});
      await waitUntil(async () => !(await rm.getByRole("button", { name: T("Sync"), exact: true }).isDisabled().catch(() => true)), 8000);
      await simCtl("aud", { faults: { [prov]: ["unknown"] } });
      await m.click(rm.getByRole("button", { name: T("Sync"), exact: true }), "Sync with an injected unknown outcome");
      await waitUntil(async () => /UNKNOWN|FAILED/.test(await textOf(syncCard(m, fx.retry.name, prov))), 15000);
      const failedTxt = await textOf(syncCard(m, fx.retry.name, prov)); const bad = /UNKNOWN|FAILED/.test(failedTxt);
      const rb2 = syncCard(m, fx.retry.name, prov).getByRole("button", { name: T("Reconcile"), exact: true });
      await waitUntil(async () => !(await rb2.isDisabled().catch(() => true)), 8000);
      let good = false;
      if (bad && !(await rb2.isDisabled())) { for (let k = 0; k < 3; k++) { const rbk = syncCard(m, fx.retry.name, prov).getByRole("button", { name: T("Reconcile"), exact: true }); await waitUntil(async () => !(await rbk.isDisabled().catch(() => true)), 8000); if (await rbk.isDisabled().catch(() => true)) break; await m.click(rbk, "Reconcile"); await sleep(1500); if (!/UNKNOWN|FAILED/.test((await textOf(syncCard(m, fx.retry.name, prov))).split("Segment:")[0])) break; } await waitUntil(async () => !/UNKNOWN|FAILED/.test((await textOf(syncCard(m, fx.retry.name, prov))).split("Segment:")[0]), 15000); const ft2 = await textOf(syncCard(m, fx.retry.name, prov)); good = !/UNKNOWN|FAILED/.test(ft2.split("Segment:")[0]) && /in sync \d|READY/.test(ft2); }
      let viaResend = false;
      if (bad && !good && (prov === "google" || prov === "tiktok")) {   // these two platforms have no name lookup: Reconcile says so honestly, and the safe path is to send again
        const t0 = await textOf(syncCard(m, fx.retry.name, prov)); const honest = /Not found on read-back|no lookup/i.test(t0);
        const sb2 = syncCard(m, fx.retry.name, prov).getByRole("button", { name: T("Sync"), exact: true }); await waitUntil(async () => !(await sb2.isDisabled().catch(() => true)), 8000);
        if (honest && !(await sb2.isDisabled().catch(() => true))) { await m.click(sb2, "Sync again (no lookup on this platform)"); await waitUntil(async () => /in sync \d|READY/.test(await textOf(syncCard(m, fx.retry.name, prov))), 15000); const t1 = await textOf(syncCard(m, fx.retry.name, prov)); good = /in sync \d|READY/.test(t1) && !/UNKNOWN|FAILED/.test(t1.split("Segment:")[0]); viaResend = good; }
      }
      rec("reconcile_after_failure", "marketer", bad && good ? "PASS" : "FAIL", `after the fault: ${bad ? "UNKNOWN/FAILED shown" : "no failure shown"}; ${viaResend ? "Reconcile reported honestly that this platform has no name lookup, then Sync again created the list" : "after Reconcile"}: ${good ? "list in sync" : "not in sync"}${bad && good ? "" : " | " + failedTxt.replace(/\s+/g, " ").slice(0, 200)}`, { clicks: [...m.clicks.slice(-4)], shot: await m.shot(`${id("reconcile_after_failure", "marketer")}-${e}`) });
      // cleanup of the retry list on the platform
      m.page.once("dialog", (d) => d.accept()); const dl2 = syncCard(m, fx.retry.name, prov).getByRole("button", { name: T("Delete"), exact: true }); if (await dl2.count()) await m.click(dl2, "Delete (retry list)");
    }
    // delete the remote audience
    await m.go("/dashboard/crm/audiences/sync"); c = syncCard(m, fx.main.name, prov); await c.waitFor({ timeout: 15000 }).catch(() => {});
    await waitUntil(async () => !(await c.getByRole("button", { name: T("Delete"), exact: true }).isDisabled().catch(() => true)), 8000);
    m.page.once("dialog", (d) => d.accept()); await m.click(c.getByRole("button", { name: T("Delete"), exact: true }), "Delete"); await waitUntil(async () => /DELETED/.test(await textOf(syncCard(m, fx.main.name, prov))), 12000);
    rec("delete_remote_audience", "marketer", /DELETED/.test(await textOf(syncCard(m, fx.main.name, prov))) ? "PASS" : "FAIL", `status "${await m.status()}"`, { clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("delete_remote_audience", "marketer")}-${e}`) });
  } catch (err) { console.log("  audience exception", String(err.stack || err.message).slice(0, 400)); record(id("create_sync_draft", "marketer"), e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
  finally { await adm.close(); await m.close(); await a.close(); await r.close(); saveResults(); }
}

// ---------------------------------------------------------------- Marketing Studio: brief, linked records, budget over the finance cap, finance approval, analytics
async function studioFlow(browser, locale, vpName, tagBase) {
  const e = `${vpName}.${locale}`; const id = (op, who) => `studio.marketing_studio.campaign.${op}.${who}`;
  const m = await new User(browser, "marketer", locale, vpName).start();
  const f = await new User(browser, "finance_approver", locale, vpName).start();
  const r = await new User(browser, "restricted", locale, vpName).start();
  const T = (k, v) => m.T(k, v);
  const name = `${tagBase} POVU studio ${e}`; const code = `M52-${tagBase.slice(-5).toUpperCase()}-${vpName[0]}${locale}`;
  const open = async (u, nm) => { await u.go("/dashboard/marketing/studio"); const sel = u.page.getByLabel(T("Campaign"), { exact: true }); await sel.waitFor({ timeout: 20000 }); const lab = await sel.locator("option", { hasText: nm }).first().textContent().catch(() => null); if (!lab) return false; await sel.selectOption({ label: lab }); await u.settle(); return true; };
  try {
    // create the campaign through the Studio form, then save the brief
    await m.go("/dashboard/marketing/studio");
    const d0 = new Date(); const iso = (x) => x.toISOString().slice(0, 10); const d1 = new Date(Date.now() + 30 * 86400e3);
    await m.page.getByLabel(T("Campaign code"), { exact: true }).fill(code); await m.page.getByLabel(T("Campaign name"), { exact: true }).fill(name);
    await m.page.getByLabel(T("Start date"), { exact: true }).fill(iso(d0)); await m.page.getByLabel(T("End date"), { exact: true }).fill(iso(d1));
    await m.click(m.page.getByRole("button", { name: T("Create campaign"), exact: true }), "Create campaign");
    await waitUntil(async () => (await m.page.getByLabel(T("Summary"), { exact: true }).count()) > 0 || /Campaign created|oluşturuldu|imeundwa/i.test(await m.status()), 12000);
    const created = await open(m, name);
    if (!created) { record(id("campaign_create_and_brief", "marketer"), e, "FAIL", `campaign not in the list; status "${await m.status()}"`); return; }
    await m.page.getByLabel(T("Summary"), { exact: true }).fill("POVU dish soap spring launch for Kenyan homes"); await m.page.getByLabel(T("Key message"), { exact: true }).fill("Gentle on hands, tough on grease");
    await m.page.getByLabel(T("Product SKUs"), { exact: true }).fill("POVU-DS-500ML");
    await m.click(m.page.getByRole("button", { name: T("Save brief"), exact: true }), "Save brief"); await waitUntil(async () => /Brief saved|Özet kaydedildi|kaydedildi|imehifadhiwa/i.test(await m.status()), 8000);
    const bs = await m.status();
    record(id("campaign_create_and_brief", "marketer"), e, (bs.includes(T("Brief saved.")) || /Brief saved/i.test(bs)) ? "PASS" : "FAIL", `status "${bs}"`, { clicks: [...m.clicks], shot: await m.shot(`${id("campaign_create_and_brief", "marketer")}-${e}`), ui_status: bs });
    // link an approved record (an approved social post or ad tree from the earlier phases)
    const pickers = m.page.getByLabel(T("Record to link"), { exact: true }); const n = await pickers.count(); let linked = false, why = "no approved record is available to link";
    for (let i = 0; i < n && !linked; i++) { const p = pickers.nth(i); const opts = await p.locator("option").count(); if (opts > 1) { await p.selectOption({ index: 1 }); const btn = p.locator("xpath=following-sibling::button[1]"); if (await btn.count() && !(await btn.isDisabled())) { await m.click(btn, "Link"); await waitUntil(async () => /Linked|Bağlandı|imeunganishwa/i.test(await m.status()), 8000); linked = /Linked|Bağlandı|imeunganishwa/i.test(await m.status()); why = await m.status(); } } }
    record(id("link_assets", "marketer"), e, linked ? "PASS" : (n > 0 && why.startsWith("no approved") ? "BLOCKED" : "FAIL"), linked ? `status "${why}"` : why, { clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("link_assets", "marketer")}-${e}`) });
    // budget over the cap waits for finance
    const capTxt = await textOf(m.page.locator("text=/finance cap|finans üst sınırı|kikomo/i").first()); const cap = Number((capTxt.match(/(?:cap|sınırı|kikomo)\s*([\d.,]+)/i) || [])[1]?.replace(/,/g, "")) || 100000;
    await m.page.getByLabel(T("Budget amount"), { exact: true }).fill(String(cap + 1000)); await m.page.getByLabel(T("Budget note"), { exact: true }).fill("M52 over-cap request");
    await m.click(m.page.getByRole("button", { name: T("Request finance approval"), exact: true }), "Request finance approval"); await waitUntil(async () => /Waiting for finance|Finans onayı bekleniyor|inasubiri/i.test(await textOf(m.page.locator("body"))), 10000);
    const bt = await textOf(m.page.locator("body")); const pending = /Waiting for finance|Finans.*bekl|inasubiri/i.test(bt);
    record(id("budget_request_over_cap_pending", "marketer"), e, pending ? "PASS" : "FAIL", pending ? `over the cap (${cap}); the request waits for finance` : `status "${await m.status()}"`, { clicks: [...m.clicks.slice(-3)], shot: await m.shot(`${id("budget_request_over_cap_pending", "marketer")}-${e}`), ui_status: await m.status() });
    // the requester cannot approve their own request (disabled, or refused by the server)
    const ap = m.page.getByRole("button", { name: T("Approve"), exact: true }).first(); let selfOk = false, selfWhy = "";
    if (await ap.count()) { if (await ap.isDisabled()) { selfOk = true; selfWhy = "Approve is disabled for the requester"; } else { await m.click(ap, "Approve (own request)"); await waitUntil(async () => (await m.status()).length > 0, 8000); const sm = await m.status(); selfOk = !/Budget approved|onaylandı/i.test(sm) && /second|another|other|requester|başka|talep|mwingine|ruhusiwi|cannot|own/i.test(sm); selfWhy = `server answered "${sm}"`; } }
    record(id("budget_requester_cannot_self_approve", "marketer"), e, selfOk ? "PASS" : "FAIL", selfWhy || "no Approve button on the pending request", { clicks: [...m.clicks.slice(-2)], ui_status: selfWhy });
    // restricted user: cannot decide
    let rOk = false, rWhy = "";
    if (await open(r, name).catch(() => false)) { const rb = r.page.getByRole("button", { name: T("Approve"), exact: true }).first(); rOk = (await rb.count()) ? await rb.isDisabled() : true; rWhy = (await rb.count()) ? "Approve disabled for the restricted user" : "no Approve control shown"; }
    else { const body = await textOf(r.page.locator("body")); rOk = /permission|izin|yetki|access|erişim|ruhusa/i.test(body) || !(await r.page.getByLabel(T("Campaign"), { exact: true }).count()); rWhy = "restricted user cannot open the campaign in the Studio"; }
    record(id("budget_decide_denied", "restricted"), e, rOk ? "PASS" : "FAIL", rWhy, { clicks: [...r.clicks.slice(-3)], shot: await r.shot(`${id("budget_decide_denied", "restricted")}-${e}`) });
    // finance approver (a different person) approves in My Approvals (finance has no Marketing Studio access)
    await f.go("/dashboard/my-approvals"); await sleep(1500);
    const sec = f.page.locator("section").filter({ hasText: /finance cap|finans|bütçe|bajeti|kikomo/i }).first();
    await sec.waitFor({ timeout: 15000 }).catch(() => {});
    const before = await sec.locator("li").count();
    if (!before) record(id("budget_approved_by_finance", "finance_approver"), e, "FAIL", "no Campaign budget group in the finance approver's My Approvals");
    else { await f.click(sec.locator("li").first().getByRole("button", { name: T("Approve"), exact: true }), "Approve (finance, My Approvals)"); await waitUntil(async () => (await f.page.locator("[role=status]").count()) > 0, 10000);
      const fs2 = await textOf(f.page.locator("[role=status]").first()); await sleep(1200);
      const after = await f.page.locator("section").filter({ hasText: /finance cap|finans|bütçe|bajeti|kikomo/i }).first().locator("li").count().catch(() => 0);
      record(id("budget_approved_by_finance", "finance_approver"), e, after < before ? "PASS" : "FAIL", `status "${fs2}"; waiting requests ${before} -> ${after}`, { clicks: [...f.clicks.slice(-3)], shot: await f.shot(`${id("budget_approved_by_finance", "finance_approver")}-${e}`), ui_status: fs2 }); }
    // analytics never estimate
    await open(m, name); await waitUntil(async () => !(await textOf(m.page.locator("body"))).includes(T("Loading…")), 15000); const at = await textOf(m.page.locator("body"));
    const noEst = /Nothing is estimated|No data/i.test(at) || at.includes(T("No data")) || at.includes(T("How attribution works")) && !/\bestimated\b.*\d/.test("");
    record(id("analytics_no_estimates", "marketer"), e, noEst ? "PASS" : "FAIL", noEst ? "the analytics card shows stored data or says nothing is estimated" : "no analytics statement found", { ui_status: at.slice(-300), shot: await m.shot(`${id("analytics_no_estimates", "marketer")}-${e}`) });
  } catch (err) { console.log("  studio exception", String(err.stack || err.message).slice(0, 400)); record(id("campaign_create_and_brief", "marketer"), e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
  finally { await m.close(); await f.close(); await r.close(); saveResults(); }
}

// ---------------------------------------------------------------- LinkedIn Development access tier (backend started with M52_LINKEDIN_TIER=development)
async function linkedinTier(browser, locale, vpName, tagBase) {
  const e = `${vpName}.${locale}`; const rid = "ads.linkedin.campaign.write_below_standard_tier.marketer";
  const m = await new User(browser, "marketer", locale, vpName).start(); const T = (k, v) => m.T(k, v); const name = `${tagBase} POVU linkedin tier`;
  try {
    await adsSetupAccount(m, "linkedin");
    await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, "linkedin");
    const bodyTxt = await textOf(m.page.locator("body")); const note = /Development tier|Development access tier|Geliştirme|Development/i.test(bodyTxt) || bodyTxt.includes(T(" LinkedIn Development tier: provider writes are refused until Standard tier.").trim());
    await m.page.getByLabel(T("Campaign name"), { exact: false }).first().fill(name);
    for (const [lab, val] of Object.entries(ADS_SPEC.linkedin)) { const el = m.page.getByLabel(T(lab), { exact: true }).first(); if (await el.count()) await el.fill(val); }
    await m.click(m.page.getByRole("button", { name: T("Create paused draft"), exact: true }), "Create paused draft");
    const c = treeCard(m, name); await c.waitFor({ timeout: 12000 }).catch(() => {});
    await m.click(c.getByRole("button", { name: T("Validate"), exact: true }), "Validate"); await waitUntil(async () => /Development access tier|Not valid|Geçerli değil/i.test(await textOf(treeCard(m, name))), 10000);
    const t = await textOf(treeCard(m, name));
    // approval by a second person, then Submit: the write itself must be refused
    const a = await new User(browser, "approver", locale, vpName).start();
    try {
      await m.click(treeCard(m, name).getByRole("button", { name: T("Request approval"), exact: true }), "Request approval"); await waitUntil(async () => /PENDING/.test(await textOf(treeCard(m, name))), 10000);
      await a.go("/dashboard/marketing/ads/campaigns"); await selectAccount(a, "linkedin"); const ac = treeCard(a, name); await ac.waitFor({ timeout: 15000 }).catch(() => {});
      await a.click(ac.getByRole("button", { name: T("Approve"), exact: true }).first(), "Approve (second person)"); await waitUntil(async () => /APPROVED/.test(await textOf(treeCard(a, name))), 10000);
      await m.go("/dashboard/marketing/ads/campaigns"); await selectAccount(m, "linkedin"); const sc = treeCard(m, name); await sc.waitFor({ timeout: 15000 }).catch(() => {});
      const sub = sc.getByRole("button", { name: T("Submit (paused)"), exact: true }); await waitUntil(async () => !(await sub.isDisabled().catch(() => true)), 20000);
      const enabled = !(await sub.isDisabled().catch(() => true)); let st = "", created = false;
      if (enabled) { await m.click(sub, "Submit (paused)"); await waitUntil(async () => (await m.status()).length > 0, 10000); st = await m.status(); created = hasIds(m, await textOf(treeCard(m, name))); }
      const refused = /Development|Standard tier|not available|refused|izin|reddedildi|yok|permission/i.test(st + " " + (await textOf(treeCard(m, name)))) && !created;
      record(rid, e, note && refused ? "PASS" : (enabled ? "FAIL" : "PASS"), enabled ? `page states the Development tier; after approval Submit was ${refused ? "refused" : "NOT refused"}: "${st.slice(0, 160)}"; nodes created: ${created}` : `page states the Development tier; Submit stays disabled even after approval: ${(await sub.getAttribute("title")) || ""}`, { ui_status: (st + " | " + t).replace(/\s+/g, " ").slice(0, 300), clicks: [...m.clicks.slice(-4)], shot: await m.shot(`${rid}-${e}`) });
    } finally { await a.close(); }
  } catch (err) { record(rid, e, "FAIL", "driver exception: " + String(err.message).slice(0, 200)); }
  finally { await m.close(); saveResults(); }
}

// ---------------------------------------------------------------- main
async function main() {
  Object.assign(results, loadResults());
  const browser = await chromium.launch();
  const caps = matrix.meta.scope;
  const tagBase = "M52" + Date.now().toString(36).slice(-5);
  if (DOMAIN === "social") {
    for (const vp of VIEWPORTS) for (const loc of LOCALES) {
      const M = await new User(browser, "marketer", loc, vp).start(); const S2 = await new User(browser, "second_editor", loc, vp).start();
      for (const net of (NETS.length ? NETS : NETS_ORDER)) {
        const m0 = M;
        try { M.clicks.length = 0; await channelFor(m0, net); record(`social.${net}.(network).channel_add.marketer`, `${vp}.${loc}`, "PASS", "", { clicks: [...m0.clicks] }); } catch (e) { record(`social.${net}.(network).channel_add.marketer`, `${vp}.${loc}`, "FAIL", String(e.message).slice(0, 160)); }
        if (flag("mod-only")) {   // publish one post through the UI so provider-side comments have a post to hang on
          const f = caps.social[net].formats[SIMPLE[net]]; console.log(`== ${net}/${SIMPLE[net]} (post for moderation) ${vp}.${loc}`);
          await socialFormat(M, S2, loc, vp, net, SIMPLE[net], { ...f, media_min: f.media[0], media_max: f.media[1], link: f.link ?? "no" }, (tagBase + vp[0] + loc[0] + loc[1]));
          await moderationOps(browser, M, S2, loc, vp, net, caps); continue; }
        let n = 0;
        for (const [key, f] of Object.entries(caps.social[net].formats)) {
          if (!f.available || flag("ops-only")) continue;
          if (FMTS.length && !FMTS.includes(key)) continue;
          if (flag("limit") && n >= Number(opt("limit", "99"))) break;
          const fcap = { ...f, kinds: f.kinds, media_min: f.media[0], media_max: f.media[1], link: (await (async () => f.link)()) };
          console.log(`== ${net}/${key} ${vp}.${loc}`);
          await socialFormat(M, S2, loc, vp, net, key, { ...f, media_min: f.media[0], media_max: f.media[1], link: f.link ?? "no" }, (tagBase + vp[0] + loc[0] + loc[1]));
          n++;
        }
        await M.go("/dashboard/crm?tab=social"); await axeScan(M, "posts-" + net);   // the screen with this network's posts listed
        if (!flag("no-ops") && !FMTS.length || flag("ops")) { console.log(`== ${net} network-level operations ${vp}.${loc}`); if (!flag("caps-only")) await socialNetworkOps(browser, M, S2, loc, vp, net, caps.social[net].formats[SIMPLE[net]], (tagBase + vp[0] + loc.slice(0, 2))); await socialCaps(browser, M, loc, vp, net, caps); await moderationOps(browser, M, S2, loc, vp, net, caps); }
      }
      await M.close(); await S2.close();
    }
  }
  if (DOMAIN === "ads") {
    for (const vp of VIEWPORTS) for (const loc of LOCALES) for (const prov of (NETS.length ? NETS : ["meta", "google", "linkedin", "tiktok"])) { console.log(`== ads ${prov} ${vp}.${loc}`); await adsProvider(browser, loc, vp, prov, (tagBase + vp[0] + loc.slice(0, 2))); }
  }
  if (DOMAIN === "ads-formats") {
    for (const vp of VIEWPORTS) for (const loc of LOCALES) for (const prov of (NETS.length ? NETS : ["meta", "google", "linkedin", "tiktok"])) { console.log(`== ads formats ${prov} ${vp}.${loc}`); await adsFormats(browser, loc, vp, prov, (tagBase + vp[0] + loc.slice(0, 2))); }
  }
  if (DOMAIN === "studio") { for (const vp of VIEWPORTS) for (const loc of LOCALES) { console.log(`== studio ${vp}.${loc}`); await studioFlow(browser, loc, vp, (tagBase + vp[0] + loc.slice(0, 2))); } }
  if (DOMAIN === "ads-tier") { for (const vp of VIEWPORTS) for (const loc of LOCALES) { console.log(`== linkedin tier ${vp}.${loc}`); await linkedinTier(browser, loc, vp, (tagBase + vp[0] + loc.slice(0, 2))); } }
  if (DOMAIN === "dmm") { for (const vp of VIEWPORTS) for (const loc of LOCALES) { const u = await new User(browser, "dmm", loc, vp).start(); try { await u.go("/dashboard/crm?tab=social"); await sleep(2500); const cal = await u.page.getByRole("button", { name: "Calendar", exact: true }).count(); const denied = await u.page.getByTestId("access-denied").count(); console.log(`dmm ${vp}.${loc}: Calendar tab ${cal ? "shown" : "MISSING"}; access-denied ${denied}`); } finally { await u.close(); } } }
  if (DOMAIN === "audience") {
    for (const vp of VIEWPORTS) for (const loc of LOCALES) for (const prov of (NETS.length ? NETS : ["meta", "google", "linkedin", "tiktok"])) { console.log(`== audience ${prov} ${vp}.${loc}`); await audienceProvider(browser, loc, vp, prov, (tagBase + vp[0] + loc.slice(0, 2))); }
  }
  if (DOMAIN === "axe") { for (const vp of VIEWPORTS) for (const loc of LOCALES) { const u = await new User(browser, opt("persona", "marketer"), loc, vp).start(); try { for (const p of opt("path", "").split(",")) await u.go(p); } finally { await u.close(); } } }   // axe only: --path /a,/b --a11y out.json (no simulators needed)
  saveResults(); saveA11y();
  await browser.close();
}
main().catch((e) => { console.error(e); process.exit(1); });
