// Live van map in POVU CONNECT (owner 2026-12-07, UI check): a customer opens the Vans tab and sees the on-duty POVU vans the ERP
// returns, as labelled markers, and the map refreshes from the ERP. The ERP answer is stubbed in the browser with the exact response
// shape (backend contract: backend/tests/test_m54_connect_van_map_db.py); map tiles are stubbed (no request leaves this machine);
// sign-in is a real local Synapse session. Staff accounts get no Vans tab. Synthetic data, prints no secret.
// Usage: node connect/app/e2e/vanmap.mjs [evidence dir]
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body) => {
  const r = await fetch(HS + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return r.json().catch(() => ({}));
};
const now = new Date().toISOString();
let vans = [{ van_code: "VAN-NBO-01", lat: -1.2921, lng: 36.8219, last_seen_at: now }, { van_code: "VAN-NBO-02", lat: -1.3, lng: 36.79, last_seen_at: now }];
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
const browser = await chromium.launch();
const made = [];
const signIn = async (mx, name) => {
  await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: name });
  const login = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(login.access_token, "GET", "/_matrix/client/v3/account/whoami");
  const me = { userId: who.user_id, deviceId: who.device_id, accessToken: login.access_token };
  made.push({ mx, me });
  const ctx = await browser.newContext({ locale: "en-KE", viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", x); localStorage.setItem("povu.connect.lang", "en"); }, JSON.stringify(me));
  const page = await ctx.newPage();
  const outside = [];
  page.on("request", (r) => { const h = new URL(r.url()).hostname; if (!["localhost", "127.0.0.1"].includes(h) && !h.endsWith(".localhost") && h !== "tile.openstreetmap.org") outside.push(h); });   // tiles are answered by the stub below
  await page.route("**/tile.openstreetmap.org/**", (route) => route.fulfill({ contentType: "image/png", body: PNG }));
  await page.route("**/erp-api/**", (route) => {
    const u = new URL(route.request().url());
    return route.fulfill({ json: u.pathname.endsWith("/vans/live") ? { refresh_seconds: 2, vans } : u.pathname.endsWith("/assistant") ? { room_id: null } : [] });
  });
  await page.goto(APP);
  return { page, outside };
};
try {
  const { page, outside } = await signIn(`@p-${crypto.randomUUID().replaceAll("-", "")}:connect.povu-demo.test`, "Amina Achieng");
  await page.getByRole("button", { name: "Vans" }).click({ timeout: 30000 });
  await page.getByText("Vans on the road now: 2").waitFor({ timeout: 15000 });
  check("both vans are listed as live", true);
  check("markers labelled with the van codes", (await page.locator(".leaflet-tooltip", { hasText: "VAN-NBO-01" }).count()) === 1
    && (await page.locator(".leaflet-tooltip", { hasText: "VAN-NBO-02" }).count()) === 1);
  check("map tiles drawn", (await page.locator(".leaflet-tile-loaded").count()) > 0);
  if (shots) await page.screenshot({ path: `${shots}/connect_van_map.png` });
  vans = [{ ...vans[0], lat: -1.28, lng: 36.83 }];   // one van went off duty, the other moved
  await page.getByText("Vans on the road now: 1").waitFor({ timeout: 10000 });
  check("map refreshes from the ERP (one van left)", (await page.locator(".leaflet-tooltip").count()) === 1);
  vans = [];
  await page.getByText("No POVU van is on the road right now.").waitFor({ timeout: 10000 });
  check("empty state when no van is on the road", true);
  check(`no request left this machine${outside.length ? ` (${[...new Set(outside)].join(", ")})` : ""}`, outside.length === 0);

  const staff = await signIn("@vanmap.staff." + crypto.randomUUID().slice(0, 8) + ":connect.povu-demo.test", "Juma Staff");
  await staff.page.getByRole("button", { name: "Chats" }).waitFor({ timeout: 30000 });
  check("staff get no Vans tab", (await staff.page.getByRole("button", { name: "Vans" }).count()) === 0);
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  for (const { mx, me } of made) {
    if (me.accessToken) await api(me.accessToken, "POST", "/_matrix/client/v3/logout", {});
    await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
  }
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
