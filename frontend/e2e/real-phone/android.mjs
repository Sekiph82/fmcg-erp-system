// Real-phone test, Android: drives the phone's own Chrome over USB (adb forward to Chrome's DevTools socket; USB debugging only)
// against the local ERP test stack on the disposable m52_walk DB. Synthetic POVU persona m52_owner only.
// Every step is shown on the phone's real screen; the screenshot of each step is the phone's own screen (adb screencap).
//   adb forward tcp:9222 localabstract:chrome_devtools_remote
//   push steps need a secure origin for the service worker: the https test address with the test CA installed on the phone
//   (or, on plain http, chrome://flags/#unsafely-treat-insecure-origin-as-secure = the ERP and API origins) and PUSH_SEND (see below)
//   ERP_URL=http://<lan-ip>:3252 OUT=<dir> M52_PERSONA_PASSWORD=.. M52_PERSONA_TOTP_SEED=.. node e2e/real-phone/android.mjs
import { chromium } from "playwright";
import { createHmac } from "node:crypto";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const ERP = process.env.ERP_URL; const OUT = process.env.OUT; const PW = process.env.M52_PERSONA_PASSWORD; const SEED = process.env.M52_PERSONA_TOTP_SEED;
if (!ERP || !OUT || !PW || !SEED) throw new Error("ERP_URL, OUT, M52_PERSONA_PASSWORD and M52_PERSONA_TOTP_SEED are required");
fs.mkdirSync(OUT, { recursive: true });
const b32 = (s) => { const a = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = ""; for (const c of s.replace(/=+$/, "")) bits += a.indexOf(c).toString(2).padStart(5, "0"); return Buffer.from(bits.match(/.{8}/g).map((x) => parseInt(x, 2))); };
const totp = (seed, t = Date.now()) => { const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(t / 30000))); const h = createHmac("sha1", b32(seed)).update(ctr).digest(); const o = h[h.length - 1] & 15; return String(((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000)).padStart(6, "0"); };
const adb = (...a) => execFileSync("adb", a, { encoding: "buffer", maxBuffer: 64 << 20 });
const sql = (q) => execFileSync("docker", ["exec", "m49-gate-pg", "psql", "-U", "postgres", "-d", "m52_walk", "-At", "-c", q], { encoding: "utf8" }).trim();
const device = { model: adb("shell", "getprop", "ro.product.model").toString().trim(), android: adb("shell", "getprop", "ro.build.version.release").toString().trim() };
// the phone's own language: the app follows it (Turkish here), so labels are looked up in the staff UI catalogue
const CAT = JSON.parse(fs.readFileSync(new URL("../../src/lib/i18n/messages/staff_ui.json", import.meta.url), "utf8"));
let LOC = "en"; const L = (s) => (CAT[LOC] && CAT[LOC][s]) || s;
// with the on-screen keyboard open, Chrome keeps scrolling the focused field into view while Playwright scrolls the next
// target into view, so the form bobs up and down and the click never sees a stable element: close the keyboard first
const press = async (loc) => { await loc.page().evaluate(() => document.activeElement && document.activeElement.blur()); await loc.page().waitForTimeout(500); await loc.click({ timeout: 30000 }); };
const results = []; let n = 0;
const screencap = () => { try { return adb("exec-out", "screencap", "-p"); } catch { return adb("exec-out", "screencap", "-p"); } };   // one retry: adb drops a capture now and then
const shot = (name) => { const f = `${String(++n).padStart(2, "0")}_${name}.png`; fs.writeFileSync(path.join(OUT, f), screencap()); return f; };
async function step(name, fn) {
  const t0 = Date.now();
  try { const detail = await fn(); results.push({ step: name, status: "PASS", detail: detail || "", ms: Date.now() - t0, shot: shot(name) }); }
  catch (e) { results.push({ step: name, status: "FAIL", detail: String(e.message).slice(0, 300), ms: Date.now() - t0, shot: shot(name) }); }
  console.log(`${results.at(-1).status} ${name} ${results.at(-1).detail}`);
}

// bring Chrome's browser window to the front (a settings screen or another app may be on top)
adb("shell", "input", "keyevent", "KEYCODE_WAKEUP"); adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", `${ERP}/login`, "com.android.chrome");
await new Promise((r) => setTimeout(r, 4000));
const browser = await chromium.connectOverCDP("http://127.0.0.1:9222");
const ctx = browser.contexts()[0]; const page = await ctx.newPage();
device.chrome = browser.version();
const tag = `PH-AND-${Date.now().toString(36).toUpperCase()}`;

await step("login_password_2fa", async () => {
  await ctx.clearCookies();
  await page.goto(`${ERP}/login`, { waitUntil: "load", timeout: 120000 }); await page.waitForTimeout(1500);
  await press(page.getByTestId("login-username")); await page.getByTestId("login-username").pressSequentially("m52_owner", { delay: 30 });
  await press(page.getByTestId("login-password")); await page.getByTestId("login-password").pressSequentially(PW, { delay: 20 });
  await page.getByTestId("login-password").press("Enter");   // the Go key of the keyboard
  await page.waitForURL(/\/auth\/2fa|\/dashboard/, { timeout: 60000 });
  if (/\/auth\/2fa/.test(page.url())) {
    await page.waitForTimeout(800); await press(page.locator("#code")); await page.locator("#code").pressSequentially(totp(SEED), { delay: 40 });
    await page.locator("#code").press("Enter"); await page.waitForURL(/\/dashboard/, { timeout: 60000 });
  }
  await page.waitForLoadState("networkidle").catch(() => {});
  LOC = await page.evaluate(() => document.documentElement.lang || "en");
  return `signed in, ${page.url().replace(ERP, "")}, app language ${LOC}`;
});
await step("dashboard_mobile_layout", async () => {
  const w = await page.evaluate(() => ({ w: innerWidth, sw: document.documentElement.scrollWidth, touch: navigator.maxTouchPoints }));
  if (w.sw > w.w + 1) throw new Error(`page wider than the screen: ${w.sw} > ${w.w}`);
  return `viewport ${w.w} px, no horizontal overflow, touch points ${w.touch}`;
});
await step("orders_list", async () => {
  await page.goto(`${ERP}/dashboard/sales/orders`, { waitUntil: "load" });
  await page.getByRole("button", { name: L("+ New Order") }).waitFor({ timeout: 60000 });
  await page.locator("tbody tr").first().waitFor({ timeout: 60000 });
  return `${await page.locator("tbody tr").count()} order rows shown`;
});
await step("order_create_touch_keyboard", async () => {
  await press(page.getByRole("button", { name: L("+ New Order") }));
  const dlg = page.getByRole("dialog");
  await press(dlg.getByLabel(L("Order No"))); await dlg.getByLabel(L("Order No")).pressSequentially(tag, { delay: 30 });
  await dlg.getByLabel(L("Customer")).selectOption({ index: 1 });
  const d = new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10); await dlg.getByLabel(L("Requested Delivery")).fill(d);
  await press(dlg.getByLabel(L("Notes"))); await dlg.getByLabel(L("Notes")).pressSequentially(`Real phone ${device.model}`, { delay: 20 });
  await dlg.locator(".bg-gray-50 select").first().selectOption({ index: 1 });
  await press(dlg.getByPlaceholder(L("Qty"))); await dlg.getByPlaceholder(L("Qty")).pressSequentially("2");
  await press(dlg.getByPlaceholder(L("Unit Price"))); await dlg.getByPlaceholder(L("Unit Price")).pressSequentially("150");
  await press(dlg.getByRole("button", { name: L("Create"), exact: true }));
  await dlg.waitFor({ state: "detached", timeout: 30000 });
  const row = sql(`select order_no || ' ' || status || ' ' || coalesce(notes,'') from sales_orders where order_no = '${tag}'`);
  if (!row) throw new Error(`order ${tag} not found in the database`);
  return `database row: ${row}`;
});
await step("order_visible_in_list", async () => {
  await page.goto(`${ERP}/dashboard/sales/orders`, { waitUntil: "load" });
  await page.getByText(tag).first().waitFor({ timeout: 60000 }); return `${tag} listed`;
});

// ---- real push (PUSH_SEND="<command that sends one push to m52_owner, given the tag>"): the app's own subscribe button, the
// phone's own Chrome permission prompt tapped on screen, a real push through Google's push service (FCM), the notification
// in the phone's notification shade, tapped there; each stage read back from the delivery row the service worker updates
if (process.env.PUSH_SEND) {
  // taps the on-screen element whose text or description matches (Android UI tree, uiautomator)
  const tapText = async (rx, timeout = 20000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      adb("shell", "uiautomator", "dump", "/sdcard/rp_ui.xml"); const xml = adb("exec-out", "cat", "/sdcard/rp_ui.xml").toString();
      for (const m of xml.matchAll(/<node [^>]*>/g)) {
        const a = m[0]; const txt = (a.match(/ text="([^"]*)"/) || [])[1] || ""; const desc = (a.match(/ content-desc="([^"]*)"/) || [])[1] || "";
        const b = a.match(/bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"/);
        if (b && (rx.test(txt) || rx.test(desc))) { adb("shell", "input", "tap", String((+b[1] + +b[3]) >> 1), String((+b[2] + +b[4]) >> 1)); return txt || desc; }
      }
      await page.waitForTimeout(800);
    }
    throw new Error(`nothing on screen matches ${rx}`);
  };
  const ptag = `rp-push-${Date.now().toString(36)}`;
  const status = () => sql(`select d.status from web_push_deliveries d join users u on u.id = d.user_id where u.username = 'm52_owner' and d.tag = '${ptag}'`);
  const waitStatus = async (want, timeout) => { const t0 = Date.now(); let s = ""; while (Date.now() - t0 < timeout) { s = status(); if (want.includes(s)) return s; await page.waitForTimeout(1000); } throw new Error(`delivery status ${s || "none"}, wanted ${want.join("/")}`); };
  await step("push_subscribe_permission_prompt", async () => {
    await page.goto(`${ERP}/dashboard`, { waitUntil: "load" });
    if (!(await page.evaluate(() => window.isSecureContext))) throw new Error("the test address is not a secure context (Chrome flag not set)");
    // the header bell (a second bell sits in the closed, off-screen side menu)
    const bells = page.locator(`button[aria-label="${L("Notifications")}"]`); let bell = null;
    for (let w = 0; w < 20 && !bell; w++) {   // the header renders after the page data loads
      for (let i = 0; i < await bells.count(); i++) { const bx = await bells.nth(i).boundingBox(); if (bx && bx.x >= 0) { bell = bells.nth(i); break; } }
      if (!bell) await page.waitForTimeout(1000);
    }
    if (!bell) throw new Error("no notification bell on screen");
    await bell.click();
    const on = page.getByRole("button", { name: L("Stop notifications on this device") });
    const off = page.getByRole("button", { name: L("Notify me on this device") });
    await on.or(off).first().waitFor({ timeout: 20000 });
    let how = "already subscribed on this phone";
    if (await off.isVisible()) {
      await off.click();
      // a phone that never answered shows Chrome's own permission prompt: tap Allow on the screen (an allowed site shows none)
      const tapped = await tapText(/^(Allow|İzin ver|Izin ver)$/i, 10000).catch(() => null);
      await on.waitFor({ timeout: 30000 });
      how = tapped ? `tapped "${tapped}" on Chrome's permission prompt` : "subscribed (notifications already allowed for the site)";
    }
    const sub = sql("select split_part(endpoint, '/', 3) from web_push_subscriptions s join users u on u.id = s.user_id where u.username = 'm52_owner' order by s.created_at desc limit 1");
    if (!sub) throw new Error("no subscription row in the database");
    return `${how}; subscription saved, push service ${sub}`;
  });
  await step("push_real_delivery_shown", async () => {
    const out = execFileSync("bash", ["-c", `${process.env.PUSH_SEND} ${ptag}`], { encoding: "utf8" }).trim().split("\n").at(-1);
    const st = await waitStatus(["shown", "clicked"], 60000);
    const shade = adb("shell", "dumpsys", "notification", "--noredact").toString();
    if (!/pkg=com\.android\.chrome[\s\S]{0,4000}POVU ERP/.test(shade)) throw new Error("no POVU ERP notification from Chrome in the phone's notification list");
    // preview is off: the lock-screen text is the generic one, which the service worker shows in the phone's language
    const sw = fs.readFileSync(new URL("../../public/sw.js", import.meta.url), "utf8");
    const generic = (sw.match(new RegExp(`\\b${LOC}: "([^"]+)"`)) || [])[1] || "You have a new notification. Open POVU to read it.";
    if (!shade.includes(generic)) throw new Error(`the notification text is not the generic text in the phone's language: ${JSON.stringify(generic)}`);
    adb("shell", "cmd", "statusbar", "expand-notifications"); await page.waitForTimeout(1500);
    return `sender ${out}; delivery ${st}; notification in the phone's notification list, text "${generic}"`;
  });
  await step("push_tapped_in_shade", async () => {
    await tapText(/POVU ERP/); const st = await waitStatus(["clicked"], 30000);
    adb("shell", "cmd", "statusbar", "collapse"); return `notification tapped in the shade; delivery ${st}`;
  });
}

fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify({ device, erp: ERP, at: new Date().toISOString(), results }, null, 1));
await page.close();   // the phone's Chrome stays open (no browser.close on a CDP connection)
const bad = results.filter((r) => r.status !== "PASS").length; console.log(`TOTAL ${results.length - bad} PASS / ${bad} FAIL (${device.model}, Android ${device.android}, ${device.chrome})`);
process.exit(bad ? 1 : 0);
