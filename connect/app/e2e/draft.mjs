// M54.S01.T003 assistant order draft link in POVU CONNECT (UI check): /?cart=SKU:qty opens Orders on a new cart filled from the
// account's catalogue (unknown SKUs left out), Review asks the ERP for its quote, and nothing is ordered until Place order. The ERP
// answers are stubbed in the browser with the exact shapes (backend contract: test_m54_connect_orders_db.py draft + quote); sign-in is
// a real local Synapse session. Synthetic data, prints no secret. Usage: node connect/app/e2e/draft.mjs [evidence dir]
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body) => {
  const r = await fetch(HS + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return r.json().catch(() => ({}));
};
const hex = crypto.randomUUID().replaceAll("-", ""), mx = `@p-${hex}:connect.povu-demo.test`;
const safi = { product_id: crypto.randomUUID(), sku: "POVU-SAFI-500", name: "POVU Safi dish liquid 500 ml", uom: "PCS", unit_price: 150 };
const browser = await chromium.launch();
let me, quoted, placed = 0;
try {
  await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: "Amina Achieng" });
  const login = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(login.access_token, "GET", "/_matrix/client/v3/account/whoami");
  me = { userId: who.user_id, deviceId: who.device_id, accessToken: login.access_token };
  const ctx = await browser.newContext({ locale: "en-KE", viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", x); localStorage.setItem("povu.connect.lang", "en"); }, JSON.stringify(me));
  const page = await ctx.newPage();
  await page.route("**/erp-api/**", (route) => {
    const u = new URL(route.request().url()), m = route.request().method();
    if (u.pathname.endsWith("/catalog")) {
      const q = (u.searchParams.get("search") || "").toUpperCase();
      return route.fulfill({ json: { currency: "KES", page: 1, has_more: false, items: !q || safi.sku.includes(q) ? [safi] : [] } });
    }
    if (u.pathname.endsWith("/payment-options")) return route.fulfill({ json: { allowed: ["cash"], default: "cash" } });
    if (u.pathname.endsWith("/orders/quote")) {
      quoted = route.request().postDataJSON();
      return route.fulfill({ json: { currency: "KES", payment_method: "cash", total: 1800,
        lines: [{ product_id: safi.product_id, sku: safi.sku, name: safi.name, quantity: 12, uom: "PCS", unit_price: 150, line_total: 1800 }] } });
    }
    if (u.pathname.endsWith("/orders") && m === "POST") placed++;
    return route.fulfill({ json: u.pathname.endsWith("/assistant") ? { room_id: null } : [] });
  });
  await page.goto(`${APP}/?cart=POVU-SAFI-500:12,POVU-NOPE-1:3`);
  await page.getByText(`${safi.name} × 12`).waitFor({ timeout: 30000 });
  check("draft link opens Orders with the drafted line in the cart", true);
  check("unknown SKU left out of the cart", (await page.getByText(/POVU-NOPE/).count()) === 0);
  check("the link is removed from the address bar", !page.url().includes("cart="));
  await page.getByRole("button", { name: "Review" }).click();
  await page.getByText("KES 1,800.00").first().waitFor({ timeout: 15000 });
  check("Review shows the ERP quote", quoted && quoted.lines.length === 1 && quoted.lines[0].product_id === safi.product_id && quoted.lines[0].quantity === 12);
  check("nothing ordered without Place order", placed === 0);
  if (shots) await page.screenshot({ path: `${shots}/T003_connect_draft_review.png` });
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  if (me) await api(me.accessToken, "POST", "/_matrix/client/v3/logout", {});
  await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
