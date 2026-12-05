// M55.S01.T001 calls on the real local stack: two synthetic staff accounts open POVU CONNECT's Element Web (upstream, unmodified) in two
// browsers with fake camera/microphone, one starts a video call in their shared chat (embedded Element Call), the other joins; the
// LiveKit SFU must report both participants publishing audio+video, the room must carry both MatrixRTC memberships, hanging up must
// remove them. Prints no secret; accounts erased and room purged afterwards.
// Usage: node connect/app/e2e/calls_element.mjs [evidence dir]   (env: CONNECT_ADMIN_URL/TOKEN, LIVEKIT_SECRET from connect/.local/.env)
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

const s = crypto.randomUUID().slice(0, 8), people = [["calla", "Achieng Dispatcher"], ["callb", "Otieno Supervisor"]];
const users = [];
const browser = await chromium.launch({ args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] });
let room;
try {
  for (const [n, name] of people) {
    const mx = `@${n}${s}:${DOM}`;
    await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: name });
    const lg = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
    const who = await api(lg.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
    users.push({ mx, name, token: lg.json.access_token, device: who.json.device_id });
  }
  const [a, b] = users;
  room = (await api(a.token, "POST", "/_matrix/client/v3/createRoom", { preset: "private_chat", name: `POVU dispatch call ${s}`, invite: [b.mx],
    power_level_content_override: { events: {"m.room.name": 50, "m.room.avatar": 50, "m.room.canonical_alias": 50, "m.room.power_levels": 100, "m.room.history_visibility": 100, "m.room.encryption": 100, "m.room.tombstone": 100, "m.room.server_acl": 100, "org.matrix.msc3401.call.member": 0} } })).json.room_id;
  await api(b.token, "POST", `/_matrix/client/v3/join/${encodeURIComponent(room)}`, {});
  check("two synthetic staff in one chat", !!room);

  const open = async (u) => {
    const ctx = await browser.newContext({ locale: "en-US", viewport: { width: 1280, height: 860 }, permissions: ["camera", "microphone"] });
    await ctx.addInitScript((x) => {
      localStorage.setItem("mx_hs_url", "http://localhost:8448"); localStorage.setItem("mx_user_id", x.mx);
      localStorage.setItem("mx_access_token", x.token); localStorage.setItem("mx_device_id", x.device); localStorage.setItem("mx_is_guest", "false");
    }, u);
    const page = await ctx.newPage();
    await page.goto(`${APP}/element/#/room/${room}`);
    await page.getByRole("textbox", { name: /message/i }).first().waitFor({ timeout: 60000 });
    return page;
  };
  const pa = await open(a), pb = await open(b);
  check("both signed in to Element Web and opened the chat", true);

  const join = async (page, who) => {
    // the first person starts the call from the chat header; the next one gets the header's Join button (enabled once the call is seen)
    const start = page.locator('[data-testid^="join-call"]:not([aria-disabled="true"])').or(page.getByRole("button", { name: /^video call$/i })).first();
    await start.waitFor({ timeout: 60000 }).catch(async (e) => {
      console.log("header buttons:", JSON.stringify(await page.locator('[data-testid^="join-call"], [aria-label*="call" i]').evaluateAll((els) => els.map((x) => x.getAttribute("aria-label") || x.textContent))));
      throw e;
    });
    await start.click();
    const frame = page.frameLocator("iframe[title*='Call'], iframe[src*='element-call']").first();
    const lobby = frame.getByRole("button", { name: /^join/i }).first();   // lobby only when Element Call shows one
    if (await lobby.waitFor({ timeout: 8000 }).then(() => true, () => false)) await lobby.click();
    await frame.getByRole("button", { name: /leave|end call|hang up/i }).first().waitFor({ timeout: 60000 });
    await sleep(3000);
    if (shots) await page.screenshot({ path: `${shots}/S01_call_${who}.png` });
  };
  await join(pa, "a_started");
  await sleep(4000);
  await join(pb, "b_joined");

  let parts = [];
  for (let i = 0; i < 30; i++) {
    const rooms = (await lk("ListRooms", {})).rooms ?? [];
    for (const r of rooms) {
      const ps = (await lk("ListParticipants", { room: r.name })).participants ?? [];
      if (ps.length >= 2) parts = ps;
    }
    if (parts.length >= 2 && parts.every((p) => (p.tracks ?? []).length >= 2)) break;
    await sleep(1000);
  }
  const ids = parts.map((p) => p.identity).join(" ");
  check(`LiveKit SFU: both people in one call (${parts.length})`, parts.length === 2 && ids.includes(a.mx) && ids.includes(b.mx));
  check("each publishes audio and video (fake devices)", parts.length === 2 && parts.every((p) => {
    const t = (p.tracks ?? []).map((x) => x.type); return t.includes("AUDIO") && t.includes("VIDEO");
  }));
  const st = (await api(a.token, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(room)}/state`)).json;
  const mem = (Array.isArray(st) ? st : []).filter((e) => /call\.member$/.test(e.type) && Object.keys(e.content ?? {}).length);
  check(`MatrixRTC call memberships in the chat (${mem.length})`, mem.length >= 2);
  if (shots) { await pa.screenshot({ path: `${shots}/S01_call_a_in_call.png` }); await pb.screenshot({ path: `${shots}/S01_call_b_in_call.png` }); }

  // hang up: both leave, SFU empties
  for (const page of [pa, pb]) {
    const frame = page.frameLocator("iframe[title*='Call'], iframe[src*='element-call']").first();
    await frame.getByRole("button", { name: /leave|end call|hang up/i }).first().click().catch(() => {});
  }
  let left = false;
  for (let i = 0; i < 20 && !left; i++) {
    const rooms = (await lk("ListRooms", {})).rooms ?? [];
    left = rooms.every((r) => !r.num_participants);
    if (!left) await sleep(1000);
  }
  check("hang up: nobody left in the SFU room", left);
} catch (e) {
  console.log("FAIL error", String(e).slice(0, 300));
  ok = false;
} finally {
  if (room) await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(room)}`, { purge: true });
  for (const u of users) await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(u.mx)}`, { erase: true });
  await browser.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
