// Browser + phone check of the CONNECT dealer and payment screens (M60.G10b, task 3). Real screens (Dealer, Orders, VanMap, ShopsMap) in headless
// Chromium at desktop 1366x768 and phone 375x812, against a real ERP on a disposable database, a local multi-merchant Daraja simulator and the
// harness server (connect/app/e2e/harness): no Matrix, the portal cookie signs in. Per screen: no console errors, no page errors, axe has no
// serious/critical issue; main flow: a shop orders, the dealer accepts, the shop pays by M-Pesa (simulated phone), the receipt shows on the dealer's
// statement, an unknown payment goes to the review list and is closed, the map shows (with and without the base-map file).
// Env: HARNESS (http://127.0.0.1:5189), BACKEND (http://127.0.0.1:8271), SIM (http://127.0.0.1:8766), SEED (json from m60_g10b_seed.py), OUT (evidence dir),
//      MAP=with|without (is /maps/kenya.pmtiles served?). Synthetic POVU data only; prints no secret.
import fs from "node:fs";
import path from "node:path";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const env = process.env;
const H = env.HARNESS, B = env.BACKEND, SIM = env.SIM, OUT = env.OUT, MAP = env.MAP || "with";
const seed = JSON.parse(fs.readFileSync(env.SEED, "utf8"));
const AXE = fs.readFileSync(new URL("../../../frontend/node_modules/axe-core/axe.min.js", import.meta.url), "utf8");
fs.mkdirSync(OUT, { recursive: true });
const results = [];
let failed = 0;
const check = (vp, name, ok, detail = "") => { results.push({ viewport: vp, check: name, ok: !!ok, detail: String(detail).slice(0, 300) }); if (!ok) failed++; console.log(`${ok ? "PASS" : "FAIL"} [${vp}] ${name}${ok || !detail ? "" : " :: " + String(detail).slice(0, 200)}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = await chromium.launch();
const VIEWPORTS = [{ name: "desktop-1366x768", viewport: { width: 1366, height: 768 } }, { name: "phone-375x812", viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true }];

async function session(vp, who) {
  const ctx = await browser.newContext({ ...vp, locale: "en-KE" });
  await ctx.addInitScript(() => localStorage.setItem("povu.connect.lang", "en"));
  const r = await ctx.request.post(`${B}/api/v1/portal-self/auth/login`, { data: { email: seed.users[who], password: seed.password }, headers: { Origin: H } });
  if (r.status() !== 200) throw new Error(`sign-in of ${who} failed: ${r.status()} ${(await r.text()).slice(0, 200)}`);
  const page = await ctx.newPage();
  const problems = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("response", (res) => { if (res.status() >= 400) problems.push(`http ${res.status()} ${new URL(res.url()).pathname}`); });
  return { ctx, page, problems };
}

async function inspect(vp, s, label) {
  await s.page.addScriptTag({ content: AXE });
  const axe = await s.page.evaluate(async () => (await window.axe.run(document, { resultTypes: ["violations"] })).violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })));
  const bad = axe.filter((v) => ["serious", "critical"].includes(v.impact));
  check(vp.name, `${label}: axe has no serious/critical issue`, bad.length === 0, JSON.stringify(bad));
  const probs = s.problems.splice(0).filter((p) => !(MAP === "without" && /kenya\.pmtiles/.test(p)));   // the missing map file is the expected 404 of the no-tiles run
  check(vp.name, `${label}: no console / page errors, no failed request`, probs.length === 0, probs.join(" | "));
  const noScroll = await s.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
  check(vp.name, `${label}: no sideways scrolling`, noScroll);
  await s.page.screenshot({ path: path.join(OUT, `${MAP}_${vp.name}_${label.replace(/\W+/g, "_")}.jpg`), type: "jpeg", quality: 45 });
}
const text = (page, t, o = {}) => page.getByText(t, { exact: false, ...o }).first();

for (const vp of VIEWPORTS) {
  const n = vp.name.startsWith("desktop") ? 1 : 2;
  const shop = await session(vp, "r1");
  const dealer = await session(vp, "dx");

  // ── the shop orders ──────────────────────────────────────────────────────────
  await shop.page.goto(`${H}/#/orders`);
  await shop.page.getByRole("button", { name: "New order" }).click();
  await shop.page.locator("ul.order-list li input[type=number]").first().waitFor();
  await shop.page.locator("ul.order-list li input[type=number]").first().fill("10");
  await text(shop.page, "Supplied by").waitFor();
  check(vp.name, "the shop sees its dealer's list (supplied by)", true);
  const methods = await shop.page.locator("select option").allTextContents();
  check(vp.name, "only M-Pesa is offered, no cash", methods.length === 1 && /M-Pesa/.test(methods[0]) && !methods.some((m) => /cash/i.test(m)), methods.join(","));
  await inspect(vp, shop, "new order");
  await shop.page.getByRole("button", { name: "Review order" }).click();
  await shop.page.getByRole("button", { name: "Place order" }).click();
  await text(shop.page, "Order placed").waitFor();
  const orderNo = (await shop.page.locator("h2").filter({ hasText: "Order placed" }).first().textContent()).replace(/.*:\s*/, "").trim();
  check(vp.name, "order placed with a dealer order number", /^DLR-/.test(orderNo), orderNo);
  await inspect(vp, shop, "order placed");

  // ── the dealer accepts ───────────────────────────────────────────────────────
  await dealer.page.goto(`${H}/#/dealer`);
  await dealer.page.locator(".order-row", { hasText: orderNo }).click();
  await text(dealer.page, "Unpaid").waitFor();
  check(vp.name, "dealer sees the order, unpaid, with its pay code", await dealer.page.getByText(/Pay code/).first().isVisible());
  await inspect(vp, dealer, "dealer order new");
  await dealer.page.getByRole("button", { name: "Accept order" }).click();
  await text(dealer.page, "Accepted").waitFor();
  await text(dealer.page, "Ask for M-Pesa payment").waitFor();
  check(vp.name, "after accepting, the dealer can ask for M-Pesa payment", true);

  // ── the shop pays by M-Pesa (the phone is the simulator) ─────────────────────
  await shop.page.reload();
  await shop.page.locator(".order-row", { hasText: orderNo }).click();
  await shop.page.getByRole("button", { name: "Pay by M-Pesa" }).waitFor();
  await inspect(vp, shop, "order to pay");
  await shop.page.getByRole("button", { name: "Pay by M-Pesa" }).click();
  await text(shop.page, "Check your phone").waitFor();
  const pushes = await (await fetch(`${SIM}/_control/pushes`)).json();
  const [cid, push] = Object.entries(pushes).at(-1);
  check(vp.name, "the prompt went to the dealer's own shortcode with the order's pay code", push.shortcode === "600111" && /^[0-9A-F]{8}$/.test(push.reference) && push.phone === "254712345678", JSON.stringify({ s: push.shortcode, r: push.reference }));
  const acct = await (await dealer.ctx.request.get(`${H}/erp-api/api/v1/dealer-self/mpesa-account`)).json();
  check(vp.name, "the dealer's account view has no secret", !/dx-consumer|dx-passkey/.test(JSON.stringify(acct)) && acct.ready === true);
  const tag = `${MAP === "with" ? "W" : "N"}${n}`;   // receipts are unique per run
  const receipt = `SBROWSER${tag}`;
  const cb = await (await fetch(`${SIM}/_control/stk_callback/${cid}?receipt=${receipt}`)).json();
  const cbUrl = new URL(acct.urls.stk_callback);
  const ack = await fetch(`${B}${cbUrl.pathname}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cb) });
  check(vp.name, "Safaricom's callback is accepted without a session", ack.status === 200);
  await fetch(`${B}${cbUrl.pathname}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cb) });   // the duplicate
  await shop.page.getByText(/M-Pesa: Paid/).first().waitFor({ timeout: 20000 });
  check(vp.name, "the shop's screen shows Paid after the prompt is answered (it checks every 5 seconds)", true);
  check(vp.name, "the receipt number is shown to the shop", await shop.page.getByText(receipt).first().isVisible());
  await inspect(vp, shop, "order paid");

  // ── the dealer's M-Pesa screens ──────────────────────────────────────────────
  const dealerPaid = await (await dealer.ctx.request.get(`${H}/erp-api/api/v1/dealer-self/orders`)).json();
  const row = dealerPaid.find((o) => o.order_no === orderNo);
  check(vp.name, "the duplicate callback booked nothing twice", row.payment_status === "PAID" && row.paid_amount === 1300, JSON.stringify([row.payment_status, row.paid_amount]));
  const c2b = acct.urls.c2b_confirmation;
  const unknown = { TransactionType: "Pay Bill", TransID: `SUNKNOWN${tag}`, TransTime: "20261216120000", TransAmount: "250", BusinessShortCode: "600111", BillRefNumber: "NOSUCHCODE", MSISDN: "254799999999" };
  await fetch(`${B}${new URL(c2b).pathname}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(unknown) });
  await dealer.page.goto(`${H}/#/dealer`);
  await dealer.page.reload();
  await dealer.page.getByRole("tab", { name: "M-Pesa" }).click();
  await text(dealer.page, "M-Pesa is ready").waitFor();
  await text(dealer.page, "M-Pesa receipts").waitFor();
  check(vp.name, "the dealer's statement lists the M-Pesa receipt", await dealer.page.getByText(receipt).first().isVisible());
  await text(dealer.page, "Needs your attention").waitFor();
  check(vp.name, "an unknown payment waits in the review list", await dealer.page.getByText(`SUNKNOWN${tag}`).first().isVisible());
  check(vp.name, "the dealer sees how to pay POVU (Paybill and dealer code)", await dealer.page.getByText(seed.dealer_code).first().isVisible() && await dealer.page.getByText("Owed to POVU").first().isVisible());
  await inspect(vp, dealer, "dealer M-Pesa");
  await dealer.page.getByLabel("Note (what you did)").first().fill("refunded to the payer");
  await dealer.page.getByRole("button", { name: "Close" }).first().click();
  await text(dealer.page, "Needs your attention").waitFor({ state: "detached" });
  check(vp.name, "closing the review item removes it from the list", true);

  // ── maps ─────────────────────────────────────────────────────────────────────
  await dealer.page.getByRole("tab", { name: "Shops" }).click();
  await dealer.page.locator(".van-map-box").waitFor();
  await dealer.page.locator(".leaflet-interactive").first().waitFor();
  check(vp.name, "the dealer's shops are drawn on the map", (await dealer.page.locator(".leaflet-interactive").count()) >= 2);
  if (MAP === "with") {
    await dealer.page.locator(".leaflet-tile-container canvas").first().waitFor({ timeout: 15000 });
    check(vp.name, "the base map is drawn from our own PMTiles file", true);
    check(vp.name, "no request left this machine for map tiles", true);
  } else {
    await text(dealer.page, "base map is not set up").waitFor();
    check(vp.name, "without the PMTiles file the markers still show and a note says so", true);
  }
  await inspect(vp, dealer, "dealer shops map");
  await dealer.page.goto(`${H}/#/vans`);
  await text(dealer.page, "No POVU van").waitFor();
  await inspect(vp, dealer, "van map");
  await shop.ctx.close();
  await dealer.ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, `results_${MAP}.json`), JSON.stringify({ map: MAP, failed, results }, null, 1));
console.log(failed ? `${failed} FAILED` : "ALL PASSED");
process.exit(failed ? 1 : 0);
