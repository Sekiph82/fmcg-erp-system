// M54.S01.T001 POVU CONNECT phone push, end to end on the local stack with synthetic users:
// person A writes in a room -> real Synapse pusher -> real ERP push gateway (temporary uvicorn) -> LABELLED LOCAL push-service fixture
// (push_fixture.py, stands in for the browser vendor) -> the payload is handed to the real CONNECT service worker (CDP
// ServiceWorker.deliverPushMessage, as the browser does after its push service) while B's app page is closed.
// The subscription is registered and the pusher set exactly as src/push.ts does (the browser's own subscribe() needs the vendor's
// push service, which this machine must not reach). M55.S01.T001: a call started by A while B's app is closed pushes the generic call
// text (the app's call push rule, ring tweak) and the tapped link opens B's app with the incoming-call bar. Prints no secret.
// Usage: node connect/app/e2e/push.mjs <staff A mxid> <staff B mxid> <fixture dir> <gateway url as Synapse reaches it> [evidence dir]
import { existsSync, readFileSync } from "node:fs";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [A, B, dir, gateway, shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body, base = HS) => {
  const r = await fetch(base + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
const staff = async (mx) => {
  const r = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(r.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
  return { userId: who.json.user_id, deviceId: who.json.device_id, accessToken: r.json.access_token };
};
const received = () => existsSync(`${dir}/received.jsonl`) ? readFileSync(`${dir}/received.jsonl`, "utf8").trim().split("\n").filter(Boolean).map(JSON.parse) : [];
const fx = JSON.parse(readFileSync(`${dir}/keys.json`, "utf8"));

const browser = await chromium.launch({ channel: "chromium" });   // new headless: notifications work
let a, b, roomId, pusher;
try {
  a = await staff(A); b = await staff(B);
  const s = Date.now().toString(36), secret = `POVU Safi dish liquid 500 ml: 40 cartons for Duka Bora ${s}`;
  roomId = (await api(a.accessToken, "POST", "/_matrix/client/v3/createRoom", { preset: "private_chat", name: `POVU push ${s}`, invite: [b.userId] })).json.room_id;
  await api(b.accessToken, "POST", `/_matrix/client/v3/join/${encodeURIComponent(roomId)}`, {});

  const ctx = await browser.newContext({ locale: "en-US", viewport: { width: 375, height: 812 } });
  await ctx.grantPermissions(["notifications"], { origin: APP });
  await ctx.addInitScript((x) => localStorage.setItem("povu.connect.session", x), JSON.stringify(b));
  const page = await ctx.newPage();
  const cdp = await ctx.newCDPSession(page);
  const regs = [];
  cdp.on("ServiceWorker.workerRegistrationUpdated", (e) => regs.push(...e.registrations));
  await cdp.send("ServiceWorker.enable");
  await page.goto(APP + "/");
  await page.evaluate(async () => { await navigator.serviceWorker.register("/sw.js"); await navigator.serviceWorker.ready; });
  const reg = regs.find((r) => r.scopeURL.startsWith(APP) && !r.isDeleted);
  check("CONNECT service worker registered", !!reg);

  // what src/push.ts does after subscribe(): register with the ERP (through the CONNECT proxy) and set the Synapse pusher
  const { public_key, app_id } = await (await fetch(`${APP}/erp-api/api/v1/public/matrix-push/public-key`)).json();
  check("ERP VAPID key reachable from the app origin", !!public_key && app_id === "povu.connect.web");
  const regd = await api(b.accessToken, "POST", "/erp-api/api/v1/public/matrix-push/register", fx, APP);
  check("ERP accepts the subscription with the person's Matrix session", regd.status === 200 && !!regd.json.token);
  check("ERP refuses a registration without a Matrix session", (await api("not-a-token", "POST", "/erp-api/api/v1/public/matrix-push/register", fx, APP)).status === 401);
  pusher = { kind: "http", app_id, pushkey: fx.endpoint, app_display_name: "POVU CONNECT", device_display_name: "e2e", lang: "en",
    data: { url: gateway, povu_token: regd.json.token } };
  check("Synapse accepts the pusher to the ERP gateway", (await api(b.accessToken, "POST", "/_matrix/client/v3/pushers/set", pusher)).status === 200);
  check("call push rule set as the app does", (await api(b.accessToken, "PUT", "/_matrix/client/v3/pushrules/global/override/povu.connect.call",
    { conditions: [{ kind: "event_match", key: "type", pattern: "*.rtc.notification" }], actions: ["notify", { set_tweak: "sound", value: "ring" }] })).status === 200);

  const viewer = await ctx.newPage();
  await page.close();   // B's app is closed: the message must arrive as a background push
  await api(a.accessToken, "PUT", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/send/m.room.message/t${s}`, { msgtype: "m.text", body: secret });
  let got = [];
  for (let i = 0; i < 30 && !got.length; i++) { await viewer.waitForTimeout(1000); got = received(); }
  check("Synapse -> ERP gateway -> push service: one encrypted push with a VAPID signature", got.length === 1 && got[0].vapid && got[0].urgency === "high");
  const p = got[0]?.payload ?? {};
  check("push text is generic: no message, sender or room name", p.title === "POVU CONNECT" && !JSON.stringify(p).match(/Safi|Duka|cartons|POVU push|povu-test/i));
  check("push links to the room", new URLSearchParams((p.url || "").split("?")[1]).get("room") === roomId);

  const c2 = await ctx.newCDPSession(viewer);
  await c2.send("ServiceWorker.enable");
  await c2.send("ServiceWorker.deliverPushMessage", { origin: APP, registrationId: reg.registrationId, data: JSON.stringify(p) });
  await viewer.goto(APP + "/");
  const shown = await viewer.waitForFunction(async () => {
    const n = await (await navigator.serviceWorker.ready).getNotifications();
    return n.length ? JSON.stringify(n.map((x) => ({ title: x.title, body: x.body }))) : false;
  }, null, { timeout: 20000 }).then(async (h) => JSON.parse(await h.jsonValue()), () => []);
  check("service worker shows it while the app page was closed", shown.length === 1 && shown[0].title === "POVU CONNECT");
  if (shots) {
    await viewer.evaluate((x) => { document.body.innerHTML = `<h1 style="font:20px sans-serif">Notification shown by the POVU CONNECT service worker</h1><pre style="white-space:pre-wrap">${x}</pre>`; },
      JSON.stringify(shown, null, 1));
    await viewer.screenshot({ path: `${shots}/T001_connect_push.png` });
  }

  // a call while B's app is closed: A joins (MatrixRTC membership) and rings, as Element Call does
  await viewer.goto("about:blank");
  const before = received().length;
  await api(a.accessToken, "PUT", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/state/org.matrix.msc3401.call.member/_${a.userId}_${a.deviceId}_m.call`,
    { application: "m.call", call_id: "", scope: "m.room", device_id: a.deviceId, expires: 14400000, focus_active: { type: "livekit", focus_selection: "oldest_membership" },
      foci_preferred: [{ type: "livekit", livekit_service_url: "http://localhost:8448/livekit/jwt" }] });
  await api(a.accessToken, "PUT", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/send/org.matrix.msc4075.rtc.notification/c${s}`,
    { notification_type: "ring", "m.mentions": { user_ids: [], room: true }, sender_ts: Date.now(), lifetime: 30000 });
  let calls = [];
  for (let i = 0; i < 30 && !calls.length; i++) { await viewer.waitForTimeout(1000); calls = received().slice(before).filter((x) => /call/i.test(x.payload?.body ?? "")); }
  const cp = calls[0]?.payload ?? {};
  check("call while the app is closed: one push with the generic call text", calls.length === 1 && cp.title === "POVU CONNECT" && /Incoming call/.test(cp.body));
  const cq = new URLSearchParams((cp.url || "").split("?")[1]);
  check("call push links to the room with the ring flag", cq.get("room") === roomId && cq.get("ring") === "1");
  await c2.send("ServiceWorker.deliverPushMessage", { origin: APP, registrationId: reg.registrationId, data: JSON.stringify(cp) });
  await viewer.goto(APP + "/");
  const shownCall = await viewer.waitForFunction(async () => {
    const n = await (await navigator.serviceWorker.ready).getNotifications();
    return n.some((x) => /Incoming call/.test(x.body)) || false;
  }, null, { timeout: 20000 }).then(() => true, () => false);
  check("service worker shows the call notification", shownCall);
  await viewer.goto(APP + cp.url);   // what the notification tap opens
  const bar = viewer.getByRole("alertdialog", { name: "Incoming call" });
  check("tapped call notification opens the app with the incoming-call bar", await bar.waitFor({ timeout: 60000 }).then(() => true, () => false));
  if (shots) await viewer.screenshot({ path: `${shots}/S01_call_push_ring.png` });
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0]})`, false);
} finally {
  await browser.close();
  if (pusher && b) await api(b.accessToken, "POST", "/_matrix/client/v3/pushers/set", { ...pusher, kind: null });
  if (b) await api(b.accessToken, "POST", "/erp-api/api/v1/public/matrix-push/unregister", { endpoint: fx.endpoint }, APP);
  if (roomId) await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(roomId)}`, { purge: true });
  for (const x of [a, b]) if (x) await api(x.accessToken, "POST", "/_matrix/client/v3/logout", {});
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
