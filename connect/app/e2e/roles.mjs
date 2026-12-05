// Role-aware tabs: a partner (customer/distributor, @p-<portal user id>) gets Orders -> in-app ordering (M54.S01.T002) and no staff Alerts tab;
// staff keep Orders -> ERP sales orders and Alerts. Sessions: partner via an ERP-style JWT login (CONNECT_JWT_SECRET), staff via
// the Synapse admin login of a synthetic test user (CONNECT_ADMIN_URL/TOKEN). Nothing secret is printed.
// Usage: node connect/app/e2e/roles.mjs <partner portal user id hex> <staff matrix id> [evidence dir]   (env from connect/.local/.env)
import { createHmac } from "node:crypto";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [partnerHex, staffId, shots] = process.argv.slice(2);
const env = process.env;
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");

async function partnerSession() {
  const now = Math.floor(Date.now() / 1000);
  const head = b64({ alg: "HS256", typ: "JWT" }), body = b64({ sub: `p-${partnerHex}`, iss: "povu-erp", aud: "povu-connect", iat: now, exp: now + 120 });
  const token = `${head}.${body}.${createHmac("sha256", env.CONNECT_JWT_SECRET).update(`${head}.${body}`).digest("base64url")}`;
  const r = await (await fetch(`${env.CONNECT_ADMIN_URL}/_matrix/client/v3/login`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: "org.matrix.login.jwt", token, initial_device_display_name: "POVU CONNECT e2e" }) })).json();
  return { userId: r.user_id, deviceId: r.device_id, accessToken: r.access_token };
}
async function staffSession() {
  const r = await (await fetch(`${env.CONNECT_ADMIN_URL}/_synapse/admin/v1/users/${encodeURIComponent(staffId)}/login`, { method: "POST",
    headers: { Authorization: `Bearer ${env.CONNECT_ADMIN_TOKEN}`, "Content-Type": "application/json" }, body: "{}" })).json();
  const who = await (await fetch(`${env.CONNECT_ADMIN_URL}/_matrix/client/v3/account/whoami`, { headers: { Authorization: `Bearer ${r.access_token}` } })).json();
  return { userId: who.user_id, deviceId: who.device_id, accessToken: r.access_token };
}

const browser = await chromium.launch();
try {
  for (const [who, session] of [["partner", await partnerSession()], ["staff", await staffSession()]]) {
    const ctx = await browser.newContext({ locale: "en-US", viewport: { width: 375, height: 812 } });
    await ctx.addInitScript((s) => localStorage.setItem("povu.connect.session", s), JSON.stringify(session));
    const page = await ctx.newPage();
    await page.goto("http://localhost:8448/");
    const nav = page.getByRole("navigation", { name: "POVU CONNECT" });
    await nav.getByRole("button", { name: "Orders" }).click();
    const alerts = await nav.getByRole("button", { name: "Alerts" }).count();
    if (who === "partner") {
      check("partner: Orders is in-app ordering (New order), no main ERP app needed",
        await page.getByRole("button", { name: "New order" }).waitFor({ timeout: 30000 }).then(() => true, () => false));
      check("partner: no staff Alerts tab", alerts === 0);
    } else {
      const href = await page.getByRole("link", { name: /^Open/ }).first().getAttribute("href");
      check("staff: Orders opens ERP sales orders", href?.endsWith("/dashboard/sales/orders"));
      check("staff: Alerts tab shown", alerts === 1);
    }
    if (shots) await page.screenshot({ path: `${shots}/T002_tabs_${who}.png` });
    await page.evaluate(async (t) => fetch("/_matrix/client/v3/logout", { method: "POST", headers: { Authorization: `Bearer ${t}` } }), session.accessToken);
    await ctx.close();
  }
} catch (e) {
  check(`no exception (${e.message.split("\n")[0]})`, false);
} finally {
  await browser.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
