#!/usr/bin/env node
/**
 * M52.S02.T002 - drive the REAL app from coordination/milestones/M52/personas/matrix.json.
 *
 *   node e2e/persona-matrix.mjs --persona S.sales_manager,M52.S02.T045.P25 --locale en,sw --viewport desktop,mobile --workers 3
 *
 * Env: M52_PERSONA_PASSWORD (required), M52_PERSONA_TOTP_SEED (staff personas with 2FA),
 *      E2E_BASE_URL (default http://localhost:3252), E2E_API_URL (default http://localhost:8252)
 * Flags: --persona <ids|role names|all>  --locale en,sw,tr  --viewport desktop,mobile  --workers N
 *        --screen <substring>  --limit N (rows per persona, for a quick proof)  --retry (redo FAIL/BLOCKED)  --force (redo all)
 *        --merge-matrix (write the statuses back into matrix.json)  --no-sweep (skip the button sweep)  --no-shots
 * Output: results/<persona>.json (per cell), results/shots/<persona>/<locale>-<viewport>/<screen>.jpg (JPEG q50, <=1280 wide).
 *
 * What it checks (only rows of type route/denied; action rows and the other global rows stay PENDING for the manual walk):
 *  ALLOW route : opens the route (and the tab); no error boundary; no 401/403/5xx from the API; no uncaught page error;
 *                non-empty main region; then a safe button sweep (every non-GET API call is aborted, so nothing can be saved,
 *                sent or deleted); a dialog/form that opens is closed with Cancel/Close/Escape.
 *  DENY route  : opens it directly; passes when redirected away, an access-denied state shows, or (tabs) the tab button is absent;
 *                fails when the page renders data instead.
 */
import { chromium } from "playwright";
import { createHmac } from "node:crypto";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const PERS = path.join(ROOT, "coordination", "milestones", "M52", "personas");
const RESULTS = path.join(PERS, "results");
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(`--${n}`);
const opt = (n, d) => { const i = argv.indexOf(`--${n}`); return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[i + 1] : d; };

const BASE = (process.env.E2E_BASE_URL || "http://localhost:3252").replace(/\/$/, "");
const API = (process.env.E2E_API_URL || "http://localhost:8252").replace(/\/$/, "");
const PASSWORD = process.env.M52_PERSONA_PASSWORD || "";
const TOTP_SEED = process.env.M52_PERSONA_TOTP_SEED || "";
const LOCALES = opt("locale", "en,sw,tr").split(",");
const VIEWPORTS = opt("viewport", "desktop,mobile").split(",");
const WORKERS = Number(opt("workers", "2"));
const FILTER = opt("persona", "all");
const SCREEN = opt("screen", "");
const LIMIT = Number(opt("limit", "0"));
const SETTLE_MS = Number(opt("settle-ms", "2500"));
if (!PASSWORD) { console.error("M52_PERSONA_PASSWORD is required"); process.exit(2); }
const VP = { desktop: { width: 1280, height: 800 }, mobile: { width: 375, height: 812 } };

// ---------------------------------------------------------------- tiny TOTP (RFC 6238, SHA-1, 30 s, 6 digits)
function b32(s) { const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = ""; for (const c of s.replace(/=+$/, "").toUpperCase()) bits += A.indexOf(c).toString(2).padStart(5, "0"); const out = []; for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2)); return Buffer.from(out); }
function totp(seed, t = Date.now()) {
  const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(t / 30000)));
  const h = createHmac("sha1", b32(seed)).update(ctr).digest(); const o = h[h.length - 1] & 15;
  return String(((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000)).padStart(6, "0");
}

// ---------------------------------------------------------------- matrix
const matrix = JSON.parse(fs.readFileSync(path.join(PERS, "matrix.json"), "utf8"));
const extDefs = Object.fromEntries(matrix.external_persona_defs.map((p) => [p.id, p]));
function personaIds() {
  const all = Object.keys(matrix.personas);
  if (FILTER === "all") return all;
  const want = FILTER.split(",");
  return all.filter((id) => want.some((w) => id === w || id === `S.${w}` || extDefs[id]?.key === w));
}
function loginSpec(pid) {
  if (pid.startsWith("S.")) return { kind: "staff", username: `m52_${pid.slice(2)}`, twofa: matrix.personas[pid].flags && needs2fa(pid) };
  const d = extDefs[pid];
  const k = d.login.kind;
  if (k === "portal") return { kind: "portal", email: d.email };
  if (k === "supplier") return { kind: "supplier", email: d.email };
  if (k === "staff_link" || k === "staff_perms" || k === "company_access" || k === "staff_role") return { kind: "staff", username: d.username, twofa: false };
  if (d.key === "mcp_client") return { kind: "staff", username: "m52_api_client_pat", twofa: false };   // the MCP token is minted by a staff login
  return { kind: "none" };
}
const needs2fa = (pid) => ["owner", "admin"].includes(pid.slice(2)) || matrix.personas[pid].rows.some((r) => r.id.endsWith("global:two_factor") && r.expect === "ALLOW");

// ---------------------------------------------------------------- helpers
const safe = (s) => s.replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 90);
function resultsFile(pid) { return path.join(RESULTS, `${safe(pid)}.json`); }
function loadResults(pid) { try { return JSON.parse(fs.readFileSync(resultsFile(pid), "utf8")); } catch { return { persona: pid, cells: {} }; } }
function saveResults(pid, data) { fs.mkdirSync(RESULTS, { recursive: true }); data.updated = new Date().toISOString(); fs.writeFileSync(resultsFile(pid) + ".tmp", JSON.stringify(data)); fs.renameSync(resultsFile(pid) + ".tmp", resultsFile(pid)); }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const CANCEL_RE = /^(cancel|close|dismiss|ghairi|funga|sitisha|iptal|kapat|vazge[cç]|x|×)$/i;
// never click: anything that saves, sends, deletes, approves, pays, publishes, syncs, runs, imports or signs out (en/sw/tr).
const SKIP_RE = /(delete|remove|archive|reject|approve|submit|send|publish|post\b|pay\b|charge|refund|sync|import|run\b|generate|execute|activate|deactivate|disable|enable|revoke|reset|cancel|void|confirm|save|log ?out|sign ?out|download|export|upload|schedule|launch|start|stop|pause|resume|close|futa|ondoa|kataa|idhinisha|tuma|chapisha|lipa|hifadhi|thibitisha|toka|pakua|sil|kald[iı]r|reddet|onayla|g[öo]nder|yay[ıi]nla|[öo]de|kaydet|[çc][ıi]k[ıi][şs]|indir|d[ıi]şa|içe|ba[şs]lat|durdur)/i;



async function login(page, spec) {
  if (spec.kind === "none") return { ok: true, note: "anonymous" };
  if (spec.kind === "staff") {
    await page.goto(`${BASE}/login`, { waitUntil: "load", timeout: 120000 });
    await settle(page); // the form is controlled: filling before hydration loses the text
    await page.getByTestId("login-username").fill(spec.username);
    await page.getByTestId("login-password").fill(PASSWORD);
    await page.getByTestId("login-submit").click();
    try { await page.waitForURL(/\/auth\/2fa|\/dashboard|\/auth\/change-password/, { timeout: 120000 }); } catch { return { ok: false, note: "no redirect after login: " + (await page.getByTestId("login-error").textContent().catch(() => "")) }; }
    if (/\/auth\/2fa/.test(page.url()) && !/enroll/.test(page.url())) {
      if (!TOTP_SEED) return { ok: false, note: "2FA required, M52_PERSONA_TOTP_SEED not set" };
      // the server refuses a TOTP code that was already used (replay protection): parallel jobs of the same persona share the 30 s
      // window, so on refusal wait for the next window and try a fresh code (up to 4 windows)
      // Every job of one persona (3 locales x 2 viewports, up to 6 in parallel) signs in with the SAME secret and each code is accepted once:
      // queue the code step per secret and give each job its own 30 s window, so none runs out of attempts (owner/admin 2FA refusals blocked 543 cells and,
      // with them, the ALLOW sightings that every DENY action row needs).
      // The server has no TOTP replay protection (a code is valid for +-30 s), so jobs need no queue: queueing made the pending 2FA
      // session expire while waiting. Under load the verify call can be slow, so wait long for the redirect; retry with a fresh code
      // only when the page shows a refusal.
      let passed = false;
      for (let attempt = 0; attempt < 3 && !passed; attempt++) {
        if (attempt > 0) await page.waitForTimeout(2000);
        await settle(page);
        await page.locator("#code").fill(totp(TOTP_SEED));
        await page.locator("form button[type=submit]").click();
        try { await page.waitForURL(/\/dashboard/, { timeout: 60000 }); passed = true; } catch { /* refused or slow: fresh code */ }
      }
      if (!passed) return { ok: false, note: "2FA code refused" };
      return { ok: /\/dashboard/.test(page.url()), note: page.url(), twofa: true };
    }
    return { ok: /\/dashboard/.test(page.url()), note: page.url() };
  }
  const home = spec.kind === "portal" ? "/portal" : "/supplier";
  await page.goto(`${BASE}${home}/login`, { waitUntil: "load", timeout: 120000 });
  await settle(page);
  await page.locator("input[type=email]").fill(spec.email);
  await page.locator("input[type=password]").fill(PASSWORD);
  await page.locator("form button").last().click();
  try { await page.waitForURL(new RegExp(`${home}$|${home}\\?`), { timeout: 30000 }); } catch { return { ok: false, note: "partner login failed" }; }
  return { ok: true, note: page.url() };
}

function rowUrl(pid, row) {
  const s = matrix.screens[row.screen];
  if (s) { // staff screens
    let u = s.route;
    if (s.kind === "tab") u += `?tab=${s.tab_key}`;
    return { url: u, screen: s };
  }
  if (row.route) return { url: row.route, screen: null };
  return { url: null, screen: null };
}

async function collect(page) {
  const net = [], errs = [];
  const onResp = (r) => { const u = r.url(); if (r.status() === 401 && /\/api\/v1\/auth\/(me|refresh)$/.test(u)) return; /* the shared provider probes the staff session on every page */ if (u.startsWith(API) && (r.status() === 401 || r.status() === 403 || r.status() >= 500)) net.push(`${r.status()} ${r.request().method()} ${u.replace(API, "")}`.slice(0, 160)); };
  const onErr = (e) => errs.push(String(e.message || e).slice(0, 200));
  page.on("response", onResp); page.on("pageerror", onErr);
  return { net, errs, stop: () => { page.off("response", onResp); page.off("pageerror", onErr); } };
}

const BOUNDARY_RE = /application error|a client-side exception|something went wrong|unhandled runtime error|internal server error/i;

async function settle(page) {
  await page.waitForLoadState("domcontentloaded").catch(() => {});
  await page.waitForLoadState("networkidle", { timeout: SETTLE_MS }).catch(() => {});   // pages poll (notifications), so idle is rarely reached: cap the wait
  await sleep(250);
}

async function mainText(page) {
  return (await page.evaluate(() => { const m = document.querySelector("main, [role=main]") || document.body; return (m.innerText || "").trim(); }).catch(() => ""));
}

// A page that is still fetching (auth probe, data) shows nothing or just "Loading...": judge it only once it has decided what to show.
const LOADING_RE = /^(loading|inapakia|y[uü]kleniyor|please wait|tafadhali subiri|l[uü]tfen bekleyin)\b[\s.…]*$/i;
const isBlank = (t) => t.length < 15 || LOADING_RE.test(t);
/** Poll (up to ms) until the access-denied state shows, `stop()` says the page was left, or the main region has real content. */
async function decided(page, ms = 20000, stop = () => false) {
  const t0 = Date.now(); let txt = "";
  for (;;) {
    if (await page.getByTestId("access-denied").count()) return { denied: true, txt: await mainText(page) };
    if (stop()) return { denied: false, left: true, txt: "" };
    txt = await mainText(page);
    if (!isBlank(txt)) return { denied: false, txt };
    if (Date.now() - t0 > ms) return { denied: false, txt, timedOut: true };
    await sleep(400);
  }
}

async function sweep(page, mobile) {
  const done = [];
  const blocked = [];
  const handler = (route) => { const m = route.request().method(); if (m === "GET" || m === "HEAD" || m === "OPTIONS") return route.continue(); blocked.push(`${m} ${route.request().url().replace(API, "")}`.slice(0, 120)); return route.abort(); };
  await page.route(`${API}/**`, handler);
  try {
    const start = page.url();
    const labels = await page.evaluate(() => {
      const root = document.querySelector("main, [role=main]") || document.body;
      const out = []; root.querySelectorAll("button:not([disabled]):not([aria-disabled=true]), [role=button]:not([aria-disabled=true])").forEach((b, i) => {
        const r = b.getBoundingClientRect(); const t = (b.innerText || b.getAttribute("aria-label") || "").trim().replace(/\s+/g, " ");
        if (r.width > 0 && r.height > 0 && t && t.length < 60 && !b.closest("[role=tablist],[data-tab-key],nav,[data-testid=sidebar]") && !b.hasAttribute("data-tab-key")) out.push({ i, t });
      }); return out;
    });
    const cands = labels.filter((l) => !SKIP_RE.test(l.t)).slice(0, 6);
    for (const c of cands) {
      const btn = page.locator("main button:not([disabled]), main [role=button]").filter({ hasText: c.t }).first();
      const before = await page.evaluate(() => document.querySelectorAll("input,textarea,select,[role=dialog]").length).catch(() => 0);
      try { await btn.click({ timeout: 3000 }); } catch { done.push({ button: c.t, result: "not_clickable" }); continue; }
      await sleep(500);
      if (page.url() !== start) { done.push({ button: c.t, result: "navigated" }); await page.goBack({ waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page); continue; }
      const after = await page.evaluate(() => ({ n: document.querySelectorAll("input,textarea,select,[role=dialog]").length, dlg: !!document.querySelector("[role=dialog],[aria-modal=true],.fixed.inset-0") })).catch(() => ({ n: 0, dlg: false }));
      const opened = after.dlg || after.n > before;
      if (opened) {
        const cancel = page.locator("[role=dialog] button, [aria-modal=true] button, .fixed.inset-0 button, form button").filter({ hasText: CANCEL_RE }).first();
        if (await cancel.count()) await cancel.click({ timeout: 2000 }).catch(() => {}); else await page.keyboard.press("Escape").catch(() => {});
        await sleep(300);
        const still = await page.evaluate(() => !!document.querySelector("[role=dialog],[aria-modal=true]")).catch(() => false);
        if (still) await page.keyboard.press("Escape").catch(() => {});
      }
      done.push({ button: c.t, result: opened ? "opened_and_closed" : "no_visible_effect" });
    }
  } finally { await page.unroute(`${API}/**`, handler).catch(() => {}); }
  return { done, blockedMutations: blocked };
}

async function checkAllow(page, pid, row, url, ctx, opts) {
  const col = await collect(page);
  const t0 = Date.now();
  let status = "PASS", why = [];
  try {
    await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 });
    await settle(page);
    const finalUrl = page.url();
    if (/\/login(\?|$)/.test(finalUrl) && !/\/login/.test(url)) { status = "FAIL"; why.push("redirected to login (session lost)"); }
    let body = await page.evaluate(() => document.body.innerText || "");
    if (/Failed to load chunk|ChunkLoadError|Loading chunk \S+ failed/i.test(body)) {   // static asset fetch lost under load: reload once
      await page.reload({ waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
      await settle(page);
      body = await page.evaluate(() => document.body.innerText || "");
    }
    if (BOUNDARY_RE.test(body.slice(0, 4000))) { status = "FAIL"; why.push("error boundary text: " + body.slice(0, 160).replace(/\s+/g, " ")); }
    const dec = await decided(page);
    if (dec.denied) { status = "FAIL"; why.push("access-denied shown for an ALLOW row"); }
    if (!dec.denied && isBlank(dec.txt)) { status = "FAIL"; why.push(dec.txt ? `main region still "${dec.txt.slice(0, 30)}" after 20 s` : "empty main region"); }
    // sidebar must not hide the page content on mobile (menu closed) - checked by main being non-empty above
    col.stop(); // the page itself is judged here; the sweep aborts mutations on purpose, which can surface as unhandled "Failed to fetch"
    if (opts.sweep && status === "PASS" && ctx.sweepEnabled && !col.net.length && !col.errs.length) {
      const col2 = await collect(page);
      ctx.sweepInfo = await sweep(page, opts.mobile);
      col2.stop();
      ctx.sweepInfo.pageErrorsAfterAbort = col2.errs.slice(0, 3);
    }
  } catch (e) { status = "FAIL"; why.push("exception: " + String(e.message).slice(0, 160)); }
  col.stop();
  if (col.net.length) { status = "FAIL"; why.push("network: " + col.net.slice(0, 3).join("; ")); }
  if (col.errs.length) { status = "FAIL"; why.push("uncaught: " + col.errs.slice(0, 2).join("; ")); }
  return { status, why, ms: Date.now() - t0 };
}

async function checkDeny(page, pid, row, url, screen) {
  const col = await collect(page);
  const t0 = Date.now(); let status = "PASS", why = [];
  try {
    if (screen && screen.kind === "tab") {
      await page.goto(BASE + screen.route + `?tab=${screen.tab_key}`, { waitUntil: "domcontentloaded", timeout: 60000 });
      await settle(page);
      await decided(page);   // the tab bar only exists once auth and the workspace have rendered
      const wsDenied = await page.getByTestId("access-denied").count();
      const tabBtn = await page.locator(`[data-tab-key="${screen.tab_key}"]`).count();
      if (!wsDenied && tabBtn) { status = "FAIL"; why.push("tab button present although the tab is DENY"); }
    } else {
      await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 });
      await settle(page);
      const left0 = () => !page.url().includes(url.split("?")[0]) || /\/login/.test(page.url());
      const dec = await decided(page, 20000, left0);   // the guard answers after auth loads: judging at once saw a blank page and its later denial text as "rendered"
      const left = left0();
      const denied = dec.denied || (await page.getByTestId("access-denied").count());
      if (!left && !denied) {
        const txt = (await mainText(page)).slice(0, 200).replace(/\s+/g, " ");
        if (/not found|bulunamad|haikupatikana|hakuna|does not exist|yok/i.test(txt)) why.push("not-found state (the API refused, no data shown; the page shows it before its own permission gate)");
        else if (isBlank(txt)) why.push(`blank main region (${txt ? `"${txt}"` : "empty"}) after 20 s: no data shown`);
        else { status = "FAIL"; why.push("route rendered for a DENY row: " + txt); }
      }
    }
  } catch (e) { status = "FAIL"; why.push("exception: " + String(e.message).slice(0, 160)); }
  col.stop();
  if (col.errs.length) { status = "FAIL"; why.push("uncaught: " + col.errs.slice(0, 2).join("; ")); }
  return { status, why, ms: Date.now() - t0 };
}

const PORTAL_TAB_INDEX = { "home:order": 0, "tab:promotions": 1, "tab:orders": 2, "tab:statement": 3, "tab:claims": 4, "tab:support": 5, "tab:feedback": 6, "tab:points": 7 };
const SUPPLIER_TAB_INDEX = { "tab:pos": 0, "tab:docs": 1, "tab:payments": 2 };

async function partnerRow(page, spec, row, ctx) {
  const m = /^[^|]+\|ext:(portal|supplier):(.*)$/.exec(row.id); if (!m) return null;
  const [, realm, sid] = m; const t0 = Date.now(); let status = "PASS", why = [];
  const col = await collect(page);
  try {
    const home = realm === "portal" ? "/portal" : "/supplier";
    if (row.expect === "ALLOW" && row.type === "route") {
      if (sid === "login" || sid === "activate") { // anonymous pages: use a clean page without the session
        const c2 = await page.context().browser().newContext(); const p2 = await c2.newPage();
        await p2.addInitScript((l) => localStorage.setItem("povu.lang", l), ctx.locale);
        await p2.goto(`${BASE}${home}/${sid}`, { waitUntil: "domcontentloaded" }); await settle(p2);
        const t = await mainText(p2); if (t.length < 15) { status = "FAIL"; why.push("empty page"); }
        await c2.close();
      } else {
        await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page);
        const idx = (realm === "portal" ? PORTAL_TAB_INDEX : SUPPLIER_TAB_INDEX)[sid];
        if (idx !== undefined) {
          const tabs = page.locator("main nav[aria-label] button");
          if ((await tabs.count()) <= idx) { status = "FAIL"; why.push("tab button missing"); } else { await tabs.nth(idx).click(); await settle(page); }
        }
        const txt = await mainText(page); if (txt.length < 15) { status = "FAIL"; why.push("empty main"); }
        if (BOUNDARY_RE.test((await page.evaluate(() => document.body.innerText)).slice(0, 3000))) { status = "FAIL"; why.push("error boundary"); }
        if (ctx.sweepEnabled && status === "PASS") ctx.sweepInfo = await sweep(page);
      }
    } else if (row.expect === "DENY" && sid === "tab:payments") {   // type is "denied", not "route"
      await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page);
      await decided(page);
      if ((await page.locator("main nav[aria-label] button").count()) > 2) { status = "FAIL"; why.push("Payments tab present without the right"); }
    } else if (row.expect === "DENY" && row.type === "action_denied") {
      // a control of the SAME realm page that the persona's right hides (the row route is the page that holds it, not a route to refuse)
      await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page);
      await decided(page);
      const tabIdx = (realm === "portal" ? PORTAL_TAB_INDEX : SUPPLIER_TAB_INDEX)[{ "act:reorder": "tab:orders", "act:submit_claim": "tab:claims", "act:upload_document": "tab:docs" }[sid]];
      if (tabIdx !== undefined) { const tabs = page.locator("main nav[aria-label] button"); if ((await tabs.count()) > tabIdx) { await tabs.nth(tabIdx).click(); await settle(page); } }
      const present = realm === "portal"
        ? { "act:place_order": [ptr(ctx.locale, "portal.cart.place")], "act:reorder": [ptr(ctx.locale, "portal.orders.again")], "act:submit_claim": [ptr(ctx.locale, "portal.claim.submit")] }[sid]
        : { "act:acknowledge_po": ["Send response"], "act:propose_eta": ["Propose date"], "act:upload_document": ["Upload"] }[sid];   // supplier pages are English-only
      if (!present) return { status: "BLOCKED", why: [`no control label known for ${sid}`], ms: Date.now() - t0 };
      let enabled = 0;
      for (const lab of present) { const loc = page.locator("main button, main [role=button]").filter({ hasText: lab }); for (let i = 0; i < Math.min(await loc.count(), 6); i++) { const el = loc.nth(i); if ((await el.isVisible().catch(() => false)) && !(await el.evaluate((e) => e.disabled || e.getAttribute("aria-disabled") === "true").catch(() => true))) enabled++; } }
      if (enabled) { status = "FAIL"; why.push(`control "${present[0]}" is visible and enabled without the right`); }
    } else if (row.expect === "DENY" && row.route && row.route.startsWith("/api/")) {
      const r = await page.request.get(API + row.route.replace(/<[^>]+>/, "00000000-0000-4000-8000-000000000000").replace(/^\/api\/v1\/(portal-self|supplier-self)/, "/api/v1/$1"));
      if (![401, 403, 404, 422].includes(r.status())) { status = "FAIL"; why.push(`API answered ${r.status()}`); }
    } else if (row.expect === "DENY") {
      await page.goto(BASE + row.route, { waitUntil: "domcontentloaded" }); await settle(page);
      const left = () => !page.url().includes(row.route.split("?")[0]) || /\/login/.test(page.url());
      for (let i = 0; i < 20 && !left(); i++) await sleep(400);   // the realm guard redirects after its session probe answers
      if (!left() && !(await page.getByTestId("access-denied").count())) { status = "FAIL"; why.push("foreign realm route rendered: " + page.url()); }
    } else return null;
  } catch (e) { status = "FAIL"; why.push("exception: " + String(e.message).slice(0, 160)); }
  col.stop();
  // the shared provider probes the STAFF session (/auth/me, /auth/refresh) on partner pages; its 401 is expected, not a portal fault
  const net = col.net.filter((n) => !/ \/api\/v1\/auth\/(me|refresh)$/.test(n));
  if (net.length && row.expect === "ALLOW") { status = "FAIL"; why.push("network: " + net.slice(0, 3).join("; ")); }
  if (col.errs.length) { status = "FAIL"; why.push("uncaught: " + col.errs.slice(0, 2).join("; ")); }
  return { status, why, ms: Date.now() - t0 };
}

// ---------------------------------------------------------------- catalogs, ids, tokens, action evidence (shared across workers)
const CAT = (() => { try { return JSON.parse(fs.readFileSync(path.join(ROOT, "frontend", "src", "lib", "i18n", "messages", "staff_ui.json"), "utf8")); } catch { return {}; } })();
const tr = (locale, s) => (CAT[locale] && CAT[locale][s]) || s;
const PCAT = (() => { try { return JSON.parse(fs.readFileSync(path.join(ROOT, "frontend", "src", "lib", "i18n", "messages", "portal.json"), "utf8")); } catch { return {}; } })();   // portal.* keys (customer portal)
const ptr = (locale, key) => (PCAT[locale] && PCAT[locale][key]) || (PCAT.en && PCAT.en[key]) || key;
// One translated word can serve several English labels (sw "Futa" = Delete = Clear = Del; tr "Onayla" = Approve = Confirm = Acknowledge): a hit on such a word may be a different control.
const REV = {};
function sameWord(locale, label, hint) {
  if (locale === "en") return [];
  if (!REV[locale]) { REV[locale] = new Map(); for (const [k, v] of Object.entries(CAT[locale] || {})) { if (!REV[locale].has(v)) REV[locale].set(v, []); REV[locale].get(v).push(k); } }
  return (REV[locale].get(label) || []).filter((k) => k !== hint);
}
const shared = {
  file: (n) => path.join(RESULTS, n),
  read(n, d) { try { return JSON.parse(fs.readFileSync(this.file(n), "utf8")); } catch { return d; } },
  write(n, v) { fs.mkdirSync(RESULTS, { recursive: true }); fs.writeFileSync(this.file(n), JSON.stringify(v)); },
};
const IDS = shared.read("_ids.json", {});          // route pattern -> concrete id resolved from a parent list
const SEEN = shared.read("_actions_seen.json", {}); // "screen|hint|viewport" -> true when an ALLOW persona saw the control
const TOKENS = shared.read("_tokens.json", {});     // public route pattern -> concrete path (written by seed_personas.py)
const flushShared = () => { shared.write("_ids.json", IDS); shared.write("_actions_seen.json", SEEN); };
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const FAKE_ID = "00000000-0000-4000-8000-000000000001";

// ---------------------------------------------------------------- dynamic [id] routes
async function resolveId(page, pattern) {
  if (IDS[pattern]) return IDS[pattern];
  const parent = pattern.slice(0, pattern.indexOf("/["));
  const found = [];
  const onResp = async (r) => {
    try {
      if (!r.url().startsWith(API) || r.request().method() !== "GET" || r.status() !== 200) return;
      const ct = r.headers()["content-type"] || ""; if (!ct.includes("json")) return;
      const j = await r.json(); const arr = Array.isArray(j) ? j : (Array.isArray(j?.items) ? j.items : Array.isArray(j?.data) ? j.data : []);
      for (const it of arr.slice(0, 3)) if (it && typeof it.id === "string" && UUID_RE.test(it.id)) found.push(it.id);
    } catch { /* not json */ }
  };
  page.on("response", onResp);
  try { await page.goto(BASE + parent, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); } catch { /* ignore */ }
  const hrefIds = await page.evaluate((re) => [...document.querySelectorAll("a[href]")].map((a) => a.getAttribute("href") || "").filter((h) => new RegExp(re).test(h)), "^" + pattern.replace(/\[[^/\]]+\]/g, "([^/?#]+)").replace(/\//g, "\\/") + "(?:[?#].*)?$").catch(() => []);
  page.off("response", onResp);
  const cand = [];
  for (const h of hrefIds) {
     const m = h.split("?")[0].split("/"); const pm = pattern.split("/"); const i = pm.findIndex((x) => x.startsWith("[")); if (m[i]) cand.push(m[i]); }
  cand.push(...found);
  const okId = (x) => UUID_RE.test(x) || /^\d{1,12}$/.test(x);
  for (const id of [...new Set(cand)].filter(okId).slice(0, 3)) {
    const url = pattern.replace(/\[[^/\]]+\]/, id);
    try { await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); } catch { continue; }
    const body = await page.evaluate(() => document.body.innerText || "").catch(() => "");
    if (!BOUNDARY_RE.test(body.slice(0, 3000)) && !(await page.getByTestId("access-denied").count())) { IDS[pattern] = id; return id; }
  }
  return null;
}

// ---------------------------------------------------------------- action rows -> the button sweep
async function actionRow(page, pid, r, url, locale, vpName) {
  const t0 = Date.now(); const hint = r.controls?.find((c) => c.hint)?.hint;
  const base = (st, why, extra = {}) => ({ status: st, why: why ? [why] : [], ms: Date.now() - t0, ...extra });
  if (!hint) return base("BLOCKED", "no label or data-testid next to the guard in source (listed in MATRIX.md: action guards without label)");
  if (r.expect === "CHECK") return base("BLOCKED", "permission is a runtime expression");
  const screenKey = `${r.screen}|${hint}`;   // a label seen on desktop counts for mobile too
  if (page.url().indexOf(url.split("?")[0]) < 0 || !(await page.getByTestId("sidebar").count().catch(() => 1)) ) { try { await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); } catch { /* checked below */ } }
  const isTid = hint.startsWith("testid:");
  const label = isTid ? hint.slice(7) : tr(locale, hint);
  const loc = isTid ? page.locator(`[data-testid="${label}"]`) : page.locator("button, [role=button], a, [role=tab], summary").filter({ hasText: label });
  const n = await loc.count();
  let visible = 0, enabled = 0, firstEnabled = null;
  for (let i = 0; i < Math.min(n, 8); i++) {
    const el = loc.nth(i);
    if (!(await el.isVisible().catch(() => false))) continue;
    visible++;
    const dis = await el.evaluate((e) => e.disabled || e.getAttribute("aria-disabled") === "true").catch(() => true);
    if (!dis) { enabled++; if (firstEnabled === null) firstEnabled = i; }
  }
  if (r.expect === "ALLOW") {
    if (!enabled) return base("BLOCKED", visible ? "label found but disabled (may need data or a selected row)" : `label "${label}" not found on the screen (hint may be a heading, or the control sits behind another click)`);
    SEEN[screenKey] = true;
    if (!isTid && SKIP_RE.test(label)) return base("ACTION_VISIBLE_ONLY", "visible and enabled; label is destructive/external so it was never clicked");
    const sw = await sweepOne(page, loc.nth(firstEnabled));
    return base(sw.opened ? "PASS" : "ACTION_VISIBLE_ONLY", sw.opened ? "" : "visible and enabled; click opened no dialog/form (direct action or navigation), nothing submitted", { opened: sw.opened, mutationsAborted: sw.blocked });
  }
  // DENY: the control must be absent or disabled; only meaningful when an ALLOW persona saw the same label
  if (!SEEN[screenKey]) return base("BLOCKED", "no ALLOW run has shown this label yet, so absence proves nothing (run an ALLOW persona of the same screen first)");
  if (enabled) {
    const same = isTid ? [] : sameWord(locale, label, hint);
    if (same.length) return base("BLOCKED", `"${label}" is also the ${locale} text of ${same.slice(0, 4).map((k) => `"${k}"`).join(", ")}: an enabled control with that word may be a different one; the en run decides this row`);
    return base("FAIL", `control "${label}" is visible and enabled without the right`);
  }
  return base("PASS", visible ? "present but disabled" : "hidden");
}

async function sweepOne(page, locator) {
  const blocked = [];
  const handler = (route) => { const m = route.request().method(); if (m === "GET" || m === "HEAD" || m === "OPTIONS") return route.continue(); blocked.push(`${m} ${route.request().url().replace(API, "")}`.slice(0, 100)); return route.abort(); };
  await page.route(`${API}/**`, handler);
  let opened = false;
  try {
    const start = page.url();
    const before = await page.evaluate(() => document.querySelectorAll("input,textarea,select,[role=dialog]").length).catch(() => 0);
    await locator.click({ timeout: 3000 }); await sleep(500);
    if (page.url() !== start) { await page.goBack({ waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page); }
    else {
      const after = await page.evaluate(() => ({ n: document.querySelectorAll("input,textarea,select,[role=dialog]").length, dlg: !!document.querySelector("[role=dialog],[aria-modal=true],.fixed.inset-0") })).catch(() => ({ n: 0, dlg: false }));
      opened = after.dlg || after.n > before;
      if (opened) {
        const cancel = page.locator("[role=dialog] button, [aria-modal=true] button, .fixed.inset-0 button, form button").filter({ hasText: CANCEL_RE }).first();
        if (await cancel.count()) await cancel.click({ timeout: 2000 }).catch(() => {}); else await page.keyboard.press("Escape").catch(() => {});
        await sleep(300);
      }
    }
  } catch { /* not clickable */ } finally { await page.unroute(`${API}/**`, handler).catch(() => {}); }
  return { opened, blocked };
}

// ---------------------------------------------------------------- locale switch, logout, offline
async function localeSwitch(page, locale, spec) {
  const t0 = Date.now();
  const home = spec.kind === "portal" ? "/portal" : spec.kind === "supplier" ? "/supplier" : "/dashboard";
  await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page);
  const sel = page.locator("select").filter({ has: page.locator("option[value=sw]") }).first();
  if (!(await sel.count())) return { status: "BLOCKED", why: ["no language switcher on this shell"], ms: 0 };
  const other = locale === "en" ? "sw" : "en";
  await sel.selectOption(other); await sleep(500);
  await page.reload({ waitUntil: "load" }); await settle(page);
  const kept = await page.evaluate(() => ({ ls: localStorage.getItem("povu.lang"), lang: document.documentElement.lang })).catch(() => ({}));
  const sel2 = page.locator("select").filter({ has: page.locator("option[value=sw]") }).first();
  const shown = await sel2.inputValue().catch(() => null);
  await sel2.selectOption(locale).catch(() => {}); await sleep(300);
  const ok = kept.ls === other && shown === other && (!kept.lang || kept.lang === other);
  return { status: ok ? "PASS" : "FAIL", why: ok ? [] : [`after reload: storage=${kept.ls} html=${kept.lang} selector=${shown}, wanted ${other}`], ms: Date.now() - t0 };
}

async function logoutCheck(page, vpName, spec, locale) {
  const t0 = Date.now();
  const home = spec.kind === "portal" ? "/portal" : spec.kind === "supplier" ? "/supplier" : "/dashboard";
  await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page);
  if (spec.kind === "staff") {
    if (vpName === "mobile") await page.locator("button[aria-label*=enu], header button").first().click({ timeout: 3000 }).catch(() => {});
    const btn = page.locator("[data-testid=sidebar] button[aria-label], [data-testid=sidebar] button[title]").filter({ has: page.locator("svg") }).last();
    const out = page.locator("button, a").filter({ hasText: /sign ?out|log ?out|toka|ondoka|çıkış/i });
    const target = (await out.count()) ? out.first() : btn;
    await target.click({ timeout: 5000 }).catch(() => {});
  } else {
    await page.locator("header button").last().click({ timeout: 5000 }).catch(() => {});
  }
  try { await page.waitForURL(/\/login/, { timeout: 15000 }); } catch { return { status: "FAIL", why: ["sign-out did not return to the login page"], ms: Date.now() - t0 }; }
  await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page);
  const back = /\/login/.test(page.url());
  await page.goBack({ waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page);
  const stillOut = /\/login/.test(page.url()) || !(await page.getByTestId("sidebar").count());
  const ok = back && stillOut;
  return { status: ok ? "PASS" : "FAIL", why: ok ? [] : [back ? "back button showed the signed-in page" : "protected route opened after sign-out"], ms: Date.now() - t0 };
}

async function offlineCheck(page, ctx, spec, hasVan) {
  const t0 = Date.now(); const obs = [];
  await page.goto(BASE + "/dashboard/field", { waitUntil: "domcontentloaded" }); await settle(page);
  await ctx.setOffline(true);
  const tabs = page.locator("main nav[aria-label] button");
  if (await tabs.count()) await tabs.first().click({ timeout: 3000 }).catch(() => {});
  await sleep(800);
  const off = await page.evaluate(() => ({ online: navigator.onLine, text: (document.body.innerText || "").slice(0, 3000) })).catch(() => ({}));
  obs.push(`offline: page still rendered=${(off.text || "").length > 50}`);
  const banner = /offline|no connection|çevrimdışı|bila mtandao|nje ya mtandao|queued|outbox|waiting to sync|foleni/i.test(off.text || "");
  obs.push(`offline notice shown=${banner}`);
  if (hasVan) {
    await page.goto(BASE + "/dashboard/van-sales", { waitUntil: "domcontentloaded", timeout: 15000 }).catch(() => obs.push("van-sales not loadable offline (full navigation needs the network)"));
  }
  await ctx.setOffline(false); await sleep(1500);
  await page.reload({ waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page);
  const body = await page.evaluate(() => document.body.innerText || "").catch(() => "");
  const recovered = body.length > 50 && !BOUNDARY_RE.test(body.slice(0, 3000));
  obs.push(`back online: page recovered=${recovered}`);
  return { status: recovered ? "PASS" : "FAIL", why: [obs.join("; ") + " (no action queued: the field app sends each action when online; queue behaviour recorded, not exercised)"], ms: Date.now() - t0 };
}

// ---------------------------------------------------------------- field / ess shell rows
async function fieldRow(page, spec, r, ctx) {
  const m = /\|ext:(field|ess):(.*)$/.exec(r.id); if (!m) return null;
  const [, realm, sid] = m; const caps = new Set(extDefs[ctx.pid]?.caps || []); const t0 = Date.now();
  if (r.expect === "DENY" && r.route && sid.startsWith("deny:")) return await checkDeny(page, ctx.pid, r, r.route, null);
  if (realm === "ess" && r.expect === "ALLOW" && r.type === "route") return await checkAllow(page, ctx.pid, r, r.route, ctx, { sweep: true });
  if (realm === "field") {
    if (sid === "home") return await checkAllow(page, ctx.pid, r, "/dashboard/field", ctx, { sweep: false });
    const order = [["rep", "tab:route"], ["collector", "tab:collect"], ["driver", "tab:trips"]].filter(([c]) => caps.has(c)).map(([, t]) => t);
    if (sid.startsWith("tab:")) {
      await page.goto(BASE + "/dashboard/field", { waitUntil: "domcontentloaded" }); await settle(page); await decided(page);
      const n = await page.locator("main nav[aria-label] button").count();
      if (r.expect === "DENY") return { status: n <= order.length ? "PASS" : "FAIL", why: n <= order.length ? [] : [`${n} tabs shown, expected ${order.length}`], ms: Date.now() - t0 };
      const idx = order.indexOf(sid); const tabs = page.locator("main nav[aria-label] button");
      if (order.length <= 1 && idx === 0) { const t1 = await mainText(page); return { status: t1.length > 15 && (await tabs.count()) === 0 ? "PASS" : "FAIL", why: ["only tab: the page shows it without a tab bar"], ms: Date.now() - t0 }; }
      if (idx < 0 || (await tabs.count()) <= idx) return { status: "FAIL", why: ["tab button missing"], ms: Date.now() - t0 };
      await tabs.nth(idx).click(); await settle(page);
      const txt = await mainText(page);
      return { status: txt.length > 15 ? "PASS" : "FAIL", why: txt.length > 15 ? [] : ["empty tab"], ms: Date.now() - t0 };
    }
    const modeIdx = { "act:check_in": 0, "act:shelf_check": 1, "act:take_order": 2, "act:collect_at_stop": 3 }[sid];
    if (modeIdx !== undefined) {
      await page.goto(BASE + "/dashboard/field", { waitUntil: "domcontentloaded" }); await settle(page);
      if (r.expect === "DENY") {   // no rep link: the "My route" tab (the only place with stops and their modes) must not exist. A driver's trip list has its own expandable rows, so a bare button[aria-expanded] says nothing.
        const d = await decided(page); const routeLabels = [tr(ctx.locale, "My route"), tr(ctx.locale, "My route (moto)")];
        const shown = routeLabels.some((l) => d.txt.includes(l)) || (await page.locator("[role=tab]").count()) > 0;
        return { status: shown ? "FAIL" : "PASS", why: shown ? ["the route tab / stop modes are shown without a sales-rep link"] : [], ms: Date.now() - t0 };
      }
      const stop = page.locator("main button[aria-expanded]").first();
      if (!(await stop.count())) return { status: "BLOCKED", why: ["no route stop to open (seed route empty)"], ms: Date.now() - t0 };
      await stop.click(); await sleep(500);
      const tab = page.locator("[role=tab]").nth(modeIdx);
      if (!(await tab.count())) return { status: "FAIL", why: ["stop mode button missing"], ms: Date.now() - t0 };
      await tab.click(); await sleep(400);
      const txt = await mainText(page);
      return { status: txt.length > 15 ? "PASS" : "FAIL", why: ["mode opened; nothing submitted"], ms: Date.now() - t0 };
    }
    if (sid === "act:offline_reconnect") return await offlineCheck(page, page.context(), null, caps.has("van"));
    if (r.expect === "DENY" && ["act:record_collection", "act:start_trip", "act:pod"].includes(sid)) {
      await page.goto(BASE + "/dashboard/field", { waitUntil: "domcontentloaded" }); await settle(page);
      const n = await page.locator("main nav[aria-label] button").count();
      return { status: n <= order.length ? "PASS" : "FAIL", why: [`the ${sid === "act:record_collection" ? "collect" : "trips"} tab is absent (${n} tabs, ${order.length} expected), so its actions are unreachable`], ms: Date.now() - t0 };
    }
    if (sid === "act:mpesa_stk" || sid === "act:van_stock" || sid === "act:start_trip" || sid === "act:pod" || sid === "act:record_collection")
      return { status: "BLOCKED", why: ["needs seeded stop/trip data and a submit; walk by hand (never auto-submitted)"], ms: 0 };
  }
  return null;
}

// ---------------------------------------------------------------- public personas
async function publicRow(browser, r, locale, vpName) {
  const m = /\|pub:(.*)$/.exec(r.id); if (!m) return null; const t0 = Date.now();
  let route = m[1].replace(/\s*\(.*\)\s*$/, "");
  if (r.expect === "ALLOW" && (route === "/portal" || route === "/kb/members")) return { status: "BLOCKED", why: [`${route} needs a signed-in portal session: covered by the portal personas`], ms: 0 };
  const c = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
  await c.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
  const page = await c.newPage(); let res;
  try {
    if (/\[[^\]]+\]/.test(route)) { const t = TOKENS[route.replace(/\/\[\[?\.\.\.[^\]]+\]\]?/, "")] || TOKENS[route]; if (!t) { await c.close(); return { status: "BLOCKED", why: [`no synthetic token/slug for ${route} (seeded: /kb, /nps, /survey, /forms, /book, /site; not seeded: document/quote links, deal plans, payment links, pack QR codes, business cards, landing pages)`], ms: 0 }; } route = t; }
    if (r.expect === "ALLOW") res = await checkAllow(page, "pub", r, route, { sweepEnabled: false }, { sweep: false });
    else {
      route = route.replace(/<[^>]+>/g, "m52-no-such-token");
      const col = await collect(page); let status = "PASS"; const why = [];
      await page.goto(BASE + route, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); col.stop();
      const body = await page.evaluate(() => document.body.innerText || "");
      const left = /\/login/.test(page.url()) || !page.url().includes(route.split("?")[0].replace(/\/+$/, ""));
      if (col.errs.length) { status = "FAIL"; why.push("uncaught: " + col.errs[0]); }
      if (col.net.some((n) => /^5\d\d/.test(n))) { status = "FAIL"; why.push("server error: " + col.net[0]); }
      if (BOUNDARY_RE.test(body.slice(0, 2000))) { status = "FAIL"; why.push("error boundary instead of a not-found/invalid state"); }
      if (!left && body.trim().length < 5) { status = "FAIL"; why.push("blank page"); }
      res = { status, why, ms: Date.now() - t0 };
    }
  } catch (e) { res = { status: "FAIL", why: ["exception: " + String(e.message).slice(0, 150)], ms: Date.now() - t0 }; }
  await c.close(); return res;
}

// ---------------------------------------------------------------- API-token personas (PAT, MCP, add-in)
async function tokenRow(page, spec, r, ctx) {
  const m = /\|special:(.*)$/.exec(r.id); if (!m) return null; const sid = m[1]; const t0 = Date.now(); const key = extDefs[ctx.pid]?.key;
  const call = async (method, url, headers, data) => (await page.request.fetch(API + url, { method, headers: { "Content-Type": "application/json", ...(headers || {}) }, data: data ? JSON.stringify(data) : undefined }));
  const out = (ok, why) => ({ status: ok ? "PASS" : "FAIL", why: ok ? [] : [why], ms: Date.now() - t0 });
  if (key === "api_client_pat" || key === "mcp_client" || key === "addin_user") {
    if (key === "mcp_client" && sid === "deny:mcp_without_token") { const x = await page.request.post(API + "/api/v1/public/mcp", { data: { jsonrpc: "2.0", id: 1, method: "tools/list" }, headers: { "Content-Type": "application/json" } }); const y = await (await page.context().browser().newContext()).request.post(API + "/api/v1/public/mcp", { data: { jsonrpc: "2.0", id: 1, method: "tools/list" }, headers: { "Content-Type": "application/json" } }); return out([401, 403].includes(y.status()), `no token answered ${y.status()}`); }
    const scope = key === "addin_user" ? "crm.addin" : "mcp.read";
    const mk = await call("POST", "/api/v1/access-tokens", { Origin: BASE }, { name: "m52 walk " + Date.now(), scopes: [scope], days: 1 });
    if (mk.status() !== 201) return out(false, `token create answered ${mk.status()}`);
    const tok = (await mk.json()).token; const id = (await mk.json()).id;
    let res;
    if (sid === "act:create_pat") res = out(!!tok && tok.length > 20, "no token returned");
    else if ((sid === "act:api_call_with_pat" && key === "api_client_pat") || (sid === "act:mcp_session" && key === "mcp_client")) { const x = await call("POST", "/api/v1/public/mcp", { Authorization: "Bearer " + tok }, { jsonrpc: "2.0", id: 1, method: "tools/list" }); res = out(x.status() === 200, `mcp with token answered ${x.status()}`); }
    else if (sid === "deny:pat_outside_scope") { const x = await page.context().request.fetch(API + "/api/v1/products", { headers: { Authorization: "Bearer " + tok, Cookie: "" } }); const y = await (await page.context().browser().newContext()).request.get(API + "/api/v1/products", { headers: { Authorization: "Bearer " + tok } }); res = out([401, 403].includes(y.status()), `general API with a PAT answered ${y.status()}`); }
    else if (sid === "act:log_email_to_crm" || sid === "route:authorize") res = key === "addin_user" && sid === "act:log_email_to_crm" ? await (async () => { const x = await call("GET", "/api/v1/public/crm-addin/whoami", { Authorization: "Bearer " + tok, "X-Addin-Host": "gmail" }); return out(x.status() === 200, `add-in whoami answered ${x.status()}`); })() : null;
    else if (sid === "deny:no_crm_right") { const x = await call("GET", "/api/v1/public/crm-addin/whoami", { Authorization: "Bearer bad-token", "X-Addin-Host": "gmail" }); res = out([401, 403].includes(x.status()), `invalid token answered ${x.status()}`); }
    await call("DELETE", `/api/v1/access-tokens/${id}`, { Origin: BASE });
    return res;
  }
  if (key === "impersonating_admin") {
    const list = await (await call("GET", "/api/v1/users?limit=50&search=m52_field_rep_foot", {})).json().catch(() => []);
    const arr = Array.isArray(list) ? list : (list.items || list.users || []);
    const target = arr.find((u) => u.username === "m52_field_rep_foot");
    if (!target) return { status: "BLOCKED", why: ["target user not found through /users"], ms: 0 };
    if (sid === "act:start_impersonation") {
      const st = await call("POST", "/api/v1/impersonation/start", { Origin: BASE }, { user_id: target.id, reason: "M52 support walkthrough: check the picker's menu", minutes: 5 });
      if (st.status() !== 200) return out(false, `start answered ${st.status()} ${(await st.text()).slice(0, 100)}`);
      await page.goto(BASE + "/dashboard", { waitUntil: "domcontentloaded" }); await settle(page);
      const bar = await page.evaluate(() => /impersonat|support session|oturum|msaada/i.test(document.body.innerText)).catch(() => false);
      await call("POST", "/api/v1/impersonation/end", { Origin: BASE });   // back to the admin: only the admin may read the audit list
      const sess = await (await call("GET", "/api/v1/impersonation/sessions", {})).json().catch(() => []);
      const rows = Array.isArray(sess) ? sess : (sess.items || sess.sessions || []);
      const audited = rows.some((x) => x.target === "m52_field_rep_foot" && x.actor === "m52_impersonating_admin" && x.reason);
      return out(bar && audited, `banner visible=${bar}; session listed (audited)=${audited}`);
    }
    if (sid === "act:end_impersonation") {
      const e = await call("POST", "/api/v1/impersonation/end", { Origin: BASE }); const s2 = await (await call("GET", "/api/v1/impersonation/status", {})).json().catch(() => ({}));
      return out(e.status() === 200 && !s2.active, `end answered ${e.status()}, active=${s2.active}`);
    }
    if (sid === "deny:impersonate_superuser") { const me = await (await call("GET", "/api/v1/auth/me", {})).json(); const x = await call("POST", "/api/v1/impersonation/start", { Origin: BASE }, { user_id: me.id, reason: "M52 self-impersonation must be refused", minutes: 5 }); return out([400, 403, 409, 422].includes(x.status()), `impersonating yourself answered ${x.status()} (no superuser exists in the seed to test that exact case)`); }
  }
  if (key === "sso_user") {
    const br = page.context().browser();
    if (sid === "act:sso_login") { const r = await samlSignIn(br, ctx.vp, ctx.locale, "sso-user@povu-demo.example.com", ["erp-crm"]); if (r.blocked) return { status: "BLOCKED", why: [r.blocked], ms: 0 }; return out(!!r.signedIn && r.username === "m52_sso_user", r.error || `signed in=${r.signedIn} as ${r.username}`); }
    if (sid === "deny:privileged_via_sso") { const r = await samlSignIn(br, ctx.vp, ctx.locale, "finance_manager@povu-demo.example.com", []); if (r.blocked) return { status: "BLOCKED", why: [r.blocked], ms: 0 }; return out(!r.signedIn && !r.session && /password|authenticator|break-glass|privileged/i.test(r.err || ""), r.error || `err="${(r.err || "").slice(0, 100)}" session=${r.session}`); }
    if (sid === "deny:password_when_enforced") return { status: "BLOCKED", why: ["needs the enforced-SSO switch (OIDC SsoConfig.enforced) and a break-glass list; the seed does not turn enforcement on because it would lock every password persona out"], ms: 0 };
    if (sid === "act:privileged_password_2fa") { const c2 = await br.newContext(); const p2 = await c2.newPage(); const lg2 = await login(p2, { kind: "staff", username: "m52_finance_manager" }); await c2.close(); return out(lg2.ok && lg2.twofa === true, `password sign-in ok=${lg2.ok}, TOTP challenge=${lg2.twofa}`); }
  }
  if (key.startsWith("company_member")) {
    const A = TOKENS["company:a"], B = TOKENS["company:b"];
    if (!A || !B) return { status: "BLOCKED", why: ["no company fixture ids (re-run seed_personas.py)"], ms: 0 };
    const hdr = { Origin: BASE };
    if (sid === "act:view_in_company") { const x = await call("GET", `/api/v1/companies/${A}`, {}); return out(x.status() === 200, `read own company answered ${x.status()}`); }
    if (sid === "act:write_in_company" || sid === "deny:write_in_company") { const x = await call("PATCH", `/api/v1/companies/${A}`, hdr, { website: "https://povu-demo.example.com" }); return out(sid.startsWith("act") ? x.status() === 200 : x.status() === 403, `write answered ${x.status()} for role ${extDefs[ctx.pid].login.role}`); }
    if (sid === "act:manage_company_access" || sid === "deny:manage_company_access") { const x = await call("GET", `/api/v1/companies/${A}/users`, {}); return out(sid.startsWith("act") ? x.status() === 200 : x.status() === 403, `access list answered ${x.status()} for role ${extDefs[ctx.pid].login.role}`); }
    if (sid === "deny:other_company") { const x = await call("GET", `/api/v1/companies/${B}`, {}); const y = await call("PATCH", `/api/v1/companies/${B}`, hdr, { website: "https://povu-demo.example.com" }); return out(x.status() === 403 && y.status() === 403, `other company: read ${x.status()}, write ${y.status()}`); }
  }

  if (key === "pos_cashier") {
    if (sid === "route:pos") return await checkAllow(page, ctx.pid, r, "/dashboard/pos", ctx, { sweep: true });
    if (sid === "deny:finance") return await checkDeny(page, ctx.pid, r, "/dashboard/finance", null);
  }
  return null;
}

// ---------------------------------------------------------------- one job = persona x locale x viewport
async function runJob(browser, pid, locale, vpName, results) {
  const spec = loginSpec(pid);
  const persona = matrix.personas[pid];
  const cellKey = `${vpName}.${locale}`;
  const store = results;
  const GLOBAL_OK = ["global:login", "global:home", "global:menu", "global:two_factor", "global:locale_switch", "global:logout_session", "global:offline"];
  let wantRows = persona.rows.filter((r) => r.expect !== "NOT_APPLICABLE").filter((r) => !SCREEN || r.id.includes(SCREEN))
    .filter((r) => !r.id.includes("|global:") || GLOBAL_OK.some((g) => r.id.endsWith(g)));
  if (["mcp_client", "sso_user"].includes(extDefs[pid]?.key)) wantRows = wantRows.filter((r) => /\|special:/.test(r.id));   // it signs in as api_client_pat only to mint a token: the staff shell rows are not its own
  const order = (r) => (r.id.endsWith("global:logout_session") ? 3 : r.id.endsWith("global:locale_switch") ? 2 : r.id.endsWith("global:offline") ? 1 : 0);
  wantRows = wantRows.map((r, i) => [r, i]).sort((a, b) => order(a[0]) - order(b[0]) || a[1] - b[1]).map((x) => x[0]);
  const todo = wantRows.filter((r) => { const prev = store.cells[`${r.id}|${cellKey}`]; if (flag("force") || !prev) return true; if (flag("retry") && prev.status !== "PASS" && prev.status !== "ACTION_VISIBLE_ONLY") return true; return false; });
  const rows = LIMIT ? todo.slice(0, LIMIT) : todo;
  if (!rows.length) return { pid, locale, vpName, ran: 0 };
  const stats = {};
  const bump = (s) => { stats[s] = (stats[s] || 0) + 1; };
  const save = (r, res, extra = {}) => { store.cells[`${r.id}|${cellKey}`] = { status: res.status, reason: res.why?.join(" | ") || "", ms: res.ms, ...extra }; bump(res.status); };
  let ctx = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile", deviceScaleFactor: 1 });
  await ctx.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); } catch (e) {} try { localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
  let page = await ctx.newPage(); page.setDefaultTimeout(20000);
  let lg = await login(page, spec);
  if (!lg.ok) { await sleep(3000); lg = await login(page, spec); }
  if (!lg.ok) {
    for (const r of rows) { if (/\|pub:/.test(r.id)) continue; save(r, { status: "BLOCKED", why: ["login failed: " + lg.note] }); }
    saveResults(pid, store); await ctx.close(); return { pid, locale, vpName, ran: rows.length, ...stats, loginFailed: lg.note };
  }
  let n = 0;
  for (const r of rows) {
    let cx = null, res = null, shot = null; const rid = r.id.split("|").slice(1).join("|");
    if (spec.kind === "none" && !/\|pub:/.test(r.id)) { save(r, { status: "BLOCKED", why: ["no login: this persona has none (its link or session is created by the flow it describes)"], ms: 0 }); continue; }
    for (let attempt = 0; attempt < 2; attempt++) {
    cx = { pid, locale, vp: vpName, sweepEnabled: !flag("no-sweep") && r.expect === "ALLOW", sweepInfo: null };
    res = null; shot = null;
    try {
      if (rid === "global:login") res = { status: "PASS", why: [], ms: 0 };
      else if (rid === "global:two_factor") res = lg.twofa ? { status: "PASS", why: ["TOTP challenge was required and accepted at sign-in"], ms: 0 } : { status: "FAIL", why: ["no 2FA challenge occurred for a role that requires it"], ms: 0 };
      else if (rid === "global:home") res = await checkAllow(page, pid, r, spec.kind === "staff" ? "/dashboard" : spec.kind === "portal" ? "/portal" : spec.kind === "supplier" ? "/supplier" : "/", cx, { sweep: false });
      else if (rid === "global:menu" && spec.kind === "staff") {
        await page.goto(BASE + "/dashboard", { waitUntil: "domcontentloaded" }); await settle(page);
        await page.locator("[data-testid=sidebar] a[href]").first().waitFor({ state: "attached", timeout: 20000 }).catch(() => {});   // the menu is built after /auth/me answers
        if (vpName === "mobile") await page.locator("button[aria-label*=enu], header button").first().click({ timeout: 3000 }).catch(() => {});
        const hrefs = await page.evaluate(() => [...document.querySelectorAll("[data-testid=sidebar] a[href]")].map((a) => new URL(a.href).pathname));
        const expectHrefs = persona.rows.filter((x) => /nav:[^#:|]+$/.test(x.id.split("|")[1]) && x.expect === "ALLOW").map((x) => matrix.screens[x.screen]?.route).filter(Boolean);
        const missing = expectHrefs.filter((h) => !hrefs.includes(h)); const extra = hrefs.filter((h) => !expectHrefs.includes(h) && !["/dashboard/help"].includes(h));
        res = { status: missing.length || extra.length ? "FAIL" : "PASS", why: missing.length || extra.length ? [`missing ${missing.join(",")} extra ${extra.join(",")}`] : [], ms: 0 };
      }
      else if (rid === "global:locale_switch") res = await localeSwitch(page, locale, spec);
      else if (rid === "global:logout_session") res = await logoutCheck(page, vpName, spec, locale);
      else if (rid === "global:offline") res = await offlineCheck(page, ctx, spec, extDefs[pid]?.caps?.includes("van"));
      else if (/\|pub:/.test(r.id)) res = await publicRow(browser, r, locale, vpName);
      else if (/\|special:/.test(r.id)) res = await tokenRow(page, spec, r, cx);
      else if (/\|ext:(field|ess):/.test(r.id)) res = await fieldRow(page, spec, r, cx);
      else if (spec.kind === "portal" || spec.kind === "supplier") res = await partnerRow(page, spec, r, cx);
      else if (r.id.includes("::") && (r.type === "action" || r.type === "action_denied")) {
        const { url } = rowUrl(pid, r); res = url ? await actionRow(page, pid, r, url, locale, vpName) : { status: "BLOCKED", why: ["no url"], ms: 0 };
      }
      else if (r.id.includes("|nav:") || r.id.includes("|page:")) {
        let { url, screen } = rowUrl(pid, r);
        if (!url) res = { status: "BLOCKED", why: ["no url"], ms: 0 };
        else if (url.includes("[")) {
          if (r.expect === "ALLOW") {
            const id = await resolveId(page, url.split("?")[0]);
            if (!id) res = { status: "BLOCKED", why: ["no row in the parent list to open (the disposable DB has no such record; seed one)"], ms: 0 };
            else res = await checkAllow(page, pid, r, url.replace(/\[[^/\]]+\]/, id), cx, { sweep: true, mobile: vpName === "mobile" });
          } else res = await checkDeny(page, pid, r, url.replace(/\[[^/\]]+\]/, IDS[url.split("?")[0]] || FAKE_ID), screen);
        }
        else if (r.expect === "ALLOW") res = await checkAllow(page, pid, r, url, cx, { sweep: true, mobile: vpName === "mobile" });
        else res = await checkDeny(page, pid, r, url, screen);
        if (res && !flag("no-shots") && r.expect === "ALLOW" && res.status !== "BLOCKED") {
          const dir = path.join(RESULTS, "shots", safe(pid), `${locale}-${vpName}`); fs.mkdirSync(dir, { recursive: true });
          shot = path.join(dir, safe(r.screen) + ".jpg");
          await page.screenshot({ path: shot, type: "jpeg", quality: 50, fullPage: false }).catch(() => { shot = null; });
          if (shot) shot = path.relative(RESULTS, shot).replace(/\\/g, "/");
        }
      }
    } catch (e) { res = { status: "FAIL", why: ["driver exception: " + String(e.message).slice(0, 150)], ms: 0 }; }
    // a crashed or closed tab (renderer out of memory) takes every later row down with it: open a fresh tab in the same session and retry the row once
    const crashed = res && res.status === "FAIL" && /crashed|has been closed|Target closed/i.test((res.why || []).join(" "));
    if (crashed && attempt === 0) { try { await page.close(); } catch { /* gone */ } page = await ctx.newPage(); page.setDefaultTimeout(20000); continue; }
    if (crashed) { res.why.push("(tab crashed twice on this page: renderer crash, investigate the page)"); try { await page.close(); } catch { /* gone */ } page = await ctx.newPage(); page.setDefaultTimeout(20000); }
    break;
    }
    if (!res) continue;
    save(r, res, { shot, sweep: cx.sweepInfo ? { clicked: cx.sweepInfo.done, mutationsAborted: cx.sweepInfo.blockedMutations, pageErrorsAfterAbort: cx.sweepInfo.pageErrorsAfterAbort } : undefined, ...(res.opened !== undefined ? { opened: res.opened } : {}) });
    if (++n % 10 === 0) { saveResults(pid, store); flushShared(); }
  }
  saveResults(pid, store); flushShared();
  await ctx.close().catch(() => {});
  return { pid, locale, vpName, ran: n, ...stats };
}

// ---------------------------------------------------------------- public flows (run with --flows): real pages and endpoints, synthetic data, local mode

const IDP = (process.env.M52_SAML_IDP_URL || "http://localhost:9440").replace(/\/$/, "");

/** SP-initiated SAML sign-in in a fresh browser context: set who the simulator IdP asserts, click the SAML button, let the IdP post the signed assertion. */
async function samlSignIn(browser, vpName, locale, email, groups) {
  const ctl = await fetch(IDP + "/_control", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, groups, tamper: "none" }) }).catch(() => null);
  if (!ctl || !ctl.ok) return { blocked: `simulator IdP not reachable at ${IDP} (start: python -m uvicorn tests.provider_sim.saml_idp_m50_app:app --port 9440, then re-seed)` };
  const c = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile" });
  await c.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); } catch (e) {} }, locale);
  const page = await c.newPage(); page.setDefaultTimeout(30000);
  try {
    await page.goto(`${BASE}/login`, { waitUntil: "load", timeout: 120000 }); await settle(page);
    const btn = page.getByTestId("login-saml");
    await btn.waitFor({ state: "visible", timeout: 20000 });
    await btn.click();
    await page.waitForURL((u) => /\/dashboard|\/login\?/.test(u.toString()) && u.toString().startsWith(BASE), { timeout: 90000 });
    const url = page.url();   // read at once: the login page removes ?sso_error from the address after showing it
    if (/\/dashboard/.test(url)) await page.getByTestId("sidebar").waitFor({ timeout: 25000 }).catch(() => {});
    const signedIn = /\/dashboard/.test(url) && (await page.getByTestId("sidebar").count()) > 0;
    const me = signedIn ? await (await page.request.get(API + "/api/v1/auth/me")).json().catch(() => ({})) : {};
    const err = /sso_error=/.test(url) ? decodeURIComponent(url.split("sso_error=")[1] || "") : "";
    // a refused sign-in must leave no session behind
    let session = signedIn;
    if (!signedIn) { await page.goto(`${BASE}/dashboard`, { waitUntil: "domcontentloaded" }); await settle(page); session = !/\/login/.test(page.url()); }
    await c.close();
    return { signedIn, username: me.username, err, session, url };
  } catch (e) { await c.close(); return { error: String(e.message).slice(0, 200) }; }
}

async function runFlows(browser, locale, vpName) {
  const out = shared.read("_flows.json", {});
  const mkCtx = async () => {
    // each flow gets its own client address (needs the backend started with TRUSTED_PROXIES=127.0.0.1/32): the per-IP public limits then never mix runs
    globalThis.__ipn = (globalThis.__ipn || 0) + 1;
    const c = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile", extraHTTPHeaders: { "X-Forwarded-For": `10.52.${Math.floor(Math.random() * 200) + 1}.${globalThis.__ipn % 250 + 1}` } });
    await c.addInitScript((l) => { try { localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
    return c;
  };
  const rand = (n) => Array.from({ length: n }, () => "abcdefghijklmnopqrstuvwxyz0123456789"[Math.floor(Math.random() * 36)]).join("");
  async function flow(name, fn) {
    const key = `${locale}.${vpName}.${name}`;
    if (!flag("force") && out[key] && ["PASS"].includes(out[key].status)) return;
    const t0 = Date.now(); const c = await mkCtx(); const page = await c.newPage(); page.setDefaultTimeout(20000);
    const col = await collect(page); let res;
    const attempt = async () => { try { return await fn(page, c); } catch (e) { return { ok: false, note: "exception: " + String(e.message).slice(0, 200) }; } };
    res = await attempt();
    if (/429/.test(res.note || "")) { await sleep(65000); res = await attempt(); }   // the public endpoints rate-limit per IP (working as designed): wait out the window once
    col.stop();
    const net = col.net.filter((n) => !/^40[134]\b/.test(n) || res.expect4xx === false);
    let status = res.status || (res.ok ? "PASS" : "FAIL");
    if (status === "PASS" && col.errs.length) { status = "FAIL"; res.note = (res.note || "") + " uncaught: " + col.errs[0]; }
    if (status === "PASS" && net.some((n) => /^5\d\d/.test(n))) { status = "FAIL"; res.note = (res.note || "") + " server error: " + net[0]; }
    out[key] = { status, note: res.note || "", ms: Date.now() - t0 };
    await c.close();
    shared.write("_flows.json", out); console.log(JSON.stringify({ flow: key, ...out[key] }));
  }
  const T = (p) => TOKENS[p];

  await flow("cms_public_page", async (page) => {
    const u = T("/site/[key]/[locale]"); if (!u) return { status: "BLOCKED", note: "no CMS site fixture (re-run seed_personas.py)" };
    const r = await page.goto(BASE + u.replace(/\/en$/, "/" + locale), { waitUntil: "domcontentloaded" }); await settle(page);
    const body = await page.evaluate(() => document.body.innerText);
    return { ok: /POVU makes dish soap/i.test(body), note: `status ${r?.status()} text ${body.slice(0, 80).replace(/\s+/g, " ")}` };
  });
  await flow("lead_form_submit", async (page) => {
    const u = T("/forms/[slug]"); if (!u) return { status: "BLOCKED", note: "no lead form fixture" };
    await page.goto(BASE + u, { waitUntil: "load" }); await settle(page);
    await page.locator('input[name=company_name]').fill("POVU Demo Duka " + rand(4));
    await page.locator('input[name=contact_person_name]').fill("Amina Test");
    await page.locator('input[name=contact_email]').fill(`lead-${rand(6)}@example.com`);
    await page.locator('textarea[name=message]').fill("Interested in POVU dish soap for my shop.");
    const cb = page.locator('input[name=consent]'); if (await cb.count()) await cb.check();
    const [resp] = await Promise.all([page.waitForResponse((r) => /\/submit$/.test(r.url()), { timeout: 20000 }), page.locator('button[type=submit]').click()]);
    return { ok: resp.status() === 202, note: `submit answered ${resp.status()} ${resp.status() === 202 ? "" : (await resp.text()).slice(0, 220)}` };
  });
  await flow("booking_page", async (page) => {
    const u = T("/book/[slug]"); if (!u) return { status: "BLOCKED", note: "no booking page fixture" };
    await page.goto(BASE + u, { waitUntil: "load" }); await settle(page);
    const tabs = page.locator('[role=tab]'); const nTabs = await tabs.count();
    if (!nTabs) return { ok: false, note: "no available day shown" };
    let picked = false;
    for (let i = 0; i < Math.min(nTabs, 5) && !picked; i++) {
      await tabs.nth(i).click(); await sleep(800);
      const slot = page.locator("main button, button").filter({ hasText: /\d{1,2}:\d{2}/ }).first();
      if (await slot.count()) { await slot.click(); picked = true; }
    }
    if (!picked) return { ok: false, note: "no slot offered in the first days (weekday/hours)" };
    await page.locator('input[name=name]').fill("Test Distributor");
    await page.locator('input[name=email]').fill(`book-${rand(6)}@example.com`);
    const cb = page.locator('input[name=consent]'); if (await cb.count()) await cb.check();
    const [resp] = await Promise.all([page.waitForResponse((r) => /\/public\/book\//.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), page.locator("form button").last().click()]);
    const jb = await resp.json().catch(() => ({}));
    const mt = jb.manage_token || jb.token || String(jb.manage_url || jb.manage_link || "").split("/").pop();
    if (mt) { TOKENS["/book/manage/[token]"] = `/book/manage/${mt}`; shared.write("_tokens.json", TOKENS); }
    return { ok: [200, 201, 202].includes(resp.status()), note: `booking answered ${resp.status()}; manage link ${mt ? "returned" : "NOT returned (keys: " + Object.keys(jb).join(",") + ")"}` };
  });
  await flow("booking_manage_link", async (page) => {
    const u = TOKENS["/book/manage/[token]"]; if (!u) return { status: "BLOCKED", note: "the booking flow returned no manage token" };
    await page.goto(BASE + u, { waitUntil: "load" }); await settle(page);
    const body = await page.evaluate(() => document.body.innerText);
    const api = await page.request.get(API + "/api/v1/public/book/manage/" + u.split("/").pop());
    const bad = await page.request.get(API + "/api/v1/public/book/manage/m52-no-such-token");
    return { ok: body.length > 40 && api.status() === 200 && [404, 410].includes(bad.status()), note: `page text ${body.length} chars; manage API ${api.status()}; unknown token ${bad.status()}` };
  });
  await flow("survey_answer", async (page) => {
    const list = T("survey:list") || []; const u = list[(globalThis.__sv = (globalThis.__sv ?? -1) + 1)] || null; if (!u) return { status: "BLOCKED", note: "no unused survey token left (re-run seed_personas.py)" };
    await page.goto(BASE + u, { waitUntil: "load" }); await settle(page);
    const scores = page.locator("button[aria-label]").filter({ hasNotText: /^$/ });
    const n = await scores.count(); if (n < 3) return { ok: false, note: `only ${n} score buttons` };
    await scores.nth(Math.min(4, n - 3)).click();
    const [resp] = await Promise.all([page.waitForResponse((r) => /\/public\/survey/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), page.locator("button.bg-indigo-600").last().click()]);
    // single use: the same link must now be refused
    const again = await page.request.post(resp.url(), { data: { score: 3 }, headers: { "Content-Type": "application/json", Origin: BASE } });
    return { ok: resp.status() === 200 && [400, 404, 409, 410].includes(again.status()), note: `answer ${resp.status()}; a second answer on the used link got ${again.status()}` };
  });
  await flow("public_chat", async (page) => {
    await page.goto(BASE + "/chat", { waitUntil: "load" }); await settle(page);
    const inputs = page.locator("input:not([type=checkbox]):not([aria-hidden])");
    if (!(await inputs.count())) return { ok: false, note: "no start form (public chat disabled?)" };
    await inputs.nth(0).fill("Amina Test"); if ((await inputs.count()) > 1) await inputs.nth(1).fill(`chat-${rand(6)}@example.com`);
    const cb = page.locator("input[type=checkbox]"); if (await cb.count()) await cb.first().check();
    const [resp] = await Promise.all([page.waitForResponse((r) => /\/sessions$/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), page.locator("button.bg-indigo-600, button[type=submit]").first().click()]);
    if (resp.status() !== 201 && resp.status() !== 200) return { ok: false, note: `session start answered ${resp.status()}` };
    const box = page.locator("input:not([type=checkbox]):not([aria-hidden]), textarea").last();
    await box.fill("Do you sell dish soap refills?");
    const [msg] = await Promise.all([page.waitForResponse((r) => /\/messages/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), box.press("Enter")]);
    return { ok: [200, 201].includes(msg.status()), note: `session ${resp.status()}, message ${msg.status()}` };
  });
  await flow("signed_media_url", async (page) => {
    const tok = T("media:signed"); if (!tok) return { status: "BLOCKED", note: "no media fixture" };
    const ok = await page.request.get(`${API}/api/v1/public/media-files/${tok}`);
    const bad = await page.request.get(`${API}/api/v1/public/media-files/${tok.slice(0, -3)}xyz`);
    const ct = ok.headers()["content-type"] || "";
    return { ok: ok.status() === 200 && /image\/png/.test(ct) && bad.status() === 404, note: `signed ${ok.status()} ${ct}; tampered ${bad.status()}` };
  });
  await flow("visitor_email_verification", async (page) => {
    const visitor = "m52v" + rand(20), session = "m52s" + rand(20), email = `visitor-${rand(6)}@example.com`;
    const post = (p, d) => page.request.post(API + "/api/v1/public/visitor-verify" + p, { data: d, headers: { "Content-Type": "application/json", Origin: BASE } });
    const r1 = await post("/request", { visitor, session, email, consent: true, locale });
    if (r1.status() !== 200) return { ok: false, note: `request answered ${r1.status()}` };
    let code = "";
    try { code = execFileSync("python", [path.join(ROOT, "backend", "scripts", "m52_outbox_code.py"), email], { env: process.env, encoding: "utf8", timeout: 30000 }).trim(); } catch (e) { return { ok: false, note: "outbox helper failed: " + String(e.message).slice(0, 120) }; }
    if (!/^\d{6}$/.test(code)) return { ok: false, note: "no 6-digit code in the local outbox" };
    const wrong = await post("/confirm", { visitor, session, code: code === "000000" ? "111111" : "000000", email });
    const r2 = await post("/confirm", { visitor, session, code, email });
    const j2 = await r2.json().catch(() => ({}));
    const replay = await post("/confirm", { visitor, session, code, email });
    const j3 = await replay.json().catch(() => ({}));
    const verified = (j2.status || j2.verified) && !/ERROR|INVALID|REFUSED/i.test(JSON.stringify(j2));
    return { ok: r2.status() === 200 && !!verified, note: `request 200; wrong code ${wrong.status()}; right code ${r2.status()} ${JSON.stringify(j2).slice(0, 80)}; replay ${replay.status()} ${JSON.stringify(j3).slice(0, 60)}` };
  });
  await flow("saml_sso_login", async () => {
    const r = await samlSignIn(browser, vpName, locale, "sso-user@povu-demo.example.com", ["erp-crm"]);
    if (r.blocked) return { status: "BLOCKED", note: r.blocked };
    return { ok: !!r.signedIn && r.username === "m52_sso_user", note: r.error || `signed in=${r.signedIn} as ${r.username}; ${r.url}` };
  });
  await flow("saml_sso_privileged_refused", async () => {
    const r = await samlSignIn(browser, vpName, locale, "finance_manager@povu-demo.example.com", []);
    if (r.blocked) return { status: "BLOCKED", note: r.blocked };
    return { ok: !r.signedIn && !r.session && /password|authenticator|break-glass|privileged/i.test(r.err || ""), note: r.error || `refused with "${(r.err || "").slice(0, 110)}"; session left=${r.session}` };
  });
}

async function main() {
  if (flag("flows")) {
    const b = await chromium.launch();
    for (const l of LOCALES) for (const v of VIEWPORTS) {
      // the public endpoints allow only a few submissions per IP and hour (working as designed): clear the throwaway Redis between runs
      if (process.env.M52_REDIS_CONTAINER) { try { execFileSync("docker", ["exec", process.env.M52_REDIS_CONTAINER, "redis-cli", "flushall"]); } catch { /* not available */ } }
      await runFlows(b, l, v);
    }
    await b.close(); return;
  }
  const ids = personaIds();
  if (!ids.length) { console.error("no persona matches", FILTER); process.exit(2); }
  const browser = await chromium.launch();
  const jobs = [];
  const results = {};
  for (const pid of ids) results[pid] = loadResults(pid);
  for (const pid of ids) for (const l of LOCALES) for (const v of VIEWPORTS) jobs.push([pid, l, v]);
  const summary = [];
  let next = 0;
  const lock = {}; // one results object per persona, jobs of the same persona share it (single JS thread, so no races)
  async function worker() {
    while (next < jobs.length) {
      const [pid, l, v] = jobs[next++];
      const r = await runJob(browser, pid, l, v, results[pid], lock);
      summary.push(r); console.log(JSON.stringify(r));
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, WORKERS) }, worker));
  await browser.close();
  const tot = {};
  for (const s of summary) for (const [k, v] of Object.entries(s)) if (["PASS", "FAIL", "BLOCKED", "ACTION_VISIBLE_ONLY"].includes(k)) tot[k] = (tot[k] || 0) + v;
  console.log(`TOTAL ${JSON.stringify(tot)}`);
  if (flag("merge-matrix")) {
    const mp = path.join(PERS, "matrix.json"); const m = JSON.parse(fs.readFileSync(mp, "utf8"));
    for (const pid of ids) for (const row of m.personas[pid].rows) for (const k of Object.keys(row.cells)) { const c = results[pid].cells[`${row.id}|${k}`]; if (c && row.cells[k] !== "NOT_APPLICABLE") row.cells[k] = c.status; }
    fs.writeFileSync(mp, JSON.stringify(m)); console.log("matrix.json updated");
  }
  fs.mkdirSync(RESULTS, { recursive: true });
  fs.writeFileSync(path.join(RESULTS, "_last_run.json"), JSON.stringify({ at: new Date().toISOString(), args: argv, summary }, null, 1));
}
main().catch((e) => { console.error(e); process.exit(1); });
