// M53 smoke for the pinned matrix-js-sdk against the local POVU CONNECT stack. Synthetic POVU users only.
// Run from connect/ with the stack up: node sdk-smoke/smoke.mjs
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import * as sdk from "matrix-js-sdk";
import { logger } from "matrix-js-sdk/lib/logger.js";
logger.setLevel("warn");

const BASE = process.env.CONNECT_URL || "http://localhost:8448";
const COMPOSE = ["compose", "-f", "docker-compose.connect.yml", "--env-file", ".local/.env"];
const run = Date.now().toString(36);
const checks = [];
const check = (name, ok, extra = "") => { checks.push({ name, ok }); console.log(`${ok ? "PASS" : "FAIL"} ${name}${extra ? " - " + extra : ""}`); };

function makeUser(local) {   // server-side registration with the shared secret (open registration is off)
  const pw = randomBytes(18).toString("base64url");
  execFileSync("docker", [...COMPOSE, "exec", "-T", "synapse", "register_new_matrix_user", "-u", local, "-p", pw, "--no-admin",
    "-c", "/data/secrets.yaml", "http://localhost:8008"], { stdio: ["ignore", "ignore", "inherit"], env: { ...process.env, MSYS_NO_PATHCONV: "1" } });
  return pw;
}

async function login(local, pw) {
  const c = sdk.createClient({ baseUrl: BASE });
  const r = await c.loginRequest({ type: "m.login.password", identifier: { type: "m.id.user", user: local }, password: pw });
  return sdk.createClient({ baseUrl: BASE, accessToken: r.access_token, userId: r.user_id, deviceId: r.device_id });
}

const waitFor = (client, pred, ms = 20000) => new Promise((resolve, reject) => {
  const t = setTimeout(() => reject(new Error("timeout")), ms);
  const on = (ev, room) => { if (pred(ev, room)) { clearTimeout(t); client.off(sdk.RoomEvent.Timeline, on); resolve(ev); } };
  client.on(sdk.RoomEvent.Timeline, on);
});

const rep = `povu_rep_${run}`, shop = `povu_shop_${run}`, other = `povu_other_${run}`;
const pwRep = makeUser(rep), pwShop = makeUser(shop), pwOther = makeUser(other);
const a = await login(rep, pwRep), b = await login(shop, pwShop), x = await login(other, pwOther);
check("password login over the TLS proxy", !!a.getAccessToken() && !!b.getAccessToken());

// open self-registration stays off
const reg = await fetch(`${BASE}/_matrix/client/v3/register`, { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username: `povu_self_${run}`, password: randomBytes(12).toString("hex"), auth: { type: "m.login.dummy" } }) });
check("open registration refused", reg.status === 403, `status ${reg.status}`);
const bad = await fetch(`${BASE}/_matrix/client/v3/login`, { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ type: "m.login.password", identifier: { type: "m.id.user", user: rep }, password: "wrong-" + run }) });
check("wrong password refused", bad.status === 403, `status ${bad.status}`);

await Promise.all([a, b, x].map((c) => c.startClient({ initialSyncLimit: 5 })));
const { room_id: roomId } = await a.createRoom({ name: "POVU route 7 - Kilimani shops", preset: sdk.Preset.PrivateChat, invite: [b.getUserId()],
  creation_content: { "m.federate": false } });
check("private room created, not federated", !!roomId);
const invite = new Promise((res) => b.on(sdk.RoomMemberEvent.Membership, (ev, m) => { if (m.userId === b.getUserId() && m.membership === "invite" && m.roomId === roomId) res(); }));
await Promise.race([invite, new Promise((r) => setTimeout(r, 8000))]);
await b.joinRoom(roomId);
const joined = await fetch(`${BASE}/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/joined_members`, { headers: { Authorization: `Bearer ${a.getAccessToken()}` } }).then((r) => r.json());
check("invitee joined", Object.keys(joined.joined || {}).includes(b.getUserId()));

const text = `POVU dish soap 750 ml: 24 cartons for tomorrow (${run})`;
const got = waitFor(b, (ev, room) => room?.roomId === roomId && ev.getType() === "m.room.message" && ev.getContent().body === text);
const { event_id } = await a.sendTextMessage(roomId, text);
const ev = await got;
check("message delivered by sync", ev.getId() === event_id);
let receipt = null;   // the m.receipt ephemeral event the sender's client gets for this message
const seen = new Promise((res) => { const t = setTimeout(res, 15000); a.on(sdk.RoomEvent.Receipt, (e, room) => { const r = e.getContent()[event_id]; if (room.roomId === roomId && r && Object.values(r).some((u) => u[b.getUserId()])) { receipt = r; clearTimeout(t); res(); } }); });
await b.sendReadReceipt(ev);
await seen;
check("read receipt seen by sender", !!receipt, receipt ? Object.keys(receipt).join(",") : "none");

// an outsider can neither read nor post in the private room
const rd = await fetch(`${BASE}/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/messages?dir=b&limit=5`, { headers: { Authorization: `Bearer ${x.getAccessToken()}` } });
check("outsider cannot read the room", rd.status === 403, `status ${rd.status}`);
let posted = true;
try { await x.sendTextMessage(roomId, "hello"); } catch { posted = false; }
check("outsider cannot post", !posted);
const join = await fetch(`${BASE}/_matrix/client/v3/join/${encodeURIComponent(roomId)}`, { method: "POST", headers: { Authorization: `Bearer ${x.getAccessToken()}`, "Content-Type": "application/json" }, body: "{}" });
check("outsider cannot join uninvited", join.status === 403, `status ${join.status}`);
const dir = await x.searchUserDirectory({ term: "povu_rep_" + run });
check("user directory hides people you share no room with", dir.results.length === 0, `${dir.results.length} results`);

// logout revokes the token
await Promise.all([a, b, x].map((c) => c.stopClient()));
const tok = x.getAccessToken();
await x.logout(true);
const after = await fetch(`${BASE}/_matrix/client/v3/account/whoami`, { headers: { Authorization: `Bearer ${tok}` } });
check("logged-out token refused", after.status === 401, `status ${after.status}`);

const failed = checks.filter((c) => !c.ok).length;
console.log(`\n${checks.length - failed}/${checks.length} checks passed`);
process.exit(failed ? 1 : 0);
