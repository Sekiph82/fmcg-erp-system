// M54.S01.T001: background push in a real browser (Chromium) with the real ERP service worker (public/sw.js).
// The push service is a LABELLED LOCAL FIXTURE: Chrome DevTools Protocol ServiceWorker.deliverPushMessage hands the payload the ERP
// encrypted (decrypted by backend/scripts/m54_push_fixture.py) to the service worker, as the browser does after its push service.
// Checks: the page is closed (background), the worker shows the notification with the generic lock-screen text only, and it sends
// the device receipt to the ERP. Usage: node scripts/capture-m54-push-receipt.mjs <fixture.json> [screenshot.png]
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { join } from "node:path";
import { chromium } from "playwright";

const [fixtureFile, shot] = process.argv.slice(2);
const fixture = JSON.parse(readFileSync(fixtureFile, "utf8"));
const PUB = new URL("../public/", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const page0 = `<!doctype html><title>POVU push check</title><body><h1>POVU ERP push check</h1><ul id="n"></ul>
<script>navigator.serviceWorker.register("/sw.js");</script></body>`;
const server = createServer((req, res) => {
  if (req.url === "/") { res.setHeader("Content-Type", "text/html"); return res.end(page0); }
  try {
    const body = readFileSync(join(PUB, decodeURIComponent(req.url.split("?")[0])));
    res.setHeader("Content-Type", req.url.endsWith(".js") ? "text/javascript" : req.url.endsWith(".png") ? "image/png" : "text/html");
    res.end(body);
  } catch { res.statusCode = 404; res.end(); }
}).listen(18055, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const origin = `http://127.0.0.1:${server.address().port}`;

let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const browser = await chromium.launch({ channel: "chromium" });   // new headless: notifications work
try {
  const ctx = await browser.newContext({ locale: "en-US" });
  await ctx.grantPermissions(["notifications"], { origin });
  const page = await ctx.newPage();
  const cdp = await ctx.newCDPSession(page);
  const regs = [];
  cdp.on("ServiceWorker.workerRegistrationUpdated", (e) => regs.push(...e.registrations));
  await cdp.send("ServiceWorker.enable");
  await page.goto(origin + "/");
  await page.evaluate(() => navigator.serviceWorker.ready);
  const reg = regs.find((r) => r.scopeURL.startsWith(origin));
  check("service worker registered", !!reg);
  const viewer = await ctx.newPage();   // keeps the context alive; the app page itself is closed: the push arrives in background
  await page.close();
  const c2 = await ctx.newCDPSession(viewer);
  await c2.send("ServiceWorker.enable");
  await c2.send("ServiceWorker.deliverPushMessage", { origin, registrationId: reg.registrationId, data: JSON.stringify(fixture.payload) });
  await viewer.waitForTimeout(3000);
  await viewer.goto(origin + "/");
  const shown = await viewer.waitForFunction(async () => {
    const r = await navigator.serviceWorker.ready;
    const n = await r.getNotifications();
    return n.length ? JSON.stringify(n.map((x) => ({ title: x.title, body: x.body }))) : false;
  }, null, { timeout: 20000 }).then(async (h) => JSON.parse(await h.jsonValue()), () => []);
  check("worker showed the notification while the app page was closed", shown.length === 1);
  check("lock-screen text is generic (no invoice number, customer or amount)",
    shown[0]?.title === "POVU ERP" && !/SYNTH|Duka|KES/.test(JSON.stringify(shown)));
  await viewer.evaluate((items) => { document.getElementById("n").innerHTML = items.map((i) => `<li><b>${i.title}</b>: ${i.body}</li>`).join(""); }, shown);
  if (shot) await viewer.screenshot({ path: shot });
  await viewer.waitForTimeout(3000);   // receipt POST from the worker
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  server.close();
}
console.log(ok ? "BROWSER PART PASS" : "BROWSER PART FAILED");
process.exit(ok ? 0 : 1);
