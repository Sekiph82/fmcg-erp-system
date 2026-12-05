// M53 gate click-throughs on the real ERP web app (temporary ERP + its web dev server, disposable DB, real local Synapse):
//  1. staff with TOTP 2FA signs in and opens Messages: the team-chat archive notice and the "Open POVU CONNECT" link show, no compose box;
//  2. staff changes a partner's phone on the portal account's Users tab with a 2FA code: the number changes in the ERP and the
//     partner's existing CONNECT session ends (their Matrix access token stops working);
//  3. staff invites a new partner user: the one-time set-password link opens the partner activation page, the password is set and
//     the partner can sign in (ERP API); the same link cannot be used twice;
//  4. a shop owner requests an account on the public sign-up page; staff approve it in the ERP (customer created, account active)
//     and the owner sets a password through the returned link and signs in.
// Prints no secret. Usage: node connect/app/e2e/erp_clicks.mjs <ERP web origin> <portal account id> <portal user hex> <secrets json> [evidence dir]
// (env: CONNECT_ADMIN_URL, CONNECT_JWT_SECRET from connect/.local/.env; ERP_DIRECT = the ERP API origin)
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [ui, accountId, hex, secretsFile, shots] = process.argv.slice(2);
const sec = JSON.parse(readFileSync(secretsFile, "utf8"));
const env = process.env, HS = env.CONNECT_ADMIN_URL.replace(/\/$/, "");
const repo = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const b32 = (s) => { let bits = ""; for (const c of s.replace(/=+$/, "")) bits += "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0");
  return Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2))); };
const totp = (t = Date.now()) => { const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(t / 30000)));
  const h = createHmac("sha1", b32(sec.totp)).update(ctr).digest(); const o = h[h.length - 1] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0"); };
const nextWindow = () => new Promise((r) => setTimeout(r, 30000 - (Date.now() % 30000) + 500));   // a code is used once
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
const partnerLogin = async () => {   // the partner's CONNECT session, as the ERP's phone sign-in would create it
  const now = Math.floor(Date.now() / 1000), h = b64({ alg: "HS256", typ: "JWT" }), p = b64({ sub: `p-${hex}`, iss: "povu-erp", aud: "povu-connect", iat: now, exp: now + 120 });
  const token = `${h}.${p}.${createHmac("sha256", env.CONNECT_JWT_SECRET).update(`${h}.${p}`).digest("base64url")}`;
  return (await (await fetch(HS + "/_matrix/client/v3/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: "org.matrix.login.jwt", token }) })).json()).access_token;
};
const whoami = async (t) => (await fetch(HS + "/_matrix/client/v3/account/whoami", { headers: { Authorization: `Bearer ${t}` } })).status;
const dbPhone = () => spawnSync("python", [resolve(repo, "connect/app/e2e/erp_clicks_fixture.py"), "phone", hex],
  { env: { ...env, PYTHONPATH: resolve(repo, "backend"), PYTHONIOENCODING: "utf-8" }, cwd: resolve(repo, "backend"), encoding: "utf8" }).stdout.trim().split("\n").at(-1);

const browser = await chromium.launch();
const page = await (await browser.newContext({ locale: "en-US", viewport: { width: 1440, height: 900 } })).newPage();
try {
  await page.goto(`${ui}/login`);
  await page.getByLabel("Username").fill(sec.username);
  await page.getByLabel("Password").fill(sec.password);
  await page.getByTestId("login-submit").click();
  await page.locator("#code").waitFor({ timeout: 120000 });
  await page.locator("#code").fill(totp());
  await page.locator("form button[type=submit]").click();
  await page.waitForURL(/\/dashboard/, { timeout: 120000 });
  check("staff signed in with password + TOTP code", true);

  await page.goto(`${ui}/dashboard/communication?tab=messages`);
  await page.getByText("POVU depot Nairobi").first().click({ timeout: 120000 });
  check("old team message readable", await page.getByText("POVU Safi 500 ml restock arrived").first().waitFor({ timeout: 30000 }).then(() => true, () => false));
  const note = page.getByRole("status").filter({ hasText: "Team chat has moved to POVU CONNECT" });
  check("archive notice shown in the channel", await note.waitFor({ timeout: 30000 }).then(() => true, () => false));
  const href = await note.getByRole("link", { name: "Open POVU CONNECT" }).getAttribute("href").catch(() => null);
  check(`"Open POVU CONNECT" link points to the CONNECT app (${href})`, href === "http://localhost:8448");
  check("no compose box and no + New channel button", !(await page.getByRole("button", { name: "+ New" }).count()) && !(await page.locator("textarea").count()));
  if (shots) await page.screenshot({ path: `${shots}/M53_erp_messages_archive.png` });

  const token = await partnerLogin();
  check("partner has a live CONNECT session before the change", (await whoami(token)) === 200);
  await page.goto(`${ui}/dashboard/portal/accounts/${accountId}`);
  await page.getByRole("button", { name: /^Users/ }).click({ timeout: 120000 });
  await page.getByRole("button", { name: "Change phone" }).click();
  await page.getByLabel("New phone number").fill("+254 711 222 333");
  await nextWindow();
  await page.getByLabel("2FA code").fill(String((Number(totp()) + 1) % 1000000).padStart(6, "0"));
  await page.getByRole("button", { name: "Save phone" }).click();
  check("a wrong 2FA code is refused, number unchanged", await page.getByRole("alert").filter({ hasText: "Invalid 2FA code" }).waitFor({ timeout: 30000 }).then(() => true, () => false)
    && dbPhone() === "+254 700 100 200");
  await page.getByLabel("2FA code").fill(totp());
  await page.getByRole("button", { name: "Save phone" }).click();
  const changed = await page.getByRole("status").filter({ hasText: "Phone number changed" }).waitFor({ timeout: 30000 }).then(() => true, () => false);
  check(`phone changed with the 2FA code (confirmation shown)${changed ? "" : `: ${await page.getByRole("alert").first().innerText().catch(() => "-")}`}`, changed);
  check("ERP record holds the new number", dbPhone() === "+254 711 222 333");
  check("partner's old CONNECT session ended (401)", (await whoami(token)) === 401);
  if (shots) await page.screenshot({ path: `${shots}/M53_erp_phone_changed.png` });

  const email = `baraka-${hex.slice(0, 6)}@example.com`, partnerPw = `Povu-${hex.slice(0, 10)}`;
  await page.getByRole("button", { name: "+ Invite User" }).click();
  await page.getByPlaceholder("Full Name *").fill("Baraka Otieno");
  await page.getByPlaceholder("Email *").fill(email);
  await page.getByRole("button", { name: "Send Invitation" }).click();
  const link = await page.getByLabel("Set-password link").inputValue({ timeout: 30000 }).catch(() => "");
  check("invitation gives a one-time set-password link", /\/portal\/activate/.test(link));
  if (shots) await page.screenshot({ path: `${shots}/M53_erp_invite_link.png` });
  const u = new URL(link), local = `${ui}${u.pathname}${u.search}${u.hash}`;   // the link's own origin may be the production web address
  const partner = await (await browser.newContext({ locale: "en-US", viewport: { width: 390, height: 844 } })).newPage();
  await partner.goto(local);
  await partner.getByLabel("New password (at least 10 characters)").fill(partnerPw);
  await partner.getByLabel("Repeat password").fill(partnerPw);
  await partner.getByRole("button", { name: "Set password" }).click();
  check("partner sets the password on the activation page", await partner.getByRole("status").filter({ hasText: "Password set" }).waitFor({ timeout: 60000 }).then(() => true, () => false));
  if (shots) await partner.screenshot({ path: `${shots}/M53_partner_activated.png` });
  const login = await fetch(`${env.ERP_DIRECT}/api/v1/portal-self/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password: partnerPw }) });
  check(`the invited partner signs in (${login.status})`, login.status === 200);
  await partner.goto(local);
  await partner.getByLabel("New password (at least 10 characters)").fill(partnerPw + "x");
  await partner.getByLabel("Repeat password").fill(partnerPw + "x");
  await partner.getByRole("button", { name: "Set password" }).click();
  check("the same link cannot be used again", await partner.getByRole("alert").filter({ hasText: "invalid or has expired" }).waitFor({ timeout: 30000 }).then(() => true, () => false));

  const shop = `Duka Safi ${hex.slice(0, 6)}`, owner = `wanjiku-${hex.slice(0, 6)}@example.com`;
  await partner.goto(`${ui}/portal/signup`);
  await partner.getByLabel("Shop name").fill(shop);
  await partner.getByLabel("Your name").fill("Wanjiku Kamau");
  await partner.getByLabel("Phone (M-Pesa)").fill("+254 722 333 444");
  await partner.getByLabel("E-mail").fill(owner);
  await partner.getByLabel("Shop address").fill("Kawangware Market, Nairobi");
  await partner.getByRole("button", { name: /^Send/ }).click();
  check("shop owner sends the sign-up request", await partner.getByText("Our sales team will check your request").waitFor({ timeout: 60000 }).then(() => true, () => false));
  await page.goto(`${ui}/dashboard/sales?tab=portal`);
  const row = page.getByRole("listitem").filter({ hasText: shop });
  await row.getByRole("button", { name: "Approve" }).click({ timeout: 120000 });
  const out = await row.getByRole("status").innerText({ timeout: 30000 }).catch(() => "");
  const link2 = (out.match(/https?:\/\/\S+/) ?? [""])[0];
  check("staff approve the request: customer created, set-password link given", /Customer \S+ created/.test(out) && /\/portal\/activate/.test(link2));
  if (shots) await page.screenshot({ path: `${shots}/M53_erp_signup_approved.png` });
  const u2 = new URL(link2);
  await partner.goto(`${ui}${u2.pathname}${u2.search}${u2.hash}`);
  await partner.getByLabel("New password (at least 10 characters)").fill(partnerPw);
  await partner.getByLabel("Repeat password").fill(partnerPw);
  await partner.getByRole("button", { name: "Set password" }).click();
  await partner.getByRole("status").filter({ hasText: "Password set" }).waitFor({ timeout: 60000 }).catch(() => {});
  const login2 = await fetch(`${env.ERP_DIRECT}/api/v1/portal-self/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: owner, password: partnerPw }) });
  check(`the approved shop owner sets a password and signs in (${login2.status})`, login2.status === 200);
} catch (e) {
  check(`no exception (${String(e.message || e).split("\n")[0].slice(0, 200)})`, false);
} finally {
  await browser.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
