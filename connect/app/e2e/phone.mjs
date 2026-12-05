// POVU CONNECT partner phone sign-in end to end: app -> ERP (SMS code to the number on record) -> ERP-signed JWT -> Synapse.
// The ERP runs with OTP_DEV_DELIVERY_MODE (local SMS sink = its log); the code is read from that log and never printed.
// Usage: node connect/app/e2e/phone.mjs <erp log file> <phone on record, e.g. "+254 700 100 200"> <expected display name> [evidence dir]
import { readFileSync } from "node:fs";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [log, phone, expectedName, shots] = process.argv.slice(2);
const e164 = "+" + phone.replace(/\D/g, "").replace(/^0(\d{9})$/, "254$1");
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const codes = () => [...readFileSync(log, "utf8").matchAll(/\[DEV OTP SMS\] To=(\S+) OTP=(\d{6})/g)].filter((m) => m[1] === e164).map((m) => m[2]);
const nextCode = async (before) => {
  for (let i = 0; i < 40; i++) { const c = codes(); if (c.length > before) return c.at(-1); await new Promise((r) => setTimeout(r, 250)); }
  return null;
};

const browser = await chromium.launch();
const page = await (await browser.newContext({ locale: "en-US", viewport: { width: 375, height: 812 } })).newPage();
const toPhone = async () => {
  await page.goto("http://localhost:8448/");
  await page.getByRole("button", { name: "Customer, distributor or supplier? Sign in with your phone" }).click();
};
try {
  await toPhone();                                                         // unknown number: same screen, no SMS
  const before = codes().length;
  await page.getByLabel("Phone number registered with POVU").fill("+254 799 999 001");
  await page.getByRole("button", { name: "Send code" }).click();
  const unknownText = await page.getByText("If this number is registered").textContent();
  check("unknown number: the same answer, no code sent", unknownText && codes().length === before);

  await toPhone();
  await page.getByLabel("Phone number registered with POVU").fill(phone);
  await page.getByRole("button", { name: "Send code" }).click();
  await page.getByLabel("Code").waitFor();
  const code = await nextCode(before);
  check("a 6-digit code went to the number on record (local SMS sink)", !!code);
  await page.getByLabel("Code").fill(String((Number(code) + 1) % 1000000).padStart(6, "0"));
  await page.getByRole("button", { name: "Sign in" }).click();
  check("a wrong code is refused", await page.getByRole("alert").filter({ hasText: "The code is wrong or has expired" }).waitFor({ timeout: 10000 }).then(() => true, () => false));
  if (shots) await page.screenshot({ path: `${shots}/T003_phone_code.png` });
  await page.getByLabel("Code").fill(code);
  await page.getByRole("button", { name: "Sign in" }).click();
  check("signed in with the right code: chat list shown", await page.getByRole("button", { name: "New chat" }).waitFor({ timeout: 30000 }).then(() => true, () => false));
  await page.getByRole("button", { name: "Profile" }).click();
  await page.waitForTimeout(1500);
  const shown = await page.getByLabel("Display name").inputValue();
  check(`CONNECT account named from the ERP partner record (shown: "${shown}")`, shown === expectedName);
  if (shots) await page.screenshot({ path: `${shots}/T003_phone_signed_in.png` });
  const replay = await page.evaluate(async ([p, c]) => (await fetch("/erp-api/api/v1/portal-self/connect/otp/verify",
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ phone: p, code: c }) })).status, [phone, code]);
  check("the used code cannot be replayed (401)", replay === 401);
  const forged = await page.evaluate(async () => (await fetch("/_matrix/client/v3/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: "org.matrix.login.jwt", token: "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJwLWZvcmdlZCJ9.c2lnbmF0dXJl" }) })).status);
  check("a forged JWT is refused by Synapse (403)", forged === 403);
} catch (e) {
  check(`no exception (${e.message.split("\n")[0]})`, false);
  console.log("screen:", (await page.locator("body").innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 300));
} finally {
  await browser.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
