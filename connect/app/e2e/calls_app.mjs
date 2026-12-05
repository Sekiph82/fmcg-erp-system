// M55.S01.T001 calls inside the POVU CONNECT app on the real local stack: two synthetic people in two browsers (fake camera/microphone,
// phone or desktop size), the caller taps Video call in their chat (upstream Element Call hosted by the app), the other gets the incoming-
// call bar and taps Join; the LiveKit SFU must report both publishing audio+video and the room both MatrixRTC memberships; hanging up
// empties the SFU room. CALLS_DM=1 runs it in an encrypted direct chat (per-participant media keys over encrypted to-device messages).
// Prints no secret; accounts erased and room purged afterwards.
// Usage: node connect/app/e2e/calls_app.mjs [evidence dir]   (env: CONNECT_ADMIN_URL/TOKEN, LIVEKIT_SECRET; CALLS_DESKTOP=1, CALLS_DM=1)
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";
import { createHmac } from "node:crypto";

const [shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL.replace(/\/$/, ""), APP = "http://localhost:8448";
const DOM = "connect.povu-demo.test";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const api = async (token, method, path, body, base = HS) => {
  const r = await fetch(base + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
const lkAdmin = (room) => {   // LiveKit server API token (room admin + list) signed with the stack's own key
  const now = Math.floor(Date.now() / 1000), h = b64({ alg: "HS256", typ: "JWT" });
  const p = b64({ iss: "povu-connect", sub: "calls-check", nbf: now - 5, exp: now + 300, video: { roomList: true, roomAdmin: true, ...(room ? { room } : {}) } });
  return `${h}.${p}.${createHmac("sha256", env.LIVEKIT_SECRET).update(`${h}.${p}`).digest("base64url")}`;
};
const lk = async (method, body) => {
  const r = await fetch(`${APP}/livekit/sfu/twirp/livekit.RoomService/${method}`, { method: "POST", headers: { Authorization: `Bearer ${lkAdmin(body.room)}`, "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return r.json().catch(() => ({}));
};

const s = crypto.randomUUID().slice(0, 8), people = [["appca", "Achieng Dispatcher"], ["appcb", "Otieno Supervisor"]];
const tag = `${env.CALLS_DM ? "dm_" : ""}${env.CALLS_DESKTOP ? "desktop_" : ""}`;
const users = [];
const browser = await chromium.launch({ args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] });
let room;
const callFrame = (page) => page.frameLocator(".call iframe");
try {
  for (const [n, name] of people) {
    const mx = `@${n}${s}:${DOM}`;
    const pw = crypto.randomUUID();   // a real device login (calls and encryption need a device), throwaway synthetic password
    await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: name, password: pw });
    const lg = await api("", "POST", "/_matrix/client/v3/login", { type: "m.login.password", identifier: { type: "m.id.user", user: mx }, password: pw }, APP);
    users.push({ mx, name, token: lg.json.access_token, device: lg.json.device_id });
  }
  const [a, b] = users;
  room = (await api(a.token, "POST", "/_matrix/client/v3/createRoom", env.CALLS_DM
    ? { preset: "trusted_private_chat", is_direct: true, invite: [b.mx], initial_state: [{ type: "m.room.encryption", state_key: "", content: { algorithm: "m.megolm.v1.aes-sha2" } }] }
    : { preset: "private_chat", name: `POVU dispatch call ${s}`, invite: [b.mx],
        power_level_content_override: { events: { "m.room.name": 50, "m.room.power_levels": 100, "m.room.history_visibility": 100, "m.room.encryption": 100,
          "m.room.tombstone": 100, "m.room.server_acl": 100, "org.matrix.msc3401.call.member": 0 } } })).json.room_id;
  await api(b.token, "POST", `/_matrix/client/v3/join/${encodeURIComponent(room)}`, {});
  check(`two synthetic people in one ${env.CALLS_DM ? "encrypted direct" : "group"} chat`, !!room);

  const open = async (u, path) => {
    const ctx = await browser.newContext({ locale: "en-US", viewport: env.CALLS_DESKTOP ? { width: 1366, height: 900 } : { width: 390, height: 844 },
      permissions: ["camera", "microphone"] });
    await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", JSON.stringify({ userId: x.mx, deviceId: x.device, accessToken: x.token }));
      localStorage.setItem("povu.connect.lang", "en"); }, u);
    const page = await ctx.newPage();
    if (env.CALLS_DEBUG) page.on("response", async (r) => { if (r.status() >= 400) console.log(`[${u.name.split(" ")[0]}] HTTP ${r.status()} ${r.request().method()} ${r.url().replace(/access_token=[^&]*/, "").slice(0, 160)} ${(await r.text().catch(() => "")).slice(0, 160)}`); });
    if (env.CALLS_DEBUG) page.on("console", (m) => { if (["error", "warning"].includes(m.type()) || /Membership|RTCSession|LivekitBackend/.test(m.text())) console.log(`[${u.name.split(" ")[0]}] ${m.text().replace(/access_token=[^&' ]*/g, "access_token=<x>").slice(0, 400)}`); });
    await page.goto(APP + path);
    return page;
  };
  const pb = await open(b, "/");                       // the callee is on the chat list
  await pb.getByRole("navigation").waitFor({ timeout: 60000 });
  const pa = await open(a, `/?room=${encodeURIComponent(room)}`);
  await pa.getByRole("button", { name: "Video call" }).click({ timeout: 60000 });
  const inCall = async (page) => {
    const f = callFrame(page);
    const lobby = f.getByRole("button", { name: /^join/i }).first();   // lobby only when Element Call shows one
    if (await lobby.waitFor({ timeout: 8000 }).then(() => true, () => false)) await lobby.click();
    await f.getByRole("button", { name: /leave|end call|hang up/i }).first().waitFor({ timeout: 60000 });
  };
  await inCall(pa);
  check("caller is in the call inside the app (Element Call hosted by POVU CONNECT)", true);
  const bar = pb.getByRole("alertdialog", { name: "Incoming call" });
  await bar.waitFor({ timeout: 30000 }).catch(() => {});
  check("callee gets the incoming-call bar with the caller's name", await bar.isVisible() && /Achieng Dispatcher/.test(await bar.textContent()));
  if (shots) await pb.screenshot({ path: `${shots}/S01_app_call_${tag}incoming.png` });
  if (await bar.isVisible()) await bar.getByRole("button", { name: "Join" }).click();
  else { await pb.getByRole("button", { name: /Calls/ }).click(); await pb.getByRole("button", { name: /Join/ }).first().click(); }
  await inCall(pb);
  await sleep(3000);

  const av = (p) => { const t = (p.tracks ?? []).map((x) => x.type); return t.includes("AUDIO") && t.includes("VIDEO"); };
  const sfu = async () => {   // the call room's participants once both publish audio+video (publishing can lag the join), else the last seen
    let ps = [];
    for (let i = 0; i < 60; i++) {
      for (const r of (await lk("ListRooms", {})).rooms ?? []) {
        const x = (await lk("ListParticipants", { room: r.name })).participants ?? [];
        if (x.length >= 2) ps = x;
      }
      if (ps.length >= 2 && ps.every(av)) break;
      await sleep(1000);
    }
    return ps;
  };
  let parts = await sfu();
  const ids = parts.map((p) => p.identity).join(" ");
  check(`LiveKit SFU: both people in one call (${parts.length})`, parts.length === 2 && ids.includes(a.mx) && ids.includes(b.mx));
  check("each publishes audio and video (fake devices)", parts.length === 2 && parts.every(av));
  if (env.CALLS_DEBUG || !parts.every(av)) console.log("tracks", JSON.stringify(parts.map((p) => (p.tracks ?? []).map((x) => [x.type, x.source, x.muted, x.encryption]))));
  if (env.CALLS_DM) check("media encrypted end to end (per-participant keys)", parts.length === 2 && parts.every((p) => (p.tracks ?? []).every((x) => x.encryption && x.encryption !== "NONE")));
  const st = (await api(a.token, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(room)}/state`)).json;
  const mem = (Array.isArray(st) ? st : []).filter((e) => /call\.member$/.test(e.type) && Object.keys(e.content ?? {}).length);
  check(`MatrixRTC call memberships in the chat (${mem.length})`, mem.length >= 2);
  check("no blocked-media warning when camera/microphone are allowed",
    (await pa.getByText("Camera or microphone blocked").count()) + (await pb.getByText("Camera or microphone blocked").count()) === 0);
  if (shots) { await pa.screenshot({ path: `${shots}/S01_app_call_${tag}a.png` }); await pb.screenshot({ path: `${shots}/S01_app_call_${tag}b.png` }); }

  // network drop: the callee's phone loses the network for 10 s; the call comes back by itself (both publishing again)
  await pb.context().setOffline(true);
  await sleep(10000);
  await pb.context().setOffline(false);
  parts = await sfu();
  check(`call recovers after a 10 s network drop (${parts.length} in the SFU, audio+video)`, parts.length === 2 && parts.every(av)
    && (await callFrame(pb).getByRole("button", { name: /leave|end call|hang up/i }).first().isVisible()));

  for (const page of [pb, pa]) {
    await callFrame(page).getByRole("button", { name: /leave|end call|hang up/i }).first().click().catch(() => {});
    await page.locator(".call").waitFor({ state: "detached", timeout: 20000 }).catch(() => {});
  }
  check("hang up closes the call view in the app", (await pa.locator(".call").count()) === 0 && (await pb.locator(".call").count()) === 0);
  let left = false;
  for (let i = 0; i < 20 && !left; i++) {
    const rooms = (await lk("ListRooms", {})).rooms ?? [];
    left = rooms.every((r) => !r.num_participants);
    if (!left) await sleep(1000);
  }
  check("hang up: nobody left in the SFU room", left);

  // camera/microphone refused (browser without the fake permission UI): the person still joins and is told why nobody sees or hears them
  const plain = await chromium.launch();
  try {
    const ctx = await plain.newContext({ locale: "en-US", viewport: { width: 390, height: 844 }, permissions: [] });
    await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", JSON.stringify({ userId: x.mx, deviceId: x.device, accessToken: x.token }));
      localStorage.setItem("povu.connect.lang", "en"); }, a);
    const pc = await ctx.newPage();
    await pc.goto(`${APP}/?room=${encodeURIComponent(room)}`);
    await pc.getByRole("button", { name: "Video call" }).click({ timeout: 60000 });
    check("media refused: call opens and the person is told camera/microphone are blocked",
      await pc.getByRole("alert").filter({ hasText: "Camera or microphone blocked" }).waitFor({ timeout: 20000 }).then(() => true, () => false));
    if (shots) await pc.screenshot({ path: `${shots}/S01_app_call_${tag}no_media.png` });
    await callFrame(pc).getByRole("button", { name: /leave|end call|hang up/i }).first().click({ timeout: 30000 }).catch(() => {});
  } finally { await plain.close(); }
} catch (e) {
  console.log("FAIL error", String(e).slice(0, 300));
  if (shots) for (const [i, ctx] of browser.contexts().entries()) for (const pg of ctx.pages()) await pg.screenshot({ path: `${shots}/S01_app_call_fail_${i}.png` }).catch(() => {});
  ok = false;
} finally {
  if (room) await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(room)}`, { purge: true });
  for (const u of users) await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(u.mx)}`, { erase: true });
  await browser.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
