// Field screens on a slow mobile network (Kenya deployment plan P-3, owner 2026-12-13): a rep signs in on a phone and works one stop
// (route, check-in, order with the price list, collection tab), once per network profile, cold (first visit, nothing cached) and
// warm (the app opened again later). Each screen is timed from the action to the text the rep needs, and its bytes are counted
// from the browser's own network events (encoded = what crossed the air). Throttling is Chromium's network emulation (CDP),
// which applies latency and bandwidth per request: it is a model of a mobile link, not a radio. Synthetic POVU data only,
// against the local walk stack (never the dev stack).
// M52_SLOWNET_LOCALE=sw|tr runs it in that language (the phone's saved choice): the labels are looked up in staff_ui.json, so a
// screen that stayed English (its language file not loaded) fails the run.
//   E2E_BASE_URL=http://localhost:3252 E2E_API_URL=http://localhost:8262 M52_PERSONA_PASSWORD=... node e2e/m52-field-slownet.mjs <out-dir> [profile,...]
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const BASE = (process.env.E2E_BASE_URL || "http://localhost:3252").replace(/\/$/, "");
const PASSWORD = process.env.M52_PERSONA_PASSWORD || "";
const OUT = process.argv[2] || "field-slownet-out";
const STOP = "POVU Demo Customer Buyer";
const LOCALE = process.env.M52_SLOWNET_LOCALE || "en";
const CAT = LOCALE === "en" ? {} : JSON.parse(fs.readFileSync(new URL("../src/lib/i18n/messages/staff_ui.json", import.meta.url), "utf8"))[LOCALE];
const T = (en) => CAT[en] || en;                                                        // exact label in the run's language
const RX = (en) => new RegExp("^" + T(en).split(/\{\w+\}/).map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(".+"));   // label with {placeholders}
const STEP_MS = 90000;   // a step that takes longer than this fails: the rep would have given up
// throughput in bytes/s; latency = added round-trip ms. Sources: Chrome DevTools presets (Fast 3G, Slow 4G) and WebPageTest "2G".
const PROFILES = {
  "4g": { label: "4G (Slow 4G preset: 9 Mbit/s down, 170 ms RTT)", latency: 170, down: 9000 * 1024 / 8, up: 9000 * 1024 / 8 },
  "3g": { label: "3G (Fast 3G preset: 1.6 Mbit/s down, 750 kbit/s up, 562 ms RTT)", latency: 562.5, down: 1.6 * 1024 * 1024 / 8, up: 750 * 1024 / 8 },
  "2g": { label: "weak 2G / EDGE (WebPageTest 2G: 280 kbit/s down, 256 kbit/s up, 800 ms RTT)", latency: 800, down: 280 * 1024 / 8, up: 256 * 1024 / 8 },
};
// a guide for reading the table, not a product budget: a screen above it is listed as slow so it can be looked at
const GUIDE_MS = { "4g": 3000, "3g": 8000, "2g": 20000 };
const want = (process.argv[3] || "4g,3g,2g").split(",").filter((p) => PROFILES[p]);
fs.mkdirSync(OUT, { recursive: true });
const log = [];
const L = (s) => { const line = `${new Date().toISOString()} ${s}`; log.push(line); console.log(line); };
const fail = (m) => { throw new Error(m); };

async function waitText(page, rx, ms = STEP_MS) {
  const t0 = Date.now();
  for (;;) {
    const t = await page.evaluate(() => document.body.innerText).catch(() => "");
    const m = t.match(rx); if (m) return m;
    if (Date.now() - t0 > ms) fail(`text ${rx} not shown within ${ms} ms; page says: ${t.slice(0, 200).replace(/\s+/g, " ")}`);
    await page.waitForTimeout(150);
  }
}

/** counts requests and encoded bytes per screen from CDP network events of one page */
async function meter(page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  const m = { reqs: 0, bytes: 0, api: 0, apiBytes: 0, cached: 0, failed: 0, urls: new Map() };
  cdp.on("Network.requestWillBeSent", (e) => { m.reqs++; m.urls.set(e.requestId, e.request.url); });
  cdp.on("Network.requestServedFromCache", () => { m.cached++; });
  cdp.on("Network.loadingFinished", (e) => { m.bytes += e.encodedDataLength; if (/\/api\/v1\//.test(m.urls.get(e.requestId) || "")) { m.api++; m.apiBytes += e.encodedDataLength; } });
  cdp.on("Network.loadingFailed", (e) => { if (!e.canceled) m.failed++; });
  return {
    cdp,
    reset: () => { m.reqs = 0; m.bytes = 0; m.api = 0; m.apiBytes = 0; m.cached = 0; m.failed = 0; },
    read: () => ({ requests: m.reqs, kb: +(m.bytes / 1024).toFixed(1), api_requests: m.api, api_kb: +(m.apiBytes / 1024).toFixed(1), from_cache: m.cached, failed: m.failed }),
  };
}

async function runProfile(browser, key) {
  const prof = PROFILES[key]; const rows = [];
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
    permissions: ["geolocation"], geolocation: { latitude: -1.286389, longitude: 36.817223 }, serviceWorkers: "allow" });
  await ctx.addInitScript((l) => { try { localStorage.setItem("povu.lang", l); } catch { /* ignore */ } }, LOCALE);
  const page = await ctx.newPage();
  const mt = await meter(page);
  await mt.cdp.send("Network.emulateNetworkConditions", { offline: false, latency: prof.latency, downloadThroughput: prof.down, uploadThroughput: prof.up });
  const posts = [];
  page.on("response", (r) => { if (r.request().method() === "POST" && /\/api\/v1\/field\/(visits|orders)/.test(r.url())) posts.push({ url: r.url().replace(/^https?:\/\/[^/]+/, "").split("?")[0], status: r.status() }); });
  const step = async (name, cache, fn) => {
    mt.reset(); const t0 = Date.now();
    await fn();
    const ms = Date.now() - t0; const r = { profile: key, locale: LOCALE, step: name, cache, ms, ...mt.read(), over_guide: ms > GUIDE_MS[key] };
    rows.push(r); L(`${LOCALE} ${key} ${cache} ${name}: ${ms} ms, ${r.requests} requests, ${r.kb} KB (API ${r.api_requests} / ${r.api_kb} KB)`);
    await page.screenshot({ path: path.join(OUT, `${LOCALE}-${key}-${cache}-${name.replace(/[^a-z0-9]+/gi, "-")}.jpg`), type: "jpeg", quality: 45 });
  };
  try {
    let usable = null;
    await step("sign-in page", "cold", async () => {   // done = every file loaded (in sw/tr that includes the language file); usable_ms = the button reacts (React attached)
      const t0 = Date.now();
      await page.goto(`${BASE}/login`, { waitUntil: "commit", timeout: STEP_MS });
      await page.waitForFunction(() => { const b = document.querySelector("[data-testid=login-submit]"); return !!b && Object.keys(b).some((k) => k.startsWith("__reactProps")); }, null, { timeout: STEP_MS, polling: 100 });
      usable = Date.now() - t0;
      await page.waitForLoadState("networkidle", { timeout: STEP_MS });
    });
    rows[rows.length - 1].usable_ms = usable; L(`${LOCALE} ${key} sign-in button usable after ${usable} ms`);
    await step("sign in to dashboard", "cold", async () => {
      await page.getByTestId("login-username").fill("m52_field_rep_foot");
      await page.getByTestId("login-password").fill(PASSWORD);
      await page.getByTestId("login-submit").click();
      await page.waitForURL(/\/dashboard/, { timeout: STEP_MS });
      await page.waitForLoadState("load", { timeout: STEP_MS });
    });
    await step("route (field page)", "cold", async () => { await page.goto(`${BASE}/dashboard/field`, { waitUntil: "load", timeout: STEP_MS }); await waitText(page, new RegExp(STOP)); });
    await page.evaluate(() => navigator.serviceWorker?.ready);
    await page.waitForTimeout(3000);   // let the stop prefetch start, as a rep would read the route first
    await step("open stop + check-in tab", "cold", async () => {
      await page.getByRole("button", { name: new RegExp(STOP) }).click();
      await page.getByRole("tab", { name: T("Check in"), exact: true }).click();
      await page.getByLabel(T("Visit result")).waitFor({ timeout: STEP_MS });
    });
    await step("save visit", "cold", async () => {
      await page.getByLabel(T("Visit result")).selectOption({ index: 1 });
      await page.getByRole("button", { name: T("Save visit") }).click();
      for (const t0 = Date.now(); !posts.some((p) => p.url.endsWith("/visits")); await page.waitForTimeout(150)) if (Date.now() - t0 > STEP_MS) fail("visit not sent");
    });
    await step("order tab with price list", "cold", async () => {
      await page.getByRole("tab", { name: T("Order"), exact: true }).click();
      await page.getByLabel(RX("Quantity of {name}")).first().waitFor({ timeout: STEP_MS });
    });
    await step("send order", "cold", async () => {
      await page.getByLabel(RX("Quantity of {name}")).first().fill("2");
      await page.getByRole("button", { name: RX("Send order · {kes}") }).click();
      for (const t0 = Date.now(); !posts.some((p) => p.url.endsWith("/orders")); await page.waitForTimeout(150)) if (Date.now() - t0 > STEP_MS) fail("order not sent");
    });
    await step("collection tab with open invoices", "cold", async () => {
      await page.getByRole("tab", { name: T("Collect"), exact: true }).click();
      await page.getByLabel(T("Invoice"), { exact: true }).waitFor({ timeout: STEP_MS });
    });
    // warm: the rep opens the app again later in the day (service worker and HTTP cache kept, session kept)
    await step("route (field page)", "warm", async () => { await page.goto(`${BASE}/dashboard/field`, { waitUntil: "load", timeout: STEP_MS }); await waitText(page, new RegExp(STOP)); });
    await step("open stop + order tab", "warm", async () => {
      await page.getByRole("button", { name: new RegExp(STOP) }).click();
      await page.getByRole("tab", { name: T("Order"), exact: true }).click();
      await page.getByLabel(RX("Quantity of {name}")).first().waitFor({ timeout: STEP_MS });
    });
    const bad = posts.filter((p) => p.status >= 300);
    if (bad.length) fail(`server refused: ${JSON.stringify(bad)}`);
    return { profile: key, label: prof.label, ok: true, posts, rows };
  } catch (e) {
    L(`${key} FAIL ${e.message}`);
    await page.screenshot({ path: path.join(OUT, `${LOCALE}-${key}-FAIL.jpg`), type: "jpeg", quality: 45 }).catch(() => {});
    return { profile: key, label: prof.label, ok: false, error: e.message, posts, rows };
  } finally { await ctx.close(); }
}

const browser = await chromium.launch();
const result = { base: BASE, locale: LOCALE, guide_ms: GUIDE_MS, step_limit_ms: STEP_MS, profiles: [] };
try {
  if (!PASSWORD) fail("M52_PERSONA_PASSWORD not set");
  for (const k of want) result.profiles.push(await runProfile(browser, k));
} catch (e) { L("FAIL " + e.message); result.error = e.message; }
finally {
  result.ok = !result.error && result.profiles.length === want.length && result.profiles.every((p) => p.ok);
  const md = ["| locale | profile | cache | step | ms | usable ms | requests | KB | API req | API KB | from cache | over guide |", "|---|---|---|---|---|---|---|---|---|---|---|---|"];
  for (const p of result.profiles) for (const r of p.rows) md.push(`| ${r.locale} | ${r.profile} | ${r.cache} | ${r.step} | ${r.ms} | ${r.usable_ms ?? ""} | ${r.requests} | ${r.kb} | ${r.api_requests} | ${r.api_kb} | ${r.from_cache} | ${r.over_guide ? "yes" : ""} |`);
  fs.writeFileSync(path.join(OUT, "result.json"), JSON.stringify(result, null, 1));
  fs.writeFileSync(path.join(OUT, "table.md"), md.join("\n") + "\n");
  fs.writeFileSync(path.join(OUT, "run.log"), log.join("\n") + "\n");
  await browser.close();
  console.log(result.ok ? "PASS" : "FAIL");
  process.exit(result.ok ? 0 : 1);
}
