// M60 UIx browser checks (headless Playwright, desktop 1366x768 + mobile 375x812): loads, no console errors, axe serious/critical, main action.
// usage (from the worktree root, stack from the local uix launcher): node coordination/milestones/M60/evidence/uix_gaps/browser_check.mjs <check> [more checks]
// env: UIX_FE (default http://localhost:3271), UIX_PW, UIX_TOTP (synthetic persona password and TOTP seed, never printed), UIX_USER (default m52_owner)
import { createRequire } from "node:module";
import { createHmac } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
const require = createRequire(path.resolve("frontend/package.json"));
const { chromium } = require("playwright");
const AxeBuilder = require("@axe-core/playwright").default;
const FE = process.env.UIX_FE || "http://localhost:3271";
const OUT = path.resolve("coordination/milestones/M60/evidence/uix_gaps/browser");
const VPS = { desktop: { width: 1366, height: 768 }, mobile: { width: 375, height: 812 } };
const b32 = (s) => { const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = ""; for (const c of s.replace(/=+$/, "").toUpperCase()) bits += A.indexOf(c).toString(2).padStart(5, "0"); const o = []; for (let i = 0; i + 8 <= bits.length; i += 8) o.push(parseInt(bits.slice(i, i + 8), 2)); return Buffer.from(o); };
const totp = (seed) => { const c = Buffer.alloc(8); c.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000))); const h = createHmac("sha1", b32(seed)).update(c).digest(); const o = h[h.length - 1] & 15; return String((h.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, "0"); };

async function login(page, user) {
  await page.goto(`${FE}/login`, { waitUntil: "load" });
  await page.waitForTimeout(2500);
  await page.getByTestId("login-username").fill(user || process.env.UIX_USER || "m52_owner");
  await page.getByTestId("login-password").fill(process.env.UIX_PW);
  await page.getByTestId("login-submit").click();
  await page.waitForURL(/\/auth\/2fa|\/dashboard/, { timeout: 90000 });
  if (/\/auth\/2fa/.test(page.url())) {
    for (let i = 0; i < 3 && !/\/dashboard/.test(page.url()); i++) {
      await page.waitForTimeout(2000);
      await page.locator("#code").fill(totp(process.env.UIX_TOTP));
      await page.locator("form button[type=submit]").click();
      await page.waitForURL(/\/dashboard/, { timeout: 40000 }).catch(() => {});
    }
  }
  if (!/\/dashboard/.test(page.url())) throw new Error("login failed");
}

// check = { route, ready: text|regexp visible, action?: async (page, ctx) => string (note), name }
export const checks = {};
const results = [];

async function runCheck(name, vpName) {
  const chk = checks[name];
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: VPS[vpName] });
  const page = await ctx.newPage();
  const consoleErrors = [], badResponses = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 200)); });
  page.on("pageerror", (e) => consoleErrors.push("pageerror: " + String(e.message).slice(0, 200)));
  page.on("response", (r) => { if (r.status() >= 400 && /\/api\//.test(r.url())) badResponses.push(`${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}`); });
  const res = { check: name, viewport: vpName, route: chk.route, ok: false };
  try {
    await login(page, chk.user);
    const BE = process.env.UIX_BE || "http://localhost:8271";
    const api = async (method, p, data) => {
      const company = await page.evaluate(() => localStorage.getItem("erp_company"));
      const r = await page.request.fetch(BE + p, { method, data, headers: { Origin: FE, ...(company ? { "X-Company-Id": company } : {}) } });
      let body = null; try { body = await r.json(); } catch {}
      return { status: r.status(), body };
    };
    const seed = chk.seed ? await chk.seed({ api, vpName }) : {};
    const route = typeof chk.route === "function" ? chk.route(seed) : chk.route;
    res.route = route;
    if (chk.mock) await chk.mock(page, { FE, BE, seed });
    await page.goto(`${FE}${route}`, { waitUntil: "load", timeout: 120000 });
    await page.getByText(typeof chk.ready === "function" ? chk.ready(seed) : chk.ready).first().waitFor({ timeout: 60000 });
    await page.waitForTimeout(1500);
    consoleErrors.length = 0; badResponses.length = 0;
    const ax = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    res.axe = ax.violations.filter((v) => ["serious", "critical"].includes(v.impact)).map((v) => `${v.id}:${v.nodes.length}`);
    const noScroll = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
    res.no_sideways_scroll = noScroll;
    if (chk.action) res.action = await chk.action(page, { vpName, api, seed });
    await page.waitForTimeout(500);
    res.console_errors = consoleErrors.filter((c) => !(chk.allowConsole || []).some((rx) => rx.test(c))).slice(0, 5);
    res.bad_api_responses = badResponses.filter((b) => !(chk.allow || []).some((a) => b.includes(a))).slice(0, 8);
    await page.screenshot({ path: path.join(OUT, `${name}-${vpName}.jpg`), type: "jpeg", quality: 50 });
    res.ok = res.axe.length === 0 && res.console_errors.length === 0 && res.bad_api_responses.length === 0 && noScroll && !String(res.action).startsWith("FAIL");
  } catch (e) { res.error = String(e.message).split("\n")[0].slice(0, 300); try { await page.screenshot({ path: path.join(OUT, `${name}-${vpName}-error.jpg`), type: "jpeg", quality: 50 }); } catch {} }
  await browser.close();
  return res;
}

if (import.meta.url === new URL(process.argv[1], "file://").href || true) {
  const mod = await import("./browser_checks.mjs");
  Object.assign(checks, mod.checks);
  fs.mkdirSync(OUT, { recursive: true });
  const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(checks);
  for (const n of names) for (const v of Object.keys(VPS)) { const r = await runCheck(n, v); results.push(r); console.log(JSON.stringify(r)); }
  fs.writeFileSync(path.join(OUT, `${names.join("+")}.json`), JSON.stringify(results, null, 1));
  process.exit(results.every((r) => r.ok) ? 0 : 1);
}
