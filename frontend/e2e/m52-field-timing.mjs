// P-5: the field app measures each screen on the phone and the supervisor reads it under Field team -> Phone speed.
// A rep's phone on emulated 3G opens the field app, the route, a stop's Order and Collect tabs and sends a visit; the phone's
// timings must carry KB > 0 for the API answers (Timing-Allow-Origin) and the network type; they reach the server; the
// supervisor (Kiswahili) sees them in the Phone speed table. Synthetic POVU data only, local walk stack (never the dev stack).
//   E2E_BASE_URL=http://localhost:3252 M52_PERSONA_PASSWORD=... node e2e/m52-field-timing.mjs <out-dir>
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const B = (process.env.E2E_BASE_URL || "http://localhost:3252").replace(/\/$/, "");
const OUT = process.argv[2] || "field-timing"; mkdirSync(OUT, { recursive: true });
const PW = process.env.M52_PERSONA_PASSWORD || "";
const log = []; const say = (o) => { log.push(o); console.log(JSON.stringify(o)); };
const b = await chromium.launch();

async function signIn(ctx, user) {
  const p = await ctx.newPage();
  await p.goto(`${B}/login`, { waitUntil: "networkidle" });
  await p.getByTestId("login-username").fill(user); await p.getByTestId("login-password").fill(PW);
  await p.getByTestId("login-submit").click(); await p.waitForURL(/\/dashboard/, { timeout: 90000 });
  return p;
}

// ── rep phone on 3G ──
const rep = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, permissions: ["geolocation"], geolocation: { latitude: -1.28, longitude: 36.81 } });
const p = await signIn(rep, "m52_field_rep_foot");
await p.evaluate(() => localStorage.removeItem("povu.field.timings"));
const cdp = await rep.newCDPSession(p);
await cdp.send("Network.enable");
await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 562.5, downloadThroughput: 1.6e6 / 8, uploadThroughput: 750e3 / 8, connectionType: "cellular3g" });
await p.goto(`${B}/dashboard/field`, { waitUntil: "networkidle", timeout: 120000 });     // direct opening = "app_open"
await p.getByRole("button", { name: /POVU Demo Customer Buyer/ }).first().click();
await p.getByRole("tab", { name: "Order", exact: true }).click();
await p.getByText(/POVU/).nth(2).waitFor({ timeout: 60000 }).catch(() => {});
await p.waitForTimeout(1500);
await p.getByRole("tab", { name: "Collect", exact: true }).click();
await p.waitForTimeout(4000);
await p.getByRole("tab", { name: "Check in", exact: true }).click();
await p.getByRole("button", { name: "Save visit" }).click();
await p.waitForTimeout(6000);
const kept = await p.evaluate(() => JSON.parse(localStorage.getItem("povu.field.timings") ?? "[]"));
say({ step: "phone_timings", n: kept.length, rows: kept.map((t) => ({ screen: t.screen, ms: t.ms, kb: t.kb, requests: t.requests, net: t.net ?? null, saved_copy: t.saved_copy })) });
// the app sends when it is hidden: same as a rep switching to another app
await p.evaluate(() => { Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true }); document.dispatchEvent(new Event("visibilitychange")); });
await p.waitForTimeout(8000);
const left = await p.evaluate(() => JSON.parse(localStorage.getItem("povu.field.timings") ?? "[]").length);
say({ step: "after_upload", left_on_phone: left });
await p.screenshot({ path: join(OUT, "rep-3g-field.jpg"), type: "jpeg", quality: 50 });

// ── supervisor reads it (Kiswahili) ──
const sup = await b.newContext({ viewport: { width: 1280, height: 900 } });
await sup.addInitScript(() => localStorage.setItem("povu.lang", "sw"));
const s = await signIn(sup, "m52_field_supervisor");
const api = await s.evaluate(async () => {
  const r = await fetch(`${location.origin.replace(":3252", ":8262")}/api/v1/field/timings?days=1`, { credentials: "include" });
  return { status: r.status, body: await r.json().catch(() => null) };
});
say({ step: "summary_api", status: api.status, rows: api.body?.rows?.map((r) => ({ screen: r.screen, net: r.net, count: r.count, p50_ms: r.p50_ms, avg_kb: r.avg_kb })) });
await s.goto(`${B}/dashboard/field/supervisor`, { waitUntil: "networkidle" });
const sec = s.getByRole("region", { name: "Kasi ya simu" });
await sec.waitFor({ timeout: 30000 });
await sec.scrollIntoViewIfNeeded();
const text = await sec.innerText();
say({ step: "supervisor_section_sw", has_title: text.includes("Kasi ya simu"), has_route_row: text.includes("Njia yangu"), has_order_row: text.includes("Skrini ya agizo") });
await sec.screenshot({ path: join(OUT, "supervisor-phone-speed-sw.jpg"), type: "jpeg", quality: 60 });
await b.close();

const screens = new Set(kept.map((t) => t.screen));
const apiKb = kept.filter((t) => ["route", "order", "collect"].includes(t.screen)).every((t) => t.kb > 0);
const checks = {
  phone_measured_screens: ["app_open", "route", "order", "collect", "send_visit"].every((x) => screens.has(x)),
  api_bytes_visible: apiKb,
  network_type_reported: kept.some((t) => t.net),
  uploaded: left === 0,
  summary_has_route: !!api.body?.rows?.some((r) => r.screen === "route"),
  supervisor_sees_sw_table: text.includes("Kasi ya simu") && text.includes("Njia yangu"),
};
say({ checks });
const ok = Object.values(checks).every(Boolean);
writeFileSync(join(OUT, "result.json"), JSON.stringify({ ok, checks, log }, null, 1));
console.log(ok ? "PASS" : "FAIL"); process.exit(ok ? 0 : 1);
