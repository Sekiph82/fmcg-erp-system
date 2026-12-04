// M54.S02.T001 withdraw an unconfirmed order in the POVU CONNECT order detail (UI check): the partner opens their DRAFT order, taps Cancel
// order, confirms, and the detail shows Cancelled with no Cancel button left. The ERP answers are stubbed in the browser with the exact
// shapes (backend contract: test_m54_connect_orders_db.py — own DRAFT only, 409 once confirmed); sign-in is a real local Synapse session.
// Synthetic data, prints no secret. Usage: node connect/app/e2e/cancel.mjs [evidence dir]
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
const detail = { id, order_no: "WEB-261204-9A8B7C6D5E", order_date: "2026-12-04", requested_delivery_date: "2026-12-05", status: "DRAFT",
  currency: "KES", total: 1800, invoices: [],
  lines: [{ product_id: "p1", product_name: "POVU Safi dish liquid 500 ml", sku: "POVU-SAFI-500", ordered_quantity: 12, unit: "PCS", unit_price: 150 }],
  tracking: { stage: "received", stages: ["received", "preparing", "on_the_way", "delivered"], eta_date: "2026-12-05", delivered_at: null, eta: null, stops_before: null } };
const browser = await chromium.launch();
let me, cancelCalls = 0;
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
    if (u.pathname.endsWith(`/orders/${id}/cancel`) && route.request().method() === "POST") {
      cancelCalls++;
      Object.assign(detail, { status: "CANCELLED", tracking: { ...detail.tracking, stage: "cancelled" } });
      return route.fulfill({ json: { id, order_no: detail.order_no, status: "CANCELLED" } });
    }
    return route.fulfill({ json: u.pathname.endsWith(`/orders/${id}`) ? detail : u.pathname.endsWith("/assistant") ? { room_id: null } : [] });
  });
  page.on("dialog", (d) => d.accept());
  await page.goto(`${APP}/?order=${id}`);
  await page.getByRole("heading", { name: detail.order_no }).waitFor({ timeout: 30000 });
  const btn = page.getByRole("button", { name: "Cancel order" });
  check("Cancel order offered on an unconfirmed order", await btn.isVisible());
  await btn.click();
  await page.locator('.stages li[aria-current="step"]', { hasText: "Cancelled" }).waitFor({ timeout: 15000 });
  check("one cancel request sent to the ERP", cancelCalls === 1);
  check("detail shows Cancelled", true);
  check("no Cancel button on a cancelled order", (await page.getByRole("button", { name: "Cancel order" }).count()) === 0);
  if (shots) await page.screenshot({ path: `${shots}/S02_connect_cancel.png` });
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  if (me) await api(me.accessToken, "POST", "/_matrix/client/v3/logout", {});
  await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
