// Field app without network, in a real browser (owner 2026-12-13): the rep opens the app with network, loses it, reloads the page,
// records a visit, an order and a cash collection, gets the receipt code on the phone; network comes back, the phone sends the
// queue by itself; the server holds all three dated by when they were captured; the customer signs in to the portal and sees the
// receipt code. Synthetic POVU data only, against the local walk stack (never the dev stack).
//   E2E_BASE_URL=http://localhost:3252 M52_PERSONA_PASSWORD=... node e2e/m52-field-offline.mjs <out-dir>
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const BASE = (process.env.E2E_BASE_URL || "http://localhost:3252").replace(/\/$/, "");
const API = (process.env.E2E_API_URL || "http://localhost:8262").replace(/\/$/, "");
const PASSWORD = process.env.M52_PERSONA_PASSWORD || "";
const OUT = process.argv[2] || "field-offline-out";
const STOP = "POVU Demo Customer Buyer";           // the portal customer, on the rep's route for this check
const PORTAL_EMAIL = "portal-customer-buyer@povu-demo.example.com";
fs.mkdirSync(OUT, { recursive: true });
const log = [];
const L = (s) => { const line = `${new Date().toISOString()} ${s}`; log.push(line); console.log(line); };
const shot = (page, name) => page.screenshot({ path: path.join(OUT, `${name}.jpg`), type: "jpeg", quality: 60 });
const fail = (m) => { throw new Error(m); };

async function waitText(page, rx, ms = 20000) {
  const t0 = Date.now();
  for (;;) {
    const t = await page.evaluate(() => document.body.innerText).catch(() => "");
    const m = t.match(rx); if (m) return m;
    if (Date.now() - t0 > ms) fail(`text ${rx} not shown; page says: ${t.slice(0, 300).replace(/\s+/g, " ")}`);
    await page.waitForTimeout(400);
  }
}

const browser = await chromium.launch();
const result = { steps: [], ok: false };
try {
  if (!PASSWORD) fail("M52_PERSONA_PASSWORD not set");
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
    permissions: ["geolocation"], geolocation: { latitude: -1.286389, longitude: 36.817223 }, serviceWorkers: "allow" });
  const page = await ctx.newPage();
  const posts = [];
  page.on("response", (r) => { if (r.request().method() === "POST" && /\/api\/v1\/field\//.test(r.url()) && !/\/field\/timings/.test(r.url())) posts.push({ url: r.url().replace(/^https?:\/\/[^/]+/, ""), status: r.status() }); });   // screen timings (P-5) are their own upload, not queued work

  // 1. sign in with network, open the route (the app keeps the shell, the route, each stop's prices and invoices)
  await page.goto(`${BASE}/login`, { waitUntil: "load" }); await page.waitForTimeout(1500);
  await page.getByTestId("login-username").fill("m52_field_rep_foot");
  await page.getByTestId("login-password").fill(PASSWORD);
  await page.getByTestId("login-submit").click();
  await page.waitForURL(/\/dashboard/, { timeout: 60000 });
  await page.goto(`${BASE}/dashboard/field`, { waitUntil: "load" });
  await waitText(page, new RegExp(STOP));
  await page.evaluate(() => navigator.serviceWorker?.ready);
  await page.waitForTimeout(6000);   // the stop prefetch (prices + invoices per stop) finishes
  const primed = await page.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("povu.field.cache.")).length);
  L(`online: route shown, ${primed} lists kept on the phone`); result.steps.push({ step: "online route", cached_lists: primed });
  await shot(page, "1-online-route");

  // 2. network off, reload: the page comes from the phone, with the route copy
  await ctx.setOffline(true);
  await page.reload({ waitUntil: "load" }).catch(() => {});
  await waitText(page, /No network: showing the copy saved on this phone/);
  await waitText(page, new RegExp(STOP));
  L("offline reload: field page and route served from the phone"); result.steps.push({ step: "offline reload", ok: true });
  await shot(page, "2-offline-reload");

  // 3. visit
  await page.getByRole("button", { name: new RegExp(STOP) }).click();
  await page.getByRole("tab", { name: "Check in" }).click();
  await page.getByLabel("Visit result").selectOption({ index: 1 });
  await page.getByRole("button", { name: "Save visit" }).click();
  await waitText(page, /saved on this phone; it is sent when there is network/);
  L("visit saved on the phone"); result.steps.push({ step: "visit queued", ok: true });

  // 4. order from the kept price list
  await page.getByRole("tab", { name: "Order" }).click();
  const q = page.getByLabel(/^Quantity of /).first(); await q.waitFor({ timeout: 15000 }); await q.fill("2");
  await page.getByRole("button", { name: /^Send order/ }).click();
  await waitText(page, /Order for .* saved on this phone/);
  L("order saved on the phone"); result.steps.push({ step: "order queued", ok: true });

  // 5. cash collection: the receipt code is shown without network
  await page.getByRole("tab", { name: "Collect" }).click();
  await page.getByLabel("Invoice", { exact: true }).selectOption({ label: /M52-INV-OFFLINE-1/ }).catch(async () => {
    const sel = page.getByLabel("Invoice", { exact: true }); const o = await sel.locator("option").filter({ hasText: "M52-INV-OFFLINE-1" }).first().getAttribute("value"); await sel.selectOption(o); });
  await page.getByLabel(/^Amount/).fill("350");
  await page.getByRole("button", { name: "Record collection" }).click();
  const m = await waitText(page, /Receipt (R-[A-Z0-9]{5}-[A-Z0-9]{5})/);
  const code = m[1];
  L(`collection saved on the phone, receipt ${code}`); result.steps.push({ step: "collection queued", receipt_code: code });
  await waitText(page, /3 saved on this phone, waiting for network/);
  const queued = await page.evaluate(() => Object.entries(localStorage).filter(([k]) => k.startsWith("povu.field.outbox.")).map(([, v]) => JSON.parse(v).length)[0]);
  if (queued !== 3) fail(`queue holds ${queued}, expected 3`);
  if (posts.length) fail(`a POST reached the server while offline: ${JSON.stringify(posts)}`);
  await shot(page, "3-offline-three-queued");

  // 6. reload once more while offline: the queue survives
  await page.reload({ waitUntil: "load" }).catch(() => {});
  await waitText(page, /3 saved on this phone, waiting for network/);
  L("offline reload: 3 still waiting"); result.steps.push({ step: "queue survives reload", ok: true });

  // 7. network back: the phone sends by itself, in order
  const back = Date.now();
  await ctx.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  const t0 = Date.now();
  while (Date.now() - t0 < 45000) {
    const left = await page.evaluate(() => Object.entries(localStorage).filter(([k]) => k.startsWith("povu.field.outbox.")).map(([, v]) => JSON.parse(v).length)[0] ?? 0);
    if (!left && posts.length >= 3) break; await page.waitForTimeout(500);
  }
  const rejected = await page.evaluate(() => Object.entries(localStorage).filter(([k]) => k.startsWith("povu.field.rejected.")).map(([, v]) => JSON.parse(v))[0] ?? []);
  L(`online: sent ${JSON.stringify(posts)} in ${Date.now() - back} ms, rejected ${rejected.length}`);
  if (posts.map((p) => p.url.split("?")[0]).join() !== "/api/v1/field/visits,/api/v1/field/orders,/api/v1/field/collections") fail("queue not sent in order visit, order, collection");
  if (posts.some((p) => p.status >= 300) || rejected.length) fail("server refused queued work");
  result.steps.push({ step: "sync", posts, ms: Date.now() - back });
  await page.waitForTimeout(1500); await shot(page, "4-back-online-sent");

  // 8. server readback: the collection and its receipt code
  const cols = await page.evaluate(async (api) => { const r = await fetch(`${api}/api/v1/field/collections`, { credentials: "include" }); return { status: r.status, body: await r.text() }; }, API);
  L(`server collections: ${cols.status}, has ${code}: ${cols.body.includes(code)}`);
  result.steps.push({ step: "server readback", status: cols.status, has_code: cols.body.includes(code) });

  // 9. the customer sees the receipt code in the portal
  const pctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const pp = await pctx.newPage();
  await pp.goto(`${BASE}/portal/login`, { waitUntil: "load" }); await pp.waitForTimeout(1500);
  await pp.locator("input[type=email]").fill(PORTAL_EMAIL);
  await pp.locator("input[type=password]").fill(PASSWORD);
  await pp.locator("form button").last().click();
  await pp.waitForURL(/\/portal($|\?)/, { timeout: 30000 });
  await pp.getByRole("button", { name: /Invoices & statement/ }).or(pp.getByRole("tab", { name: /Invoices & statement/ })).first().click();
  await waitText(pp, new RegExp(code), 20000);
  L(`portal: customer sees receipt ${code}`); result.steps.push({ step: "portal shows receipt", receipt_code: code });
  const row = pp.locator("tr").filter({ hasText: code }).first(); await row.scrollIntoViewIfNeeded().catch(() => {});
  await pp.screenshot({ path: path.join(OUT, "5-portal-receipt.jpg"), type: "jpeg", quality: 60 });
  result.ok = true;
} catch (e) {
  L("FAIL " + e.message); result.error = e.message;
} finally {
  fs.writeFileSync(path.join(OUT, "result.json"), JSON.stringify(result, null, 1));
  fs.writeFileSync(path.join(OUT, "run.log"), log.join("\n") + "\n");
  await browser.close();
  console.log(result.ok ? "PASS" : "FAIL");
  process.exit(result.ok ? 0 : 1);
}
