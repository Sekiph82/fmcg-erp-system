// M54.S01.T002 self-service order from the POVU CONNECT app, end to end on the local stack with synthetic data: a partner (@p-<portal
// user id>, as the phone sign-in creates it) opens Orders, searches the ERP catalogue, fills the cart, gets the ERP's quote, places the
// order (submit tapped twice: one order), sees it in "My orders", opens it (progress, expected date) and orders again, starts an order from a chat; then checks the ERP refuses the same session outside the ordering
// routes. Runs against a temporary ERP on a DISPOSABLE database behind the CONNECT proxy. Prints no secret.
// Usage: node connect/app/e2e/orders.mjs <portal user hex> <fixture suffix> [evidence dir]
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [hex, sfx, shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body, base = HS) => {
  const r = await fetch(base + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
const mx = `@p-${hex}:connect.povu-demo.test`;   // server_name in connect/synapse/homeserver.yaml
const browser = await chromium.launch();
let me, page;
try {
  await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: "Amina Achieng" });
  const login = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(login.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
  me = { userId: who.json.user_id, deviceId: who.json.device_id, accessToken: login.json.access_token };
  check("synthetic partner session (@p-<portal user>)", me.userId === mx);

  const ctx = await browser.newContext({ locale: "en-US", viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((x) => localStorage.setItem("povu.connect.session", x), JSON.stringify(me));
  page = await ctx.newPage();
  const posts = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/portal-self/orders")) posts.push(r.url()); });
  await page.goto(APP + "/");
  await page.getByRole("button", { name: "Orders" }).click();
  await page.getByRole("button", { name: "New order" }).click();
  await page.getByRole("searchbox", { name: "Search products" }).fill(sfx);
  await page.getByText("POVU Safi dish liquid 500 ml").waitFor();
  check("ERP catalogue with the account's prices", await page.getByText("KES 150.00").isVisible() && await page.getByText("KES 220.00").isVisible());
  const qty = page.getByLabel("Quantity");
  await qty.nth(0).fill("12");   // sorted by name: AllClean, Safi
  await qty.nth(1).fill("40");
  await page.getByRole("heading", { name: "Cart (2)" }).waitFor();
  await page.getByRole("button", { name: "Review order" }).click();
  await page.getByRole("heading", { name: "Check your order" }).waitFor();
  check("server quote: 12 x 220 + 40 x 150 = KES 8,640.00", await page.getByText("Total: KES 8,640.00").isVisible());
  if (shots) await page.screenshot({ path: `${shots}/T002_connect_order_review.png` });
  const submit = page.getByRole("button", { name: "Place order" });
  await submit.dblclick();
  await page.getByRole("heading", { name: /Order placed:/ }).waitFor();
  const placed = (await page.getByRole("heading", { name: /Order placed:/ }).textContent()).replace("Order placed:", "").trim();
  check(`ERP order number shown (${placed}), status DRAFT shown as "Waiting for confirmation" until POVU confirms`, /^WEB-/.test(placed) && await page.getByText("Status: Waiting for confirmation").isVisible());
  if (shots) await page.screenshot({ path: `${shots}/T002_connect_order_placed.png` });
  await page.getByRole("button", { name: "My orders" }).click();
  await page.getByText(placed).waitFor();
  check("one order in My orders, even after a double tap", (await page.locator(".order-list li").count()) === 1);
  check(`${posts.length} submit request(s) for one order`, posts.length >= 1);

  await page.getByRole("button", { name: new RegExp(placed) }).click();   // order detail
  await page.getByRole("heading", { name: placed }).waitFor();
  check("order progress: Received is the current step, expected date shown",
    (await page.locator('.stages li[aria-current="step"]').textContent()) === "Received" && await page.getByText(/^Expected: \d{4}-\d{2}-\d{2}$/).isVisible());
  if (shots) await page.screenshot({ path: `${shots}/T002_connect_order_detail.png` });
  await page.getByRole("button", { name: "Order again" }).click();
  await page.getByRole("heading", { name: "Cart (2)" }).waitFor();
  await page.getByRole("button", { name: "Review order" }).click();
  await page.getByRole("heading", { name: "Check your order" }).waitFor();
  check("order again: new cart, ERP quote at today's prices", await page.getByText("Total: KES 8,640.00").isVisible());

  const tok = me.accessToken;
  // a tapped order notice (/?order=<id>) opens that order
  const oid = (await api(tok, "GET", "/erp-api/api/v1/portal-self/orders", undefined, APP)).json.find((o) => o.order_no === placed).id;
  await page.goto(`${APP}/?order=${oid}`);
  await page.getByRole("heading", { name: placed }).waitFor();
  check("order link from a notice opens the order", new URL(page.url()).search === "");
  // chat action: from a conversation, "New order" opens the same ordering flow (a chat message is never an order)
  const room = (await api(tok, "POST", "/_matrix/client/v3/createRoom", { preset: "private_chat", name: `Duka Bora orders ${sfx}` })).json.room_id;
  await page.goto(`${APP}/?room=${encodeURIComponent(room)}`);
  await page.getByRole("button", { name: "More options" }).click();
  await page.getByRole("menuitem", { name: "New order" }).click();
  await page.getByRole("searchbox", { name: "Search products" }).waitFor();
  check("chat action New order opens an empty cart in Orders", await page.getByRole("heading", { name: "Cart (0)" }).isVisible());
  await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(room)}`, { purge: true });
  const inv = await fetch(`${APP}/erp-api/api/v1/portal-self/invoices`, { headers: { Authorization: `Bearer ${tok}` } });
  check("proxy does not pass non-ordering ERP routes (app page, not ERP JSON)", !(inv.headers.get("content-type") || "").includes("json"));
  check("ERP itself refuses the session outside ordering", (await api(tok, "GET", "/api/v1/portal-self/invoices", undefined, env.ERP_DIRECT)).status === 401);
  check("a made-up token is refused", (await api("nope", "GET", "/erp-api/api/v1/portal-self/catalog", undefined, APP)).status === 401);
} catch (e) {
  if (page && env.E2E_DEBUG) await page.screenshot({ path: env.E2E_DEBUG });
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  if (me) await api(me.accessToken, "POST", "/_matrix/client/v3/logout", {});
  await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
