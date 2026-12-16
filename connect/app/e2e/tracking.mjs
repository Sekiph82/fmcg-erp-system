// M54.S01.T004 delivery progress in the POVU CONNECT order detail (UI check): a partner opens an order that is on a trip and sees the
// estimated arrival and how many stops are before theirs, as the ERP's order_tracking returns them. Without a live position no map is
// shown; with one (driver's phone, owner 2026-12-07) a map shows the vehicle and follows it as the ERP answer changes. The ERP answer is stubbed in the browser with the exact response shape (backend contract: test_m38_s01_distributor_portal_db.py);
// sign-in is a real local Synapse session. Synthetic data, prints no secret.
// Usage: node connect/app/e2e/tracking.mjs [evidence dir]
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body) => {
  const r = await fetch(HS + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return r.json().catch(() => ({}));
};
const hex = crypto.randomUUID().replaceAll("-", ""), mx = `@p-${hex}:connect.povu-demo.test`, id = crypto.randomUUID();
const eta = new Date(Date.now() + 47 * 60000);
const detail = { id, order_no: "WEB-261204-7C1D2E3F4A", order_date: "2026-12-04", requested_delivery_date: "2026-12-04", status: "SHIPPED",
  currency: "KES", total: 2640, invoices: [],
  lines: [{ product_id: "p1", product_name: "POVU AllClean 1 L", sku: "POVU-ALC-1L", ordered_quantity: 12, unit: "PCS", unit_price: 220 }],
  tracking: { stage: "on_the_way", stages: ["received", "preparing", "on_the_way", "delivered"], eta_date: "2026-12-04", delivered_at: null,
    eta: eta.toISOString(), stops_before: 2, vehicle: "MOTORBIKE" } };
const browser = await chromium.launch();
let me;
try {
  await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: "Amina Achieng" });
  const login = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(login.access_token, "GET", "/_matrix/client/v3/account/whoami");
  me = { userId: who.user_id, deviceId: who.device_id, accessToken: login.access_token };
  const ctx = await browser.newContext({ locale: "en-KE", viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", x); localStorage.setItem("povu.connect.lang", "en"); }, JSON.stringify(me));
  const page = await ctx.newPage();
  await page.route("**/erp-api/**", (route) => {
    const u = new URL(route.request().url());
    return route.fulfill({ json: u.pathname.endsWith(`/orders/${id}`) ? detail : u.pathname.endsWith("/assistant") ? { room_id: null } : [] });
  });
  await page.goto(`${APP}/?order=${id}`);
  await page.getByRole("heading", { name: detail.order_no }).waitFor({ timeout: 30000 });
  check("current step is On the way", (await page.locator('.stages li[aria-current="step"]').textContent()) === "On the way");
  const hhmm = await page.evaluate((iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), eta.toISOString());
  check(`estimated arrival shown (${hhmm})`, await page.getByText(`Estimated arrival: ${hhmm}`).isVisible());
  check("stops before yours shown", await page.getByText("2 stop(s) before yours").isVisible());
  check("no map or driver position on the page", (await page.locator("iframe, canvas, [class*=map]").count()) === 0);
  if (shots) await page.screenshot({ path: `${shots}/T004_connect_tracking.png` });
  // live position: the order detail shows the vehicle on a map and follows it (the app re-reads the order every 30 s)
  await page.route("**/tile.openstreetmap.org/**", (route) => route.fulfill({ contentType: "image/png",
    body: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64") }));
  detail.tracking.vehicle_position = { lat: -1.2921, lng: 36.8219, at: new Date().toISOString() };
  await page.goto(`${APP}/?order=${id}`);   // the app drops ?order= from the address once read
  await page.getByRole("heading", { name: detail.order_no }).waitFor({ timeout: 30000 });
  const map = page.getByRole("group", { name: "Your delivery is here" });
  check("live position: map with the vehicle shown", await map.isVisible() && (await page.locator(".leaflet-tooltip", { hasText: "Your delivery is here" }).count()) === 1);
  const pane = () => page.evaluate(() => document.querySelector(".leaflet-map-pane")?.getAttribute("style") ?? "");
  let reads = 0;
  page.on("request", (r) => { if (r.url().endsWith(`/orders/${id}`)) reads += 1; });
  const before = await pane();
  detail.tracking.vehicle_position = { lat: -1.2851, lng: 36.8302, at: new Date().toISOString() };   // ~1.2 km on
  await page.waitForTimeout(31_000);   // the app re-reads the order every 30 s
  await page.waitForTimeout(1500);
  check("order re-read while on the way", reads >= 1);
  check("map pans to the new vehicle position", (await pane()) !== before);
  if (shots) await page.screenshot({ path: `${shots}/connect_order_vehicle_map.png` });
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  if (me) await api(me.accessToken, "POST", "/_matrix/client/v3/logout", {});
  await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
