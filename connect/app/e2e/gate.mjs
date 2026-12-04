// M53.S02.T001 gate: the POVU CONNECT app on the locally built Synapse with synthetic users, two people on two browsers
// (desktop + phone size) plus a second device and a phone-signed-in partner. Clicks the real app; REST only to set up and to
// probe what a partner must NOT reach. Sessions come from the Synapse admin login (CONNECT_ADMIN_URL/TOKEN) and the ERP-style JWT
// (CONNECT_JWT_SECRET); interactive sign-in itself is covered by sso.mjs, phone.mjs and backup.mjs. Prints no secret.
// Usage: node connect/app/e2e/gate.mjs <staff A mxid> <staff B mxid> <partner portal user id hex> [evidence dir]
import { createHmac } from "node:crypto";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [A, B, partnerHex, shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL, APP = "http://localhost:8448/";
const s = Date.now().toString(36);
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body) => {
  const r = await fetch(HS + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
async function staff(mx) {   // a new device each call
  const r = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(mx)}/login`, {});
  const who = await api(r.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
  return { userId: who.json.user_id, deviceId: who.json.device_id, accessToken: r.json.access_token };
}
async function partner() {
  const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url"), now = Math.floor(Date.now() / 1000);
  const h = b64({ alg: "HS256", typ: "JWT" }), p = b64({ sub: `p-${partnerHex}`, iss: "povu-erp", aud: "povu-connect", iat: now, exp: now + 120 });
  const token = `${h}.${p}.${createHmac("sha256", env.CONNECT_JWT_SECRET).update(`${h}.${p}`).digest("base64url")}`;
  const r = await fetch(HS + "/_matrix/client/v3/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: "org.matrix.login.jwt", token }) });
  const j = await r.json();
  return { userId: j.user_id, deviceId: j.device_id, accessToken: j.access_token };
}

const browser = await chromium.launch();
const open = async (session, viewport) => {
  const ctx = await browser.newContext({ locale: "en-US", viewport });
  await ctx.addInitScript((x) => localStorage.setItem("povu.connect.session", x), JSON.stringify(session));
  const page = await ctx.newPage(); pages.push(page);
  await page.goto(APP);
  return { ctx, page };
};
const shot = (page, n) => shots && page.screenshot({ path: `${shots}/S02_gate_${n}.png` });
const sessions = [];
let roomId; const pages = [];
try {
  const a = await staff(A), b = await staff(B), a2 = await staff(A), p = await partner();
  sessions.push(a, b, a2, p);
  const title = `POVU gate ${s}`;
  roomId = (await api(a.accessToken, "POST", "/_matrix/client/v3/createRoom",
    { preset: "private_chat", name: title, topic: "POVU business room: the company can read and keep these messages.", invite: [b.userId] })).json.room_id;

  const pa = await open(a, { width: 1280, height: 800 }), pb = await open(b, { width: 375, height: 812 });
  // invitation -> accept -> chat (phone)
  await pb.page.getByText(title).first().waitFor({ timeout: 30000 });
  const accept = pb.page.locator("li").filter({ hasText: title }).getByRole("button", { name: "Accept" });
  await accept.click();
  await accept.waitFor({ state: "detached", timeout: 30000 });
  await pb.page.getByText(title).first().click();
  const line = `POVU Safi dish liquid 500 ml: 40 cartons for Duka ${s}`;
  await pb.page.getByLabel("Message").fill(line);
  await pb.page.getByRole("button", { name: "Send" }).click();
  await pa.page.getByText(title).first().click();
  check("message from the phone reaches the desktop user", await pa.page.getByText(line).waitFor({ timeout: 20000 }).then(() => true, () => false));
  check("read receipt shown to the sender after the other person reads", await pb.page.locator(".msg.mine .msg-status", { hasText: "Read" }).last()
    .waitFor({ timeout: 20000 }).then(() => true, () => false));
  await shot(pb.page, "phone_chat");
  // thread
  await pa.page.getByText(line).click();
  await pa.page.getByRole("button", { name: "Reply in thread" }).click();
  await pa.page.getByLabel("Message").fill(`Confirmed, dispatch tomorrow ${s}`);
  await pa.page.getByRole("button", { name: "Send" }).click();
  check("thread reply shows as a thread on the other device", await pb.page.getByText(/1 replies/).waitFor({ timeout: 20000 }).then(() => true, () => false));
  await pa.page.getByRole("button", { name: "Back" }).click();
  // media (a small PNG made here)
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");
  await pb.page.locator("input[type=file]").first().setInputFiles({ name: `povu-shelf-${s}.png`, mimeType: "image/png", buffer: png });
  await pa.page.getByText(title).first().click();
  check("photo sent from the phone is shown on the desktop", await pa.page.locator(".msg.theirs img").last().waitFor({ timeout: 30000 }).then(() => true, () => false));
  await pa.page.getByRole("button", { name: "Back" }).click();
  // notification: unread count on the chats tab
  await pb.page.getByLabel("Message").fill(`Unread check ${s}`);
  await pb.page.getByRole("button", { name: "Send" }).click();
  check("unread count badge for a new message", await pa.page.locator("nav .badge").waitFor({ timeout: 20000 }).then(() => true, () => false));
  // second device of the same person
  const pa2 = await open(a2, { width: 375, height: 812 });
  await pa2.page.getByText(title).first().click();
  check("second device of the same person sees the conversation", await pa2.page.getByText(line).waitFor({ timeout: 30000 }).then(() => true, () => false));
  // reconnect: offline banner, message sent while offline is delivered after reconnect
  await pb.ctx.setOffline(true);
  check("offline state shown", await pb.page.getByText("Offline.").waitFor({ timeout: 60000 }).then(() => true, () => false));
  await shot(pb.page, "phone_offline");
  const late = `Sent while offline ${s}`;
  await pb.page.getByLabel("Message").fill(late);
  await pb.page.getByRole("button", { name: "Send" }).click();
  await pb.ctx.setOffline(false);
  check("message written offline arrives after reconnect", await pa2.page.getByText(late).waitFor({ timeout: 60000 }).then(() => true, () => false)
    || await pb.page.getByText(/Tap to retry/).last().click().then(() => pa2.page.getByText(late).waitFor({ timeout: 30000 })).then(() => true, () => false));
  await shot(pa2.page, "second_device");
  // negative access: a partner cannot enter or read a staff room, find staff, or use the admin API
  check("partner cannot join the staff room (invite only)", (await api(p.accessToken, "POST", `/_matrix/client/v3/join/${encodeURIComponent(roomId)}`, {})).status === 403);
  check("partner cannot read the staff room", (await api(p.accessToken, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(roomId)}/messages?dir=b&limit=5`)).status === 403);
  const found = (await api(p.accessToken, "POST", "/_matrix/client/v3/user_directory/search", { search_term: B.slice(1).split(":")[0], limit: 10 })).json.results ?? [];
  check("partner's people search does not show staff they share no chat with", !found.some((x) => x.user_id === B));
  check("partner cannot use the admin API", (await api(p.accessToken, "GET", "/_synapse/admin/v2/users?limit=1")).status === 403);
  check("staff without admin rights cannot use the admin API", (await api(b.accessToken, "GET", "/_synapse/admin/v2/users?limit=1")).status === 403);
  check("public proxy keeps the admin API closed", (await fetch(APP + "_synapse/admin/v1/server_version")).status !== 200);
} catch (e) {
  check(`no exception (${e.message.split("\n")[0]})`, false);
  if (shots) for (const [i, pg] of pages.entries()) await pg.screenshot({ path: `${shots}/S02_gate_failure_${i}.png` }).catch(() => {});
} finally {
  await browser.close();
  if (roomId) await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(roomId)}`, { purge: true });
  for (const x of sessions) await api(x.accessToken, "POST", "/_matrix/client/v3/logout", {});
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
