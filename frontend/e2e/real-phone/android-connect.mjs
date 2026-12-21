// Real-phone test, POVU CONNECT on Android: the phone's own Chrome over USB opens the CONNECT app (adb reverse tcp:8448 tcp:8448,
// so the phone reaches the laptop's loopback-only CONNECT proxy at http://localhost:8448, a secure context). Person A signs in on
// the phone by typing; person B is a second synthetic account driven over the Matrix API from the laptop. B invites A to a direct
// chat, A accepts it on the phone, A types and sends a message, B reads it from the server, B replies, and the reply appears on
// the phone. Synthetic accounts only (povu-rp-a, povu-rp-b on the local test Synapse).
//   adb forward tcp:9222 localabstract:chrome_devtools_remote; adb reverse tcp:8448 tcp:8448
//   OUT=<dir> CONNECT_RP_A_PW=.. CONNECT_RP_B_PW=.. node e2e/real-phone/android-connect.mjs
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const APP = "http://localhost:8448"; const OUT = process.env.OUT; const PA = process.env.CONNECT_RP_A_PW; const PB = process.env.CONNECT_RP_B_PW;
if (!OUT || !PA || !PB) throw new Error("OUT, CONNECT_RP_A_PW and CONNECT_RP_B_PW are required");
fs.mkdirSync(OUT, { recursive: true });
const adb = (...a) => execFileSync("adb", a, { encoding: "buffer", maxBuffer: 64 << 20 });
// the app's own strings (en/sw/tr), so the driver reads the screen in whatever language the app chose
const I18N = Object.fromEntries([...fs.readFileSync(new URL("../../../connect/app/src/i18n.ts", import.meta.url), "utf8")
  .matchAll(/"([\w.]+)": \{ en: "([^"]*)", sw: "([^"]*)", tr: "([^"]*)" \}/g)].map((m) => [m[1], { en: m[2], sw: m[3], tr: m[4] }]));
let LANG = "en"; const T = (k) => (I18N[k] && I18N[k][LANG]) || k;
// with the on-screen keyboard open, Chrome keeps the focused field in view while Playwright scrolls to its target: the screen
// bobs up and down and the tap never lands. Close the keyboard first (as a person's tap outside the field does), then tap.
const press = async (loc) => { await loc.page().evaluate(() => document.activeElement && document.activeElement.blur()); await loc.page().waitForTimeout(600); await loc.click({ timeout: 30000 }); };
const results = []; let n = 0;
const shot = (name) => { const f = `${String(++n).padStart(2, "0")}_${name}.png`; fs.writeFileSync(path.join(OUT, f), adb("exec-out", "screencap", "-p")); return f; };
async function step(name, fn) {
  const t0 = Date.now();
  try { const detail = await fn(); results.push({ step: name, status: "PASS", detail: detail || "", ms: Date.now() - t0, shot: shot(name) }); }
  catch (e) { results.push({ step: name, status: "FAIL", detail: String(e.message).slice(0, 300), ms: Date.now() - t0, shot: shot(name) }); }
  console.log(`${results.at(-1).status} ${name} ${results.at(-1).detail}`);
}
const mx = async (tok, method, p, body) => {
  const r = await fetch(APP + p, { method, headers: { ...(tok ? { Authorization: `Bearer ${tok}` } : {}), "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(`${method} ${p} -> ${r.status} ${JSON.stringify(j).slice(0, 120)}`); return j;
};
const device = { model: adb("shell", "getprop", "ro.product.model").toString().trim(), android: adb("shell", "getprop", "ro.build.version.release").toString().trim() };

adb("shell", "input", "keyevent", "KEYCODE_WAKEUP"); adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", `${APP}/`, "com.android.chrome");
await new Promise((r) => setTimeout(r, 4000));
let browser = null;   // Chrome's DevTools socket can drop while Chrome comes to the front: forward again and retry
for (let i = 0; i < 5 && !browser; i++) {
  try { adb("forward", "tcp:9222", "localabstract:chrome_devtools_remote"); browser = await chromium.connectOverCDP("http://127.0.0.1:9222", { timeout: 15000 }); }
  catch (e) { if (i === 4) throw e; await new Promise((r) => setTimeout(r, 3000)); }
}
device.chrome = browser.version();
const page = await browser.contexts()[0].newPage();
const B = await mx(null, "POST", "/_matrix/client/v3/login", { type: "m.login.password", identifier: { type: "m.id.user", user: "povu-rp-b" }, password: PB, initial_device_display_name: "laptop (test B)" });
const tag = Date.now().toString(36); let roomId = ""; const aId = "@povu-rp-a:" + B.user_id.split(":")[1];

await step("connect_sign_in_typed", async () => {
  await page.goto(`${APP}/`, { waitUntil: "load" });
  await page.evaluate(() => { localStorage.clear(); indexedDB.databases && indexedDB.databases().then((d) => d.forEach((x) => indexedDB.deleteDatabase(x.name))); });
  await page.reload({ waitUntil: "load" });
  LANG = await page.evaluate(() => document.documentElement.lang || "en");
  await press(page.getByLabel(T("login.username"))); await page.getByLabel(T("login.username")).pressSequentially("povu-rp-a", { delay: 30 });
  await press(page.getByLabel(T("login.password"))); await page.getByLabel(T("login.password")).pressSequentially(PA, { delay: 20 });
  await page.getByLabel(T("login.password")).press("Enter");
  await page.waitForFunction(() => !!localStorage.getItem("mx_access_token") || !document.querySelector("input[type=password]"), null, { timeout: 60000 });
  return `signed in as ${aId}, app language ${LANG}`;
});
await step("invite_accepted_on_phone", async () => {
  roomId = (await mx(B.access_token, "POST", "/_matrix/client/v3/createRoom", { invite: [aId], is_direct: true, preset: "private_chat", name: `Real phone ${tag}` })).room_id;
  // a direct chat invitation is listed under the inviter's name (povu-rp-b), not the room name
  const row = page.locator("li.invite").first();
  await row.waitFor({ timeout: 60000 });
  const who = (await row.locator(".chat-name").innerText()).trim();
  await row.getByRole("button", { name: T("chats.accept") }).click();
  await page.waitForTimeout(2000);
  if (!(await page.locator("textarea").count())) await page.locator("li").filter({ hasText: who }).first().click();
  const members = await mx(B.access_token, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/joined_members`);
  if (!members.joined[aId]) throw new Error("A did not join on the server");
  return `invitation from "${who}" accepted on the phone; server shows ${Object.keys(members.joined).length} members`;
});
await step("message_typed_on_phone_reaches_b", async () => {
  const box = page.locator("textarea").last(); await box.waitFor({ timeout: 60000 }); await press(box);
  const text = `Habari from the phone ${tag}`; await box.pressSequentially(text, { delay: 25 });
  await press(page.getByRole("button", { name: T("chat.send") }).last());
  const t0 = Date.now();
  while (Date.now() - t0 < 30000) {
    const m = await mx(B.access_token, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/messages?dir=b&limit=10`);
    const hit = m.chunk.find((e) => e.type === "m.room.message" && e.sender === aId && e.content && e.content.body === text);
    if (hit) return `B read "${text}" from the server (event ${hit.event_id.slice(0, 10)}…)`;
    const enc = m.chunk.find((e) => e.type === "m.room.encrypted" && e.sender === aId);
    if (enc) return `the phone sent an end-to-end encrypted message (event ${enc.event_id.slice(0, 10)}…); the server holds only ciphertext`;
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error("the message did not reach the server");
});
await step("reply_from_b_shown_on_phone", async () => {
  const reply = `Asante, received on the laptop ${tag}`;
  await mx(B.access_token, "PUT", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/send/m.room.message/${tag}r`, { msgtype: "m.text", body: reply });
  await page.getByText(reply).first().waitFor({ timeout: 30000 });
  return `"${reply}" shown on the phone`;
});

fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify({ device, app: APP, at: new Date().toISOString(), results }, null, 1));
await mx(B.access_token, "POST", "/_matrix/client/v3/logout", {}).catch(() => {});
await page.close();
const bad = results.filter((r) => r.status !== "PASS").length; console.log(`TOTAL ${results.length - bad} PASS / ${bad} FAIL (${device.model}, Android ${device.android}, ${device.chrome})`);
process.exit(bad ? 1 : 0);
