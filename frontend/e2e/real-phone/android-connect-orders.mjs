// Real-phone test, POVU CONNECT ordering on Android: a customer signs in by phone (SMS code) in the phone's own Chrome and orders
// from the ERP catalogue. The phone reaches the laptop's CONNECT proxy at http://localhost:8448 (adb reverse); the proxy sends the
// ordering routes to the local ERP test backend, which runs with OTP_DEV_DELIVERY_MODE (the code goes to its log, read here and never
// printed). Synthetic POVU shop from the M54 orders fixture with the phone number below on record.
//   adb forward tcp:9222 localabstract:chrome_devtools_remote; adb reverse tcp:8448 tcp:8448
//   OUT=<dir> ERP_LOG=<backend log> PHONE="0700 555 301" SFX=<fixture suffix> node e2e/real-phone/android-connect-orders.mjs
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const APP = "http://localhost:8448"; const { OUT, ERP_LOG, PHONE, SFX } = process.env;
if (!OUT || !ERP_LOG || !PHONE || !SFX) throw new Error("OUT, ERP_LOG, PHONE and SFX are required");
fs.mkdirSync(OUT, { recursive: true });
const adb = (...a) => execFileSync("adb", a, { encoding: "buffer", maxBuffer: 64 << 20 });
const sql = (q) => execFileSync("docker", ["exec", "m49-gate-pg", "psql", "-U", "postgres", "-d", "m52_walk", "-At", "-c", q], { encoding: "utf8" }).trim();
const I18N = Object.fromEntries([...fs.readFileSync(new URL("../../../connect/app/src/i18n.ts", import.meta.url), "utf8")
  .matchAll(/"([\w.]+)": \{ en: "([^"]*)", sw: "([^"]*)", tr: "([^"]*)" \}/g)].map((m) => [m[1], { en: m[2], sw: m[3], tr: m[4] }]));
let LANG = "en"; const T = (k) => (I18N[k] && I18N[k][LANG]) || k;
// with the on-screen keyboard open, Chrome keeps the focused field in view while Playwright scrolls to its target: the screen
// bobs up and down and the tap never lands. Close the keyboard first (as a person's tap outside the field does), then tap.
const press = async (loc) => { await loc.page().evaluate(() => document.activeElement && document.activeElement.blur()); await loc.page().waitForTimeout(600); await loc.click({ timeout: 30000 }); };
const typeIn = async (loc, text) => { await press(loc); await loc.pressSequentially(text, { delay: 40 }); };
const results = []; let n = 0;
const shot = (name) => { const f = `${String(++n).padStart(2, "0")}_${name}.png`; fs.writeFileSync(path.join(OUT, f), adb("exec-out", "screencap", "-p")); return f; };
async function step(name, fn) {
  const t0 = Date.now();
  try { const detail = await fn(); results.push({ step: name, status: "PASS", detail: detail || "", ms: Date.now() - t0, shot: shot(name) }); }
  catch (e) { results.push({ step: name, status: "FAIL", detail: String(e.message).slice(0, 300), ms: Date.now() - t0, shot: shot(name) }); }
  console.log(`${results.at(-1).status} ${name} ${results.at(-1).detail}`);
}
const device = { model: adb("shell", "getprop", "ro.product.model").toString().trim(), android: adb("shell", "getprop", "ro.build.version.release").toString().trim() };
const last4 = PHONE.replace(/\D/g, "").slice(-3);

adb("shell", "input", "keyevent", "KEYCODE_WAKEUP"); adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", `${APP}/`, "com.android.chrome");
await new Promise((r) => setTimeout(r, 4000));
let browser = null;   // Chrome's DevTools socket can drop while Chrome comes to the front: forward again and retry
for (let i = 0; i < 5 && !browser; i++) {
  try { adb("forward", "tcp:9222", "localabstract:chrome_devtools_remote"); browser = await chromium.connectOverCDP("http://127.0.0.1:9222", { timeout: 15000 }); }
  catch (e) { if (i === 4) throw e; await new Promise((r) => setTimeout(r, 3000)); }
}
device.chrome = browser.version();
const page = await browser.contexts()[0].newPage();
let placed = "";

await step("partner_phone_sign_in_sms_code", async () => {
  await page.goto(`${APP}/`, { waitUntil: "load" });
  await page.evaluate(async () => { localStorage.clear(); for (const d of (await indexedDB.databases?.()) || []) indexedDB.deleteDatabase(d.name); });
  await page.reload({ waitUntil: "load" });
  LANG = await page.evaluate(() => document.documentElement.lang || "en");
  await press(page.getByRole("button", { name: T("login.phone") }));
  const before = fs.statSync(ERP_LOG).size;
  await typeIn(page.getByLabel(T("login.phone_number")), PHONE);
  await press(page.getByRole("button", { name: T("login.send_code") }));
  let code = null; const t0 = Date.now();
  while (!code && Date.now() - t0 < 30000) {   // the code from the ERP's local SMS sink (its log), never printed
    const fresh = fs.readFileSync(ERP_LOG, "utf8").slice(before);
    const m = [...fresh.matchAll(new RegExp(`\\[DEV OTP SMS\\] To=\\S*${last4} OTP=(\\d{6})`, "g"))].at(-1);
    code = m && m[1]; if (!code) await new Promise((r) => setTimeout(r, 1000));
  }
  if (!code) throw new Error("no SMS code reached the local SMS sink");
  await typeIn(page.getByLabel(T("login.code"), { exact: true }), code);
  await press(page.getByRole("button", { name: T("login.submit") }));
  await page.getByRole("button", { name: T("tab.orders") }).first().waitFor({ timeout: 60000 });
  const me = await page.evaluate(() => localStorage.getItem("mx_user_id") || "");
  return `signed in by SMS code${me ? ` as ${me.slice(0, 6)}…` : ""}, app language ${LANG}`;
});
await step("catalogue_with_account_prices", async () => {
  await press(page.getByRole("button", { name: T("tab.orders") }).first());
  await press(page.getByRole("button", { name: T("orders.new") }).first());
  await typeIn(page.getByRole("searchbox", { name: T("orders.search") }), SFX);
  await page.getByText("POVU Safi dish liquid 500 ml").first().waitFor({ timeout: 30000 });   // also listed under earlier orders
  const body = await page.locator("body").innerText();
  if (!/150[.,]00/.test(body) || !/220[.,]00/.test(body)) throw new Error("account prices KES 150 / 220 not shown");
  return "ERP catalogue shown with the account's prices (KES 150.00, KES 220.00)";
});
await step("cart_and_server_quote", async () => {
  const qty = page.getByLabel(T("orders.qty"));
  await typeIn(qty.nth(0), "12");   // sorted by name: AllClean, Safi
  await typeIn(qty.nth(1), "40");
  await page.getByRole("heading", { name: `${T("orders.cart")} (2)` }).waitFor({ timeout: 30000 });
  await press(page.getByRole("button", { name: T("orders.review") }));
  await page.getByRole("heading", { name: T("orders.reviewTitle") }).waitFor({ timeout: 30000 });
  const body = await page.locator("body").innerText();
  if (!/8[.,]?640[.,]00/.test(body)) throw new Error("server quote total KES 8,640.00 not shown");
  return "cart 2 lines; ERP quote 12 x 220 + 40 x 150 = KES 8,640.00";
});
await step("order_placed_in_erp", async () => {
  await press(page.getByRole("button", { name: T("orders.submit") }));
  const h = page.getByRole("heading", { name: new RegExp(T("orders.placed").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")) });
  await h.waitFor({ timeout: 30000 });
  placed = (await h.textContent()).replace(T("orders.placed"), "").trim();
  const row = sql(`select order_no || ' ' || status || ' ' || (select count(*) || ' lines, value KES ' || sum(l.ordered_quantity * l.unit_price) from so_lines l where l.so_id = o.id) from sales_orders o where order_no = '${placed.replace(/'/g, "")}'`);
  if (!row) throw new Error(`order ${placed} not found in the ERP database`);
  const shown = `${T("orders.status")}: ${T("orders.st.DRAFT")}`;   // the ERP's status code in the app's language, not "DRAFT"
  if (!(await page.locator("body").innerText()).includes(shown)) throw new Error(`status not shown as "${shown}"`);
  return `ERP order ${placed}; shown "${shown}"; database row: ${row}`;
});
await step("order_in_my_orders", async () => {
  await press(page.getByRole("button", { name: T("orders.mine") }).first());
  await page.getByText(placed).first().waitFor({ timeout: 30000 });
  return `${placed} listed under ${T("orders.mine")}`;
});

fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify({ device, app: APP, at: new Date().toISOString(), results }, null, 1));
await page.close();
const bad = results.filter((r) => r.status !== "PASS").length; console.log(`TOTAL ${results.length - bad} PASS / ${bad} FAIL (${device.model}, Android ${device.android}, ${device.chrome})`);
process.exit(bad ? 1 : 0);
