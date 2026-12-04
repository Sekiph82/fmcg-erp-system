// Message backup end to end in a real browser (Chromium via the ERP frontend's Playwright), synthetic users only.
// Device 1 sends a private message and turns backup on; sign-out wipes it; device 2 cannot read the message until the
// recovery key is entered; a wrong key is refused. The password and the recovery key are never printed.
// Usage: node connect/app/e2e/backup.mjs <file holding the synthetic user's password> [evidence dir]
import { readFileSync } from "node:fs";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const BASE = "http://localhost:8448/";
const USER = process.env.BACKUP_USER || "trial-neema", PEER = "Juma";   // a fresh account: backup must start off
const password = readFileSync(process.argv[2], "utf8").trim();
const shots = process.argv[3];
const text = `POVU Surface Cleaner 1 L sample for the depot ${Date.now()}`;
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const seen = (page, what, timeout = 20000) => page.getByText(what).first().waitFor({ timeout }).then(() => true, () => false);

const browser = await chromium.launch();
const page = await (await browser.newContext({ locale: "en-US", viewport: { width: 375, height: 812 } })).newPage();
const signIn = async () => {
  await page.goto(BASE);
  await page.getByLabel("Username").fill(USER);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: "New chat" }).waitFor({ timeout: 30000 });
};
const openPeer = async () => {
  await page.getByRole("button", { name: "Chats" }).click();
  await page.getByText(PEER, { exact: true }).first().click();
};

try {
  await signIn();
  await page.getByRole("button", { name: "New chat" }).click();
  await page.getByLabel("Search people by name").fill(PEER);
  await page.locator(".chat-row", { hasText: PEER }).first().click();
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  check("device 1 sends a private message", await seen(page, text) && await seen(page, "Sent"));
  await page.getByRole("button", { name: "Back" }).click();

  await page.getByRole("button", { name: "Profile" }).click();
  check("backup starts off", await seen(page, "Turn on backup to read them"));
  await page.getByLabel("Your password (to confirm it is you)").fill(password);
  await page.getByRole("button", { name: "Turn on backup" }).click();
  const keyBox = page.locator("code.recovery-key");
  await keyBox.waitFor({ timeout: 60000 }).catch(() => {});
  const key = ((await keyBox.textContent().catch(() => "")) || "").trim();
  check("recovery key shown once (48 characters in groups)", key.replace(/\s/g, "").length === 48);
  await page.getByRole("button", { name: "I have saved it" }).click();
  check("backup is on for device 1", await seen(page, "Backup is on for this device."));
  await page.waitForTimeout(10000);   // let the key backup upload run

  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn();
  await openPeer();
  check("device 2 cannot read the old private message yet", await seen(page, "cannot be read on this device yet"));
  await page.getByRole("button", { name: "Back" }).click();
  await page.getByRole("button", { name: "Profile" }).click();
  check("device 2 asks for the recovery key", await seen(page, "Enter your recovery key"));
  if (shots) await page.screenshot({ path: `${shots}/T002_app_backup_locked.png` });
  const wrong = key.slice(0, -1) + (key.endsWith("a") ? "b" : "a");
  await page.getByLabel("Recovery key").fill(wrong);
  await page.getByRole("button", { name: "Unlock" }).click();
  check("a wrong recovery key is refused", await seen(page, "That recovery key does not match."));
  await page.getByLabel("Recovery key").fill(key);
  await page.getByRole("button", { name: "Unlock" }).click();
  check("the right recovery key unlocks the backup", await seen(page, "Backup is on for this device.", 60000));
  await openPeer();
  check("device 2 reads the old private message after restore", await seen(page, text, 60000));
  if (shots) await page.screenshot({ path: `${shots}/T002_app_backup_restored.png` });
} catch (e) {
  check(`no unexpected error (${String(e.message || e).split("\n")[0].slice(0, 160)})`, false);
} finally {
  await browser.close();
}
process.exit(ok ? 0 : 1);
