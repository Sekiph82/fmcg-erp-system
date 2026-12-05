// M55.S01.T001 media and installability on the real local stack: two synthetic people in an encrypted direct chat in the POVU CONNECT app
// (phone size, fake microphone). One records a voice note and sends a PDF; the other gets a playable voice note and a downloadable file with
// the same bytes (encrypted media, decrypted in the app). A third browser without microphone permission gets the "refused" message.
// Installability: manifest fields and icons served, Chromium reports no installability errors.
// Prints no secret; accounts erased and room purged afterwards.
// Usage: node connect/app/e2e/media_pwa.mjs [evidence dir]   (env: CONNECT_ADMIN_URL/TOKEN from connect/.local/.env)
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL.replace(/\/$/, ""), APP = "http://localhost:8448";
const DOM = "connect.povu-demo.test";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const api = async (token, method, path, body, base = HS) => {
  const r = await fetch(base + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};

const s = crypto.randomUUID().slice(0, 8), users = [];
const browser = await chromium.launch({ args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] });
const plain = await chromium.launch();   // no fake permission UI: microphone requests are refused
let room;
try {
  for (const [n, name] of [["meda", "Wanjiru Merchandiser"], ["medb", "Kamau Supervisor"]]) {
    const mx = `@${n}${s}:${DOM}`, pw = crypto.randomUUID();   // real device login (encryption needs a device), throwaway password
    await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(mx)}`, { displayname: name, password: pw });
    const lg = await api("", "POST", "/_matrix/client/v3/login", { type: "m.login.password", identifier: { type: "m.id.user", user: mx }, password: pw }, APP);
    users.push({ mx, name, token: lg.json.access_token, device: lg.json.device_id });
  }
  const [a, b] = users;
  room = (await api(a.token, "POST", "/_matrix/client/v3/createRoom", { preset: "trusted_private_chat", is_direct: true, invite: [b.mx],
    initial_state: [{ type: "m.room.encryption", state_key: "", content: { algorithm: "m.megolm.v1.aes-sha2" } }] })).json.room_id;
  await api(b.token, "POST", `/_matrix/client/v3/join/${encodeURIComponent(room)}`, {});
  check("two synthetic people in one encrypted direct chat", !!room);

  const open = async (br, u, perms) => {
    const ctx = await br.newContext({ locale: "en-US", viewport: { width: 390, height: 844 }, permissions: perms, acceptDownloads: true });
    await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", JSON.stringify({ userId: x.mx, deviceId: x.device, accessToken: x.token }));
      localStorage.setItem("povu.connect.lang", "en"); }, u);
    const page = await ctx.newPage();
    await page.goto(`${APP}/?room=${encodeURIComponent(room)}`);
    await page.getByRole("textbox", { name: "Message" }).waitFor({ timeout: 60000 });
    return page;
  };
  const pa = await open(browser, a, ["microphone"]), pb = await open(browser, b, ["microphone"]);

  // voice note: record ~2 s from the fake microphone, stop and send
  await pa.getByRole("button", { name: "Record a voice note" }).click();
  await pa.getByRole("button", { name: "Stop and send" }).waitFor({ timeout: 10000 });
  await pa.waitForTimeout(2000);
  await pa.getByRole("button", { name: "Stop and send" }).click();
  const audio = pb.locator(".msg.theirs audio").last();
  check("voice note arrives as a playable audio message", await audio.waitFor({ timeout: 30000 }).then(() => true, () => false));
  const dur = await audio.evaluate((el) => new Promise((res) => {
    const done = () => res(el.duration);
    if (el.readyState >= 1) done(); else { el.addEventListener("loadedmetadata", done, { once: true }); setTimeout(() => res(-1), 10000); }
  })).catch(() => -1);
  check(`voice note decrypted and loadable on the other phone (duration ${dur})`, dur !== -1 && (dur > 0 || dur === Infinity));
  const ev = (await api(b.token, "GET", `/_matrix/client/v3/rooms/${encodeURIComponent(room)}/messages?dir=b&limit=10`)).json.chunk ?? [];
  check("media sent encrypted (server sees only m.room.encrypted)", ev.some((e) => e.type === "m.room.encrypted") && !ev.some((e) => e.type === "m.room.message"));

  // file: a small PDF from the attach button, downloaded on the other side with the same bytes
  const pdf = Buffer.from(`%PDF-1.4\n% POVU Safi delivery note ${s}\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n`);
  await pa.locator("input[type=file]:not([accept])").setInputFiles({ name: `povu-delivery-note-${s}.pdf`, mimeType: "application/pdf", buffer: pdf });
  const link = pb.getByRole("link", { name: new RegExp(`povu-delivery-note-${s}\\.pdf`) });
  check("file arrives as a download link with its name", await link.waitFor({ timeout: 30000 }).then(() => true, () => false));
  const [dl] = await Promise.all([pb.waitForEvent("download", { timeout: 20000 }), link.click()]);
  const got = Buffer.concat(await (async () => { const out = []; for await (const ch of await dl.createReadStream()) out.push(ch); return out; })());
  check("downloaded file has the sent bytes (decrypted)", got.equals(pdf));
  if (shots) { await pa.screenshot({ path: `${shots}/S01_media_sender.png` }); await pb.screenshot({ path: `${shots}/S01_media_receiver.png` }); }

  // microphone refused: clear message, nothing sent
  const pc = await open(plain, a, []);
  await pc.getByRole("button", { name: "Record a voice note" }).click();
  check("microphone refused: the person is told", await pc.getByText("Microphone access was refused.").waitFor({ timeout: 15000 }).then(() => true, () => false));

  // installable app: manifest, icons, no installability errors
  const man = await (await fetch(`${APP}/manifest.json`)).json().catch(() => ({}));
  check(`manifest: name, standalone display, start URL (${man.name})`, !!man.name && ["standalone", "fullscreen", "minimal-ui"].includes(man.display) && !!man.start_url);
  const icons = await Promise.all((man.icons ?? []).map(async (i) => [i.sizes, (await fetch(new URL(i.src, `${APP}/manifest.json`))).status]));
  check(`manifest icons served (${icons.map((i) => i.join(":")).join(" ")})`, icons.some(([sz, st]) => /512/.test(sz) && st === 200) && icons.every(([, st]) => st === 200));
  const cdp = await pa.context().newCDPSession(pa);
  const inst = await cdp.send("Page.getInstallabilityErrors");
  check(`Chromium installability errors: ${JSON.stringify(inst.installabilityErrors.map((e) => e.errorId))}`, inst.installabilityErrors.length === 0);
} catch (e) {
  console.log("FAIL error", String(e).slice(0, 300));
  ok = false;
} finally {
  if (room) await api(env.CONNECT_ADMIN_TOKEN, "DELETE", `/_synapse/admin/v2/rooms/${encodeURIComponent(room)}`, { purge: true });
  for (const u of users) await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(u.mx)}`, { erase: true });
  await browser.close();
  await plain.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
