// M55.S02.T001 language and layout sweep of the POVU CONNECT app on the real local Synapse: staff (admin login of a synthetic user),
// partner (@p-, ERP-style JWT) and supplier (@s-, ERP-style JWT) in EN, SW and TR at phone (390x844) and desktop (1366x900).
// For each: the role's tabs only (partner: no Alerts; supplier: no Alerts/Orders), tab labels in the chosen language (from src/i18n.ts),
// every tab opens without a raw translation key on screen and without sideways scrolling on the phone. One screenshot per case.
// Prints no secret; accounts erased afterwards.
// Usage: node connect/app/e2e/lang_sweep.mjs [evidence dir]   (env: CONNECT_ADMIN_URL/TOKEN, CONNECT_JWT_SECRET from connect/.local/.env)
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { chromium } from "../../../frontend/node_modules/playwright/index.mjs";

const [shots] = process.argv.slice(2);
const env = process.env, HS = env.CONNECT_ADMIN_URL.replace(/\/$/, ""), APP = "http://localhost:8448", DOM = "connect.povu-demo.test";
let ok = true;
const check = (name, cond) => { ok &&= !!cond; console.log(`${cond ? "PASS" : "FAIL"} ${name}`); };
const src = readFileSync(new URL("../src/i18n.ts", import.meta.url), "utf8");
const S = {};
for (const m of src.matchAll(/^\s*"([\w.]+)":\s*\{(.*?)\},?\s*$/gms)) {
  S[m[1]] = {};
  for (const l of ["en", "sw", "tr"]) S[m[1]][l] = (m[2].match(new RegExp(`${l}:\\s*"((?:[^"\\\\]|\\\\.)*)"`)) ?? [])[1];
}
const KEYS = Object.keys(S);
const api = async (token, method, path, body) => {
  const r = await fetch(HS + path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => ({})) };
};
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
const jwtLogin = async (sub) => {
  const now = Math.floor(Date.now() / 1000), h = b64({ alg: "HS256", typ: "JWT" }), p = b64({ sub, iss: "povu-erp", aud: "povu-connect", iat: now, exp: now + 120 });
  const token = `${h}.${p}.${createHmac("sha256", env.CONNECT_JWT_SECRET).update(`${h}.${p}`).digest("base64url")}`;
  const r = await (await fetch(HS + "/_matrix/client/v3/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: "org.matrix.login.jwt", token }) })).json();
  return { userId: r.user_id, deviceId: r.device_id, accessToken: r.access_token };
};
const hex = () => crypto.randomUUID().replace(/-/g, "");
const s = hex().slice(0, 8), made = [];
const browser = await chromium.launch();
try {
  const smx = `@sweep${s}:${DOM}`;
  await api(env.CONNECT_ADMIN_TOKEN, "PUT", `/_synapse/admin/v2/users/${encodeURIComponent(smx)}`, { displayname: "Achieng Dispatcher" });
  const lg = await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/users/${encodeURIComponent(smx)}/login`, {});
  const who = await api(lg.json.access_token, "GET", "/_matrix/client/v3/account/whoami");
  const people = {
    staff: { userId: smx, deviceId: who.json.device_id, accessToken: lg.json.access_token },
    partner: await jwtLogin(`p-${hex()}`), supplier: await jwtLogin(`s-${hex()}`),
  };
  made.push(...Object.values(people).map((p) => p.userId));
  const TABS = { staff: ["chats", "calls", "orders", "alerts", "profile"], partner: ["chats", "calls", "orders", "profile"], supplier: ["chats", "calls", "profile"] };
  for (const [cls, me] of Object.entries(people)) for (const lang of ["en", "sw", "tr"]) for (const [size, vp] of [["phone", { width: 390, height: 844 }], ["desktop", { width: 1366, height: 900 }]]) {
    const ctx = await browser.newContext({ viewport: vp });
    await ctx.addInitScript((x) => { localStorage.setItem("povu.connect.session", x.me); localStorage.setItem("povu.connect.lang", x.lang); }, { me: JSON.stringify(me), lang });
    const page = await ctx.newPage();
    await page.goto(APP + "/");
    const nav = page.getByRole("navigation");
    await nav.waitFor({ timeout: 60000 });
    const labels = (await nav.getByRole("button").allInnerTexts()).map((x) => x.replace(/\d+/g, "").trim());
    const want = TABS[cls].map((k) => S[`tab.${k}`][lang]);
    const tabsOk = want.length === labels.length && want.every((w, i) => labels[i] === w);
    let raw = [], wide = false;
    for (const w of want) {
      await nav.getByRole("button", { name: w }).click();
      await page.waitForTimeout(600);
      const text = await page.locator("body").innerText();
      raw.push(...KEYS.filter((k) => k.includes(".") && new RegExp(`(^|\\s)${k.replace(".", "\\.")}(\\s|$)`).test(text)));
      if (size === "phone") wide ||= await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1);
    }
    check(`${cls} ${lang} ${size}: tabs ${JSON.stringify(labels)}${tabsOk ? "" : ` want ${JSON.stringify(want)}`}, no raw keys${raw.length ? ` (${raw})` : ""}${size === "phone" ? ", no sideways scroll" : ""}`,
      tabsOk && !raw.length && !wide);
    await nav.getByRole("button", { name: want[0] }).click();
    if (shots && (size === "phone" || lang === "en")) await page.screenshot({ path: `${shots}/S02_lang_${cls}_${lang}_${size}.png` });
    await ctx.close();
  }
} catch (e) {
  console.log("FAIL error", String(e).slice(0, 300));
  ok = false;
} finally {
  for (const mx of made) await api(env.CONNECT_ADMIN_TOKEN, "POST", `/_synapse/admin/v1/deactivate/${encodeURIComponent(mx)}`, { erase: true });
  await browser.close();
}
console.log(ok ? "ALL PASS" : "SOME FAILED");
process.exit(ok ? 0 : 1);
