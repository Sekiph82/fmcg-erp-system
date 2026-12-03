// POVU CONNECT single sign-on end to end: app -> Synapse -> POVU identity provider (Keycloak, password + TOTP) -> app,
// with the synthetic test buyer. Reads connect/.local/idp/.env; prints no secret.
// Usage: node connect/app/e2e/sso.mjs connect/.local/idp/.env [evidence dir]
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const env = Object.fromEntries(readFileSync(process.argv[2], "utf8").split("\n").filter((l) => l.includes("=")).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1).trim()]));
const shots = process.argv[3];
const totp = (secret) => {   // Keycloak keys TOTP with the stored secret's bytes
  const msg = Buffer.alloc(8); msg.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = createHmac("sha1", Buffer.from(secret)).update(msg).digest();
  const o = h[h.length - 1] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1000000).padStart(6, "0");
};
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };

const browser = await chromium.launch();
const page = await (await browser.newContext({ locale: "en-US", viewport: { width: 375, height: 812 } })).newPage();
try {
  await page.goto("http://localhost:8448/");
  await page.getByRole("button", { name: "Sign in with your POVU account" }).click();
  await page.waitForURL(/localhost:8180\/realms\/povu\//, { timeout: 30000 });
  check("the app sends the person to the POVU identity provider", true);
  await page.locator("#username").fill("povu-test-buyer");
  await page.locator("#password").fill(env.TEST_BUYER_PASSWORD);
  await page.locator("#kc-login").click();
  await page.locator("#otp").waitFor({ timeout: 20000 });
  check("the identity provider asks for the authenticator code", true);
  await page.waitForTimeout((31 - (Date.now() / 1000) % 30) * 1000);   // a fresh code window: Keycloak refuses a reused code
  await page.locator("#otp").fill(totp(env.TEST_BUYER_TOTP));
  await page.locator("#kc-login").click();
  await page.waitForURL((u) => u.origin === "http://localhost:8448" && !u.search.includes("loginToken"), { timeout: 60000 });
  check("back in the app with the one-time login token removed from the address", !page.url().includes("loginToken"));
  check("signed in: chat list shown", await page.getByRole("button", { name: "New chat" }).waitFor({ timeout: 30000 }).then(() => true, () => false));
  await page.getByRole("button", { name: "Profile" }).click();
  await page.waitForTimeout(1500);
  const shown = await page.getByLabel("Display name").inputValue();
  check(`CONNECT account named from the identity provider (shown: "${shown}")`, shown === "Test Buyer");
  if (shots) await page.screenshot({ path: `${shots}/T003_connect_sso_signed_in.png` });
  await page.getByRole("button", { name: "Sign out" }).click();
  check("signed out back to the sign-in screen", await page.getByRole("button", { name: "Sign in with your POVU account" }).waitFor({ timeout: 20000 }).then(() => true, () => false));
  await page.goto("http://localhost:8448/?loginToken=not-a-real-token");
  check("a forged login token does not sign anyone in", await page.getByRole("button", { name: "Sign in with your POVU account" }).waitFor({ timeout: 20000 }).then(() => true, () => false));
} catch (e) {
  check(`no unexpected error (${String(e.message || e).split("\n")[0].slice(0, 160)})`, false);
} finally {
  await browser.close();
}
process.exit(ok ? 0 : 1);
