// M54.S02.T001 order chain end to end on the local stack with synthetic data: a partner places an order in the POVU CONNECT app, staff
// confirm / allocate / pick / dispatch it and plan a trip through the real ERP API, the driver starts the trip and delivers with a
// proof of delivery through the field API; at each step the partner's order detail (phone size) shows the progress and the ERP connector's
// notices arrive in the partner's CONNECT business room; another shop's partner cannot read the order. Temporary ERP (worker inside) on a
// DISPOSABLE database behind the CONNECT proxy. Prints no secret.
// CHAIN_DESKTOP=1 runs at desktop size (1366x900) instead of phone size.
// CHAIN_STAFF_UI=<ERP web app origin> makes the dispatcher confirm, allocate and create the shipment on the real ERP screens.
// CHAIN_FROM_CHAT=1 starts from the chat: the partner asks the POVU Assistant (ERP worker) for the order, opens the draft link it answers
// with, and places the order from that cart.
// Usage: node connect/app/e2e/chain.mjs <portal user hex> <fixture suffix> <other partner hex> [evidence dir]   (CHAIN_SECRETS = fixture file)
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const [hex, sfx, hex2, shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448", ERP = "http://127.0.0.1:18054";
const here = dirname(fileURLToPath(import.meta.url)), repo = resolve(here, "../../..");
const secrets = JSON.parse(readFileSync(env.CHAIN_SECRETS, "utf8"));
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const api = async (token, method, path, body, base = HS) => {
  const r = await fetch(base + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
// ERP staff / driver: real login (cookie session), then JSON or multipart calls
const login = async ([username, password]) => {
  const r = await fetch(`${ERP}/api/v1/auth/login`, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ username, password }) });
  const cookie = r.headers.getSetCookie().map((c) => c.split(";")[0]).join("; ");
  return { status: r.status, cookie };
};
const erp = async (who, method, path, body) => {
  const form = body instanceof FormData;
  const r = await fetch(ERP + "/api/v1" + path, { method, headers: { Cookie: who.cookie, ...(body && !form ? { "Content-Type": "application/json" } : {}) }, body: form ? body : body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
const mxOf = (h) => `@p-${h}:connect.povu-demo.test`;   // server_name in connect/synapse/homeserver.yaml
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
const browser = await chromium.launch();
const users = {};   // mx -> { userId, deviceId, accessToken }
let page, rooms = [];
const makeUser = async (h, name) => {
  const mx = mxOf(h);
  let lg, who;
  for (let i = 0; i < 5; i++) {   // Synapse may answer the login before the account is visible
    const put = await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: name });
    if (put.status >= 300) console.log(`PUT ${h.slice(0, 6)} ${put.status} ${JSON.stringify(put.json)}`);
    lg = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
    who = await api(lg.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
    if (who.status === 200) break;
    await sleep(1000);
  }
  if (who.status !== 200) console.log(`user ${h.slice(0, 6)}: login ${lg.status}, whoami ${who.status} ${JSON.stringify(who.json)}`);
  users[mx] = { userId: who.json.user_id, deviceId: who.json.device_id, accessToken: lg.json.access_token };
  return users[mx];
};
try {
  const me = await makeUser(hex, "Amina Achieng"), other = await makeUser(hex2, "Baraka Otieno");
  check("two synthetic partner sessions (@p-<portal user>)", me.userId === mxOf(hex) && other.userId === mxOf(hex2));
  const tok = me.accessToken;

  // the customer's business room is made by the ERP connector once the partner exists (the worker loop does this every 5 minutes)
  const sync = spawnSync("python", [resolve(here, "chain_fixture.py"), "sync"], { env: { ...env, PYTHONPATH: resolve(repo, "backend"), PYTHONIOENCODING: "utf-8" }, cwd: resolve(repo, "backend"), encoding: "utf8" });
  check("ERP connector made the customer's business room (room sync pass)", sync.status === 0 && /'created': [12]/.test(sync.stdout));
  let room;
  for (let i = 0; i < 20 && !room; i++) {
    const s = await api(tok, "GET", "/_matrix/client/v3/sync?timeout=0");
    room = Object.keys(s.json.rooms?.invite ?? {})[0] ?? (await api(tok, "GET", "/_matrix/client/v3/joined_rooms")).json.joined_rooms?.[0];
    if (!room) await sleep(1000);
  }
  if (room) { await api(tok, "POST", `/_matrix/client/v3/join/${encodeURIComponent(room)}`, {}); rooms.push(room); }
  check("partner invited to the business room and joined", !!room);

  const ctx = await browser.newContext({ locale: "en-US", viewport: env.CHAIN_DESKTOP ? { width: 1366, height: 900 } : { width: 390, height: 844 } });   // phone by default, CHAIN_DESKTOP=1 for desktop
  await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", x); localStorage.setItem("povu.connect.lang", "en"); }, JSON.stringify(me));
  page = await ctx.newPage();
  const shot = async (stage) => { if (shots) await page.screenshot({ path: `${shots}/S02_gate_chain_${secrets.account === "CUSTOMER" ? "" : secrets.account.toLowerCase() + "_"}${env.CHAIN_DESKTOP ? "desktop_" : ""}${env.CHAIN_FROM_CHAT ? "chat_" : ""}${stage}.png` }); };
  const step = () => page.locator('.stages li[aria-current="step"]').textContent();

  // a) partner orders in the app (CHAIN_FROM_CHAT: from the assistant's draft link)
  if (env.CHAIN_FROM_CHAT) {
    const ar = await api(tok, "POST", "/erp-api/api/v1/portal-self/assistant", {}, APP);
    check("POVU Assistant chat opened by the ERP", ar.status === 200 && ar.json.room_id);
    const aroom = ar.json.room_id;
    rooms.push(aroom);
    await api(tok, "POST", `/_matrix/client/v3/join/${encodeURIComponent(aroom)}`, {});
    await api(tok, "PUT", `/_matrix/client/v3/rooms/${encodeURIComponent(aroom)}/send/m.room.message/chain${Date.now()}`,
      { msgtype: "m.text", body: `Nataka oda: 12 x POVU-SAFI-500-${sfx}` });
    let link;
    for (let i = 0; i < 45 && !link; i++) {   // the assistant worker answers from its own /sync loop
      const msgs = await api(tok, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(aroom)}/messages?dir=b&limit=10`);
      const body = (msgs.json.chunk ?? []).map((e) => e.content?.body ?? "").find((b) => b.includes("?cart="));
      link = body?.match(/https?:\/\/\S+\?cart=\S+/)?.[0];
      if (!link) await sleep(1000);
    }
    check("assistant answered with a draft link priced by the ERP", !!link && link.startsWith(APP));
    await page.goto(link ?? APP + "/");
  } else {
    await page.goto(APP + "/");
    await page.getByRole("button", { name: "Orders" }).click();
    await page.getByRole("button", { name: "New order" }).click();
    await page.getByRole("searchbox", { name: "Search products" }).fill(sfx);
    await page.getByText("POVU Safi dish liquid 500 ml").waitFor();
    await page.getByLabel("Quantity").first().fill("12");
  }
  await page.getByRole("heading", { name: "Cart (1)" }).waitFor();
  await page.getByRole("button", { name: "Review order" }).click();
  await page.getByRole("heading", { name: "Check your order" }).waitFor();
  const total = (12 * secrets.unit_price).toLocaleString("en-US", { minimumFractionDigits: 2 });
  check(`${secrets.account} server quote: 12 x ${secrets.unit_price} = KES ${total}`, await page.getByText(`Total: KES ${total}`).isVisible());
  await page.getByRole("button", { name: "Place order" }).click();
  await page.getByRole("heading", { name: /Order placed:/ }).waitFor();
  const placed = (await page.getByRole("heading", { name: /Order placed:/ }).textContent()).replace("Order placed:", "").trim();
  check(`order placed in the app (${placed})`, /^WEB-/.test(placed));
  const oid = (await api(tok, "GET", "/erp-api/api/v1/portal-self/orders", undefined, APP)).json.find((o) => o.order_no === placed)?.id;
  const show = async () => { await page.goto(`${APP}/?order=${oid}`); await page.getByRole("heading", { name: placed }).waitFor(); await sleep(400); };
  await page.getByRole("button", { name: "My orders" }).click();
  await page.getByRole("button", { name: new RegExp(placed) }).click();
  await page.getByRole("heading", { name: placed }).waitFor();
  check("progress: Received", (await step()) === "Received");
  await shot("received");

  // b) staff: confirm, allocate, ship, pick, dispatch, plan the trip (real ERP API, real login)
  const staff = await login(secrets.staff), drv = await login(secrets.driver);
  check("staff and driver ERP logins", staff.status === 200 && !!staff.cookie && drv.status === 200 && !!drv.cookie);
  // CHAIN_STAFF_UI=<ERP web app origin>: the dispatcher confirms, allocates and creates the shipment by clicking the real ERP screens
  let staffPage, staffCtx;
  const ui = env.CHAIN_STAFF_UI;
  if (ui) {
    staffCtx = await browser.newContext({ locale: "en-US", viewport: { width: 1440, height: 900 } });
    staffPage = await staffCtx.newPage();
    await staffPage.goto(`${ui}/login`);
    await staffPage.getByLabel("Username").fill(secrets.staff[0]);
    await staffPage.getByLabel("Password").fill(secrets.staff[1]);
    await staffPage.getByTestId("login-submit").click();
    await staffPage.waitForURL(/\/dashboard/, { timeout: 120000 });
    await staffPage.goto(`${ui}/dashboard/sales/orders/${oid}`);
    await staffPage.getByRole("button", { name: "Confirm", exact: true }).click({ timeout: 120000 });
    await staffPage.getByRole("button", { name: "Allocate Stock" }).waitFor({ timeout: 30000 });
    if (shots) await staffPage.screenshot({ path: `${shots}/S02_gate_erp_staff_confirmed.png` });
  }
  const conf = ui ? (await erp(staff, "GET", `/sales/orders/${oid}`)) : await erp(staff, "POST", `/sales/orders/${oid}/confirm`);
  check(`staff confirmed the order${ui ? " (ERP screen)" : ""}`, conf.status === 200 && conf.json.status === "CONFIRMED");
  await show();
  check("progress: Confirmed", (await step()) === "Confirmed");
  await shot("confirmed");

  let alloc, ship;
  if (ui) {
    await staffPage.getByRole("button", { name: "Allocate Stock" }).click();
    await staffPage.getByRole("dialog").getByLabel("Warehouse").selectOption({ label: "POVU finished goods Nairobi" });
    await staffPage.getByRole("dialog").getByRole("button", { name: "Allocate", exact: true }).click();
    await staffPage.getByText("Stock allocated").first().waitFor({ timeout: 30000 });   // the screen's success toast
    alloc = await erp(staff, "GET", `/sales/orders/${oid}`);
    await staffPage.getByRole("button", { name: "Create Shipment" }).click();
    const dlg = staffPage.getByRole("dialog");
    await dlg.getByLabel("Shipment No").fill(`SH-${sfx.toUpperCase()}`);
    await dlg.getByLabel("Warehouse").selectOption({ label: "POVU finished goods Nairobi" });
    await dlg.getByRole("button", { name: "Create Shipment" }).click();
    await staffPage.waitForURL(/\/dashboard\/sales\/shipments\/[0-9a-f-]{36}/, { timeout: 60000 });
    await staffPage.getByText(`SH-${sfx.toUpperCase()}`).first().waitFor({ timeout: 120000 });   // the new shipment's page
    if (shots) await staffPage.screenshot({ path: `${shots}/S02_gate_erp_staff_shipment.png` });
    ship = await erp(staff, "GET", `/sales/shipments/${staffPage.url().split("/").pop()}`);
    ship.status = ship.status === 200 ? 201 : ship.status;
  } else {
    alloc = await erp(staff, "POST", `/sales/orders/${oid}/allocate`, { warehouse_id: secrets.warehouse_id });
  }
  check(`allocated from the finished-goods warehouse${ui ? " (ERP screen)" : ""}`, alloc.status === 200 && alloc.json.status === "ALLOCATED");
  const so = (await erp(staff, "GET", `/sales/orders/${oid}`)).json;
  if (!ui) ship = await erp(staff, "POST", "/sales/shipments/", { shipment_no: `SH-${sfx.toUpperCase()}`, so_id: oid, warehouse_id: secrets.warehouse_id, scheduled_date: secrets.today,
    lines: so.lines.map((l) => ({ so_line_id: l.id, product_id: l.product_id, quantity: l.ordered_quantity })) });
  check(`shipment created with the order's lines${ui ? " (ERP screen)" : ""}`, ship.status === 201 && ship.json.lines?.length === so.lines.length);
  const sid = ship.json.id;
  if (staffCtx) await staffCtx.close();
  const pick = await erp(staff, "POST", `/sales/shipments/${sid}/start-picking`);
  let picked = pick.status === 200;
  for (const l of ship.json.lines ?? []) picked &&= (await erp(staff, "POST", `/sales/shipments/${sid}/lines/${l.id}/pick`)).status === 200;
  check("picking started and every line picked", picked);
  await show();
  check("progress: Being prepared", (await step()) === "Being prepared");
  await shot("preparing");

  const disp = await erp(staff, "POST", `/sales/shipments/${sid}/dispatch`, {});
  check("shipment dispatched (stock issued)", disp.status === 200 && disp.json.status === "DISPATCHED");
  const logins = (await erp(staff, "GET", "/delivery/driver-logins")).json;
  const driver = Array.isArray(logins) && logins.find((d) => d.name === secrets.driver_name);
  check("driver listed among the trip's possible drivers (active SalesRep login)", !!driver);
  const trip = await erp(staff, "POST", "/delivery/trips", { trip_no: `TR-${sfx.toUpperCase()}`, trip_date: secrets.today, vehicle_type: "MOTORBIKE", driver_user_id: driver?.id,
    orders: [{ shipment_id: sid, delivery_sequence: 1 }] });
  check("delivery trip created for the driver", trip.status === 201 && trip.json.order_count === 1);

  // c) driver: my trips, start, deliver with a proof of delivery
  const mine = (await erp(drv, "GET", "/field/trips")).json;
  const t = Array.isArray(mine) && mine.find((x) => x.id === trip.json.id);
  check("driver sees the trip with the shop's stop in the field app", !!t && t.stops.length === 1 && t.stops[0].order_no === placed);
  const start = await erp(drv, "POST", `/field/trips/${t.id}/start`);
  check("driver started the trip", start.status === 200 && start.json.status === "IN_TRANSIT");
  await show();
  check("progress: On the way", (await step()) === "On the way");
  check("estimated arrival shown while in transit", await page.getByText(/^Estimated arrival: /).isVisible());
  check("stops before the shop's stop shown", await page.getByText(/^\d+ stop\(s\) before yours$/).isVisible());
  await shot("on_the_way");

  const form = new FormData();
  form.set("received_by", "Amina Achieng"); form.set("lat", "-1.2833"); form.set("lng", "36.8833");
  form.set("signature", new Blob([PNG], { type: "image/png" }), "signature.png");
  const dlv = await erp(drv, "POST", `/field/trip-orders/${t.stops[0].id}/deliver`, form);
  check("driver delivered with signature and GPS (proof of delivery)", dlv.status === 201 && dlv.json.status === "DELIVERED");
  const shipNow = (await erp(staff, "GET", `/sales/shipments/${sid}`)).json;
  check("shipment is DELIVERED in the ERP", shipNow.status === "DELIVERED");
  const invs = (await erp(staff, "GET", `/sales/invoices/?customer_id=${so.customer_id}`)).json;
  check("invoice issued on delivery", Array.isArray(invs) && invs.some((i) => i.status === "ISSUED" && i.so_id === oid));
  const fin = await erp(drv, "POST", `/field/trips/${t.id}/finish`);
  check("driver finished the trip", fin.status === 200 && fin.json.status === "COMPLETED");

  // d) partner sees the end state: Delivered + the invoice with Pay
  await show();
  check("progress: Delivered", (await step()) === "Delivered");
  check("delivery time shown", await page.getByText(/^Delivered on: /).isVisible());
  check("invoice line with Pay after delivery", await page.getByText(/^Invoice INV-/).isVisible() && await page.getByRole("button", { name: "Pay" }).isVisible());
  await shot("delivered");

  // e) the ERP connector's notices in the partner's business room
  const want = [[/Order WEB-\S+ is confirmed\./, "order confirmed"], [/Delivery \S+ \(WEB-\S+\) is on the way\./, "delivery on the way"],
    [/Delivery \S+ \(WEB-\S+\) is delivered\./, "delivery delivered"], [/Invoice INV-\S+ is issued/, "invoice issued"]];
  let bodies = [];
  for (let i = 0; i < 30; i++) {   // up to ~60 s: sent by the ERP's commit hooks
    const m = await api(tok, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(room)}/messages?dir=b&limit=100`);
    bodies = (m.json.chunk ?? []).filter((e) => e.type === "m.room.message" && e.content?.msgtype === "m.notice").map((e) => e.content.body);
    if (want.every(([re]) => bodies.some((b) => re.test(b)))) break;
    await sleep(2000);
  }
  for (const [re, label] of want) check(`CONNECT notice from the ERP: ${label}`, bodies.some((b) => re.test(b)));
  check("notices link to the order in the app (?order=<id>)", bodies.some((b) => b.includes(`?order=${oid}`)));

  // f) cross-account denial
  const own = await api(tok, "GET", `/erp-api/api/v1/portal-self/orders/${oid}`, undefined, APP);
  const denied = await api(other.accessToken, "GET", `/erp-api/api/v1/portal-self/orders/${oid}`, undefined, APP);
  check("owner reads the order detail through the proxy (200)", own.status === 200 && own.json.order_no === placed);
  check(`another shop's partner is refused the order (${denied.status})`, [403, 404].includes(denied.status) && denied.json.order_no === undefined);
  check("another shop's list holds none of it", !((await api(other.accessToken, "GET", "/erp-api/api/v1/portal-self/orders", undefined, APP)).json ?? []).some?.((o) => o.id === oid));

  // g) what the ERP database holds for the order: records, stock movement, the CONNECT outbox and the audit trail
  const ins = spawnSync("python", [resolve(here, "chain_fixture.py"), "inspect", oid], { env: { ...env, PYTHONPATH: resolve(repo, "backend"), PYTHONIOENCODING: "utf-8" }, cwd: resolve(repo, "backend"), encoding: "utf8" });
  const db = JSON.parse(ins.stdout.trim().split("\n").pop());
  console.log(`  DB order ${db.order.status} source ${db.order.source}; shipments ${db.shipments}; invoices ${JSON.stringify(db.invoices)}; stock moved ${db.stock_moved}; outbox ${db.events.map((e) => e[0].split(":")[0] + ":" + e[0].split(":")[2] + "=" + e[1]).join(" ")}; partner trail ${db.partner_trail}; staff trail ${JSON.stringify(db.staff_trail)}`);
  check("DB: the order is the partner's own submission (portal client ref, POVU CONNECT note)", db.order.offline_id?.startsWith("portal:") && db.order.notes?.startsWith("POVU CONNECT order by"));
  check(`DB: distributor link ${secrets.account === "DISTRIBUTOR" ? "set" : "empty"} for a ${secrets.account} account`, (secrets.account === "DISTRIBUTOR") === !!db.order.distributor_id);
  check("DB: one shipment, DELIVERED", JSON.stringify(db.shipments) === '["DELIVERED"]');
  check("DB: one invoice, issued", db.invoices.length === 1 && db.invoices[0][0] === "ISSUED");
  check("DB: proof of delivery with signature and GPS", db.pod.length === 1 && db.pod[0].signature && db.pod[0].gps);
  check("DB: 12 units issued from stock", db.stock_moved === 12);
  check("DB: CONNECT outbox rows all sent", db.events.length >= 4 && db.events.every((e) => e[1] === "sent"));
  check("DB: the partner's submission is in the portal activity trail", db.partner_trail.includes("SUBMIT_ORDER"));
  check("DB: each staff step names who did it (confirm, shipment, invoice, POD)", Object.values(db.staff_trail).every(Boolean));
} catch (e) {
  if (page && env.E2E_DEBUG) await page.screenshot({ path: env.E2E_DEBUG });
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  for (const [mx, u] of Object.entries(users)) {
    const j = (await api(u.accessToken, "GET", "/_matrix/client/v3/joined_rooms")).json.joined_rooms ?? [];
    rooms.push(...j, ...Object.keys((await api(u.accessToken, "GET", "/_matrix/client/v3/sync?timeout=0")).json.rooms?.invite ?? {}));
    await api(u.accessToken, "POST", "/_matrix/client/v3/logout", {});
    await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
  }
  for (const r of new Set(rooms)) await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(r)}`, { purge: true });
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
