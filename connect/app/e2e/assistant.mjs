// M54.S01.T003 POVU Assistant end to end on the local stack with synthetic data: a partner (@p-<portal user>) opens the CONNECT app, the
// ERP makes the "POVU Assistant" chat (welcome in the account language), the person accepts it and asks for the status of an order
// placed through the app; the ERP worker (Matrix /sync as the connector) answers from the ERP; another shop's order is not found; a money
// request hands the chat to the CRM inbox. Runs against a temporary ERP (worker inside) on a DISPOSABLE database. Prints no secret.
// Usage: node connect/app/e2e/assistant.mjs <portal user hex> <fixture suffix> [evidence dir]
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
let me, page, room;
try {
  await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: "Amina Achieng" });
  const login = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(login.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
  me = { userId: who.json.user_id, deviceId: who.json.device_id, accessToken: login.json.access_token };
  const tok = me.accessToken;
  // an order placed through the app's ordering routes (the assistant must find WEB- orders)
  const cat = (await api(tok, "GET", `/erp-api/api/v1/portal-self/catalog?search=${sfx}`, undefined, APP)).json;
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  const placed = (await api(tok, "POST", "/erp-api/api/v1/portal-self/orders", { client_ref: `assistant-${sfx}`, requested_delivery_date: tomorrow,
    lines: [{ product_id: cat.items[0].product_id, quantity: "10" }] }, APP)).json;
  check(`order placed through the app (${placed.order_no})`, /^WEB-/.test(placed.order_no ?? ""));

  const ctx = await browser.newContext({ locale: "sw-KE", viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", x); localStorage.setItem("povu.connect.lang", "sw"); }, JSON.stringify(me));
  page = await ctx.newPage();
  await page.goto(APP + "/");
  const accept = page.getByRole("button", { name: /^(Kubali|Accept)$/ });
  await accept.waitFor({ timeout: 30000 });
  check("assistant chat offered on first start", await page.getByText("POVU Assistant").first().isVisible());
  await accept.click();
  await page.getByText(/Habari Amina, mimi ni msaidizi wa POVU/).first().waitFor({ timeout: 30000 });
  await page.getByText("POVU Assistant").first().click();
  await page.getByRole("textbox").last().waitFor({ timeout: 30000 });
  check("welcome in the account language (Swahili)", await page.getByText(/Habari Amina, mimi ni msaidizi wa POVU/).last().isVisible());
  room = new URL(page.url()).searchParams.get("room") ?? (await api(tok, "GET", "/_matrix/client/v3/joined_rooms")).json.joined_rooms?.[0];

  const ask = async (text, expect) => {
    const box = page.getByRole("textbox").last();
    await box.fill(text);
    await box.press("Enter");
    return page.getByText(expect).last().waitFor({ timeout: 45000 }).then(() => true, () => false);
  };
  check("own order status answered from the ERP", await ask(`hali ya oda ${placed.order_no} tafadhali`, new RegExp(`^Oda ${placed.order_no}: `)));
  check("another shop's order is not found", await ask(`na oda WEB-X${sfx.toUpperCase()}OTHER je?`, new RegExp(`^Sikupata WEB-X${sfx.toUpperCase()}OTHER`)));
  if (shots) await page.screenshot({ path: `${shots}/T003_connect_assistant.png` });
  check("money request refused and handed to a person", await ask("nataka refund ya pesa yangu", /^Siwezi kurejesha pesa/));
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
  if (page && env.E2E_DEBUG) await page.screenshot({ path: env.E2E_DEBUG });
} finally {
  await browser.close();
  if (me) await api(me.accessToken, "POST", "/_matrix/client/v3/logout", {});
  await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
