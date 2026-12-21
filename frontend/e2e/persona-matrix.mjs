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
 * Output: results/<persona>.json (per cell), results/shots/<persona>/<locale>-<viewport>/<screen>.jpg (JPEG q50, <=1280 wide;
 *         --shot-cells en-desktop limits them to the listed locale-viewport cells).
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
import { strictCollect, makeVariants, runMode, notificationsRow, globalSearchRow, changePasswordRow, codeState } from "./m52-actions.mjs";

// M52 gate modes (see m52-actions.mjs and coordination/milestones/M52/personas/run_stack.md):
//   --actions  every W action of every rubric category as a scripted UI flow that submits and reads the backend state back -> gate/actions/
//   --a11y     axe (WCAG 2 A/AA, serious+critical) and a contrast check on the primary screen of each action          -> gate/a11y/
//   --layout   390 px sweep over every dashboard page: no sideways scroll, no off-screen button, inputs >= 16 px         -> gate/layout/
//   --audit    join matrix cells with results: unaccounted applicable cells, orphaned result keys (--prune drops them)
// Every mode and the matrix itself fail on ANY non-2xx response (404 and non-/api/v1 paths included) and any console error unless the
// row whitelists an intended 4xx (personas/allow4xx.json: { "<row id regex>": ["^404 GET /path"] }).

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const PERS = path.join(ROOT, "coordination", "milestones", "M52", "personas");
const RESULTS = process.env.M52_RESULTS_DIR ? path.resolve(process.env.M52_RESULTS_DIR) : path.join(PERS, "results");   // M52_RESULTS_DIR: a scratch copy for development runs
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(`--${n}`);
const opt = (n, d) => { const i = argv.indexOf(`--${n}`); return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[i + 1] : d; };
// --shot-cells en-desktop[,sw-mobile..]: screenshots only for these locale-viewport cells (one full matrix with shots everywhere is ~70k files)
const SHOT_CELLS = (opt("shot-cells", "") || "").split(",").filter(Boolean);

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
const VP = { desktop: { width: 1280, height: 800 }, mobile: { width: 390, height: 844 } };   // phone = 390 px (rubric LM-2); emulation only, no physical device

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
  if (d.key === "mcp_client") return { kind: "staff", username: "m52_mcp_client", twofa: false };   // its own role-less login for the shell/DENY rows; the MCP token itself is minted through m52_api_client_pat (tokenSession)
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



// A new sign-in of an account expires its older pending 2FA challenge (auth.py expire_old_sessions), so parallel jobs of one
// persona refused each other's codes (run 30: 3 of 6 owner jobs BLOCKED). Sign-ins of one account run one at a time, password to session.
const LOGIN_Q = new Map();
function login(page, spec) {
  const key = spec.username || spec.email; if (!key) return loginOnce(page, spec);
  const run = (LOGIN_Q.get(key) || Promise.resolve()).then(() => loginOnce(page, spec));
  LOGIN_Q.set(key, run.catch(() => {}));
  return run;
}
async function loginOnce(page, spec) {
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
      // re-score 27 item 6: record what the server did on each attempt, so a refusal carries its cause (wrong code, rate limit,
      // expired session, server error, network failure or no answer at all) instead of a bare "refused"
      const seen = [];
      const onR = async (r) => { if (/\/auth\/2fa\/login-verify/.test(r.url())) seen.push(`${r.status()} ${(await r.text().catch(() => "")).slice(0, 90)}`); };
      const onF = (rq) => { if (/\/auth\/2fa\/login-verify/.test(rq.url())) seen.push(`network failure ${rq.failure()?.errorText || ""}`); };
      page.on("response", onR); page.on("requestfailed", onF);
      const why = [];
      try {
        for (let attempt = 0; attempt < 3 && !passed; attempt++) {
          if (attempt > 0) await page.waitForTimeout(2000);
          await settle(page);
          const n0 = seen.length, t0 = Date.now();
          await page.locator("#code").fill(totp(TOTP_SEED));
          await page.locator("form button[type=submit]").click();
          try { await page.waitForURL(/\/dashboard/, { timeout: 60000 }); passed = true; } catch { /* refused or slow: fresh code */ }
          if (!passed) why.push(`attempt ${attempt + 1}: ${seen.slice(n0).join("; ") || `no login-verify answer in ${Math.round((Date.now() - t0) / 1000)} s`}`);
        }
      } finally { page.off("response", onR); page.off("requestfailed", onF); }
      if (!passed) return { ok: false, note: `2FA code refused (${why.join(" | ")})` };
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

// Strict (M52 closure item 3): EVERY response >= 400 from the app or API origin (404 and non-/api/v1 paths included), every failed request,
// every uncaught error and every console.error is recorded. `allow` = regexes over "STATUS METHOD /path" the row whitelists as an intended 4xx.
const ALLOW_FILE = (() => { try { return JSON.parse(fs.readFileSync(path.join(PERS, "allow4xx.json"), "utf8")); } catch { return {}; } })();
const allowFor = (rowId) => Object.entries(ALLOW_FILE).filter(([rx]) => new RegExp(rx).test(rowId || "")).flatMap(([, v]) => v);
const ENV = { BASE, API, settle: (p) => settle(p), rxVariants: null, login: (p, s) => login(p, s) };
function collect(page, opts = {}) { return strictCollect(page, ENV, opts); }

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
  const col = await collect(page, { allow: allowFor(row.id) });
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
  return { status, why, ms: Date.now() - t0, tolerated: col.tolerated, whitelisted: col.whitelisted };
}

async function checkDeny(page, pid, row, url, screen) {
  const col = await collect(page, { allow: [/^(401|403|404) /, /^console /] });   // a refused page may answer 401/403/404 and log it: that IS the denial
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

/** ALLOW action rows of the customer and supplier portals: click through the real UI, SUBMIT, then read the state back through the portal API (closure item 1) */
async function partnerAction(page, realm, sid, ctx) {
  const clicks = []; const L = (s) => clicks.push(`${clicks.length + 1}. ${s}`); const loc = ctx.locale;
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const apiBase = realm === "portal" ? "/api/v1/portal-self" : "/api/v1/supplier-self";
  const write = async (what, fn, rx = /\/(portal|supplier)-self\//) => {
    L(what);
    const w = page.waitForResponse((r) => rx.test(r.url()) && !["GET", "HEAD", "OPTIONS"].includes(r.request().method()) && !/\/auth\/login/.test(r.url()), { timeout: 25000 }).catch(() => null);
    await fn(); const r = await w;
    if (!r) throw new Error(`no backend write after: ${what} (UI: ${(await page.locator("[role=alert], [role=status], .text-red-600, .text-red-700, .bg-red-50").allInnerTexts().catch(() => [])).join(" | ").slice(0, 160)})`);
    if (r.status() >= 400) throw new Error(`${r.request().method()} ${r.url().replace(API, "")} answered ${r.status()}: ${(await r.text()).slice(0, 160)}`);
    return { status: r.status(), url: r.url().replace(API, ""), body: await r.json().catch(() => ({})) };
  };
  const readback = async (p_, needle) => {
    const r = await page.request.get(API + p_); const txt = await r.text();
    if (r.status() !== 200 || (needle && !txt.includes(needle))) throw new Error(`readback GET ${p_} -> ${r.status()}, "${needle}" ${txt.includes(needle) ? "found" : "not found"}`);
    L(`backend readback GET ${p_} contains "${needle}"`);
  };
  const out = (ok, why) => ({ status: ok ? "PASS" : "FAIL", why: ok ? [] : [why], clicks });
  const home = realm === "portal" ? "/portal" : "/supplier"; const tabs = () => page.locator("main nav[aria-label] button");
  const tab = async (i) => { const tb = tabs(); if ((await tb.count()) <= i) throw new Error(`tab ${i} missing`); await tb.nth(i).click(); await settle(page); L(`open tab ${i}`); };
  const open = async () => { await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page); await decided(page); };
  try {
    if (sid === "act:sign_out") {
      await open();
      await write("click Sign out", () => page.locator("header button, button").filter({ hasText: /^\s*(sign ?out|log ?out|toka|ondoka|çıkış( yap)?)\s*$/i }).first().click(), /\/auth\/logout/);
      await page.waitForURL(/\/login/, { timeout: 15000 });
      await page.goto(BASE + home, { waitUntil: "domcontentloaded" }); await settle(page); await sleep(1500);
      const me = await page.request.get(API + apiBase + "/me");
      return out(/\/login/.test(page.url()) && me.status() === 401, `after sign-out the protected page is ${page.url()} and /me answered ${me.status()}`);
    }
    if (realm === "portal") {
      await open();
      if (sid === "act:change_password") {
        // changes the password through the form, then changes it back the same way. A change signs the login's other sessions out: the worker pool never runs two jobs of one portal/supplier login at once.
        const temp = "M52-Temp-" + Date.now().toString(36) + "-aA1"; const rx = /-self\/password$/;
        const change = async (cur, nw, what) => {
          const f = page.locator("form").filter({ has: page.locator('input[autocomplete="current-password"]') }).first(); const pw = f.locator('input[type="password"]');
          await pw.nth(0).fill(cur); await pw.nth(1).fill(nw); await pw.nth(2).fill(nw);
          return write(what, () => f.locator('button[type="submit"]').click(), rx);
        };
        await page.getByRole("button", { name: new RegExp(esc(tr(loc, "Change password")), "i") }).first().click(); L("open Change password");
        const a = await change(PASSWORD, temp, "submit a new password");
        let b;
        try { b = await change(temp, PASSWORD, "submit the original password again"); }
        catch (e) { await page.request.post(API + apiBase + "/password", { data: { current_password: temp, new_password: PASSWORD } }).catch(() => {}); throw e; }
        const me = await page.request.get(API + apiBase + "/me");
        return out(a.status === 200 && b.status === 200 && me.status() === 200, `change answered ${a.status}, change back ${b.status}, /me after it ${me.status()}`);
      }
      if (sid === "act:place_order" || sid === "act:reorder") {
        if (sid === "act:reorder") {
          await tab(2); const first = page.locator("button[aria-expanded]", { hasText: "M52-SO-" }).first(); await first.click(); L("open the seeded M-Pesa order");
          await page.getByRole("button", { name: new RegExp(esc(ptr(loc, "portal.orders.again")), "i") }).first().click({ timeout: 8000 }); L("click Order again"); await settle(page);
        } else {
          const q = page.locator("section input[type=number]:not([disabled])").first(); await q.waitFor({ timeout: 15000 }); await q.fill("2"); L("set quantity 2 on the first product");
        }
        const place = page.getByRole("button", { name: new RegExp(esc(ptr(loc, "portal.cart.place")), "i") }).first();
        const w = await write("click Place order", () => place.click({ timeout: 8000 }), /\/portal-self\/orders/);
        await readback(apiBase + "/orders", String(w.body.order_no || w.body.so_no || w.body.id));
        return out(true, "");
      }
      if (sid === "act:pay_mpesa") {
        await tab(2); const first = page.locator("button[aria-expanded]", { hasText: "M52-SO-" }).first(); await first.click(); L("open the seeded M-Pesa order");
        let w;
        try { w = await write("click Pay with M-Pesa", () => page.getByRole("button", { name: new RegExp(esc(ptr(loc, "portal.orders.payMpesa")), "i") }).first().click({ timeout: 8000 }), /mpesa/i); }
        catch (e) {   // one seeded order per login: after the first cell's request the backend refuses a repeat for two minutes (409) and limits requests per user (429). Not a pass: the request itself is proven only by the cell that got 2xx.
          if (/answered (409|429)/.test(String(e.message))) return { status: "ACTION_VISIBLE_ONLY", why: ["button shown and clicked; backend refused the repeat request by design: " + String(e.message).slice(0, 200)], clicks };
          throw e;
        }
        return out([200, 201, 202].includes(w.status), `M-Pesa request answered ${w.status}`);
      }
      if (sid === "act:submit_claim") {
        await tab(4); const f = page.locator("form[aria-label]").first(); await f.locator("textarea").fill("Two bottles arrived leaking (synthetic M52 claim " + Date.now().toString(36) + ")"); L("fill the claim text");
        const w = await write("click Submit claim", () => page.getByRole("button", { name: new RegExp(esc(ptr(loc, "portal.claim.submit")), "i") }).click(), /\/claims/);
        await readback(apiBase + "/claims", String(w.body.claim_no || w.body.id)); return out(true, "");
      }
      if (sid === "act:create_ticket") {
        await tab(5); const f = page.locator("form[aria-label]").first(); const subj = "M52 ticket " + Date.now().toString(36);
        await f.locator("input").first().fill(subj); await f.locator("textarea").first().fill("The pump on my POVU hand-wash bottle does not dispense (synthetic)"); L("fill subject and description");
        const w = await write("click Open ticket", () => f.locator("button").last().click(), /\/tickets/);
        await readback(apiBase + "/tickets", String(w.body.ticket_no || subj)); return out(true, "");
      }
    } else {
      await open();
      if (sid === "act:acknowledge_po" || sid === "act:propose_eta") {
        await page.locator("main button").filter({ hasText: /M52-PO|PO/ }).first().click({ timeout: 10000 }); L("open the first purchase order"); await settle(page);
        if (sid === "act:acknowledge_po") {
          await page.getByLabel("Response").selectOption("ACCEPTED"); L("choose Accept");
          const w = await write("click Send response", () => page.getByRole("button", { name: "Send response" }).click(), /acknowledg|respond|response/i);
          return out([200, 201].includes(w.status), `response answered ${w.status}`);
        }
        const d = new Date(Date.now() + 30 * 864e5).toISOString().slice(0, 10);
        await page.getByLabel("New delivery date", { exact: true }).fill(d); await page.getByLabel("Reason for new date").fill("Packaging resin delayed at the port (synthetic)"); L(`propose ${d}`);
        const w = await write("click Propose date", () => page.getByRole("button", { name: "Propose date" }).click(), /eta|reschedul|propos/i);
        return out([200, 201].includes(w.status), `proposal answered ${w.status}`);
      }
      if (sid === "act:upload_document") {
        await tab(1); const name = `m52-cert-${Date.now().toString(36)}.pdf`;
        const pdf = Buffer.from("%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n");
        await page.locator("input[type=file]").setInputFiles({ name, mimeType: "application/pdf", buffer: pdf }); L(`choose ${name}`);
        await write("click Upload", () => page.getByRole("button", { name: "Upload" }).click(), /documents|upload/i);
        await readback(apiBase + "/documents", name); return out(true, "");
      }
    }
  } catch (e) { return { status: "FAIL", why: [String(e.message).slice(0, 300)], clicks }; }
  return null;
}

async function partnerRow(page, spec, row, ctx) {
  const m = /^[^|]+\|ext:(portal|supplier):(.*)$/.exec(row.id); if (!m) return null;
  const [, realm, sid] = m; const t0 = Date.now(); let status = "PASS", why = [];
  const col = await collect(page, { partner: true, allow: row.expect === "DENY" ? [/^(401|403|404) /, /^console /] : allowFor(row.id) });
  try {
    const home = realm === "portal" ? "/portal" : "/supplier";
    if (row.expect === "ALLOW" && row.type === "action") {
      if (realm === "portal" && (sid === "act:pay_mpesa" || sid === "act:reorder") && spec.email) {   // test-only: the seeded order is first in the list and payable again (no pending request, limiter key cleared)
        try { execFileSync("python", [path.join(ROOT, "backend", "scripts", "m52_fixture_portal_pay.py"), spec.email], { env: process.env, encoding: "utf8", timeout: 30000 }); } catch (e) { return { status: "BLOCKED", why: ["portal pay fixture failed: " + String(e.message).slice(0, 150)], ms: Date.now() - t0 }; }
      }
      const pa = await partnerAction(page, realm, sid, ctx);
      if (pa) {
        col.stop(); const net = col.net.filter((n) => !/ \/api\/v1\/auth\/(me|refresh)$/.test(n));
        if (pa.status === "PASS" && (net.length || col.errs.length)) return { status: "FAIL", why: ["strict: " + [...net, ...col.errs].slice(0, 3).join("; ")], ms: Date.now() - t0, clicks: pa.clicks };
        return { status: pa.status, why: pa.why, ms: Date.now() - t0, clicks: pa.clicks, tolerated: col.tolerated, whitelisted: col.whitelisted };
      }
    }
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
      const tabIdx = (realm === "portal" ? PORTAL_TAB_INDEX : SUPPLIER_TAB_INDEX)[{ "act:reorder": "tab:orders", "act:pay_mpesa": "tab:orders", "act:submit_claim": "tab:claims", "act:upload_document": "tab:docs" }[sid]];
      if (tabIdx !== undefined) { const tabs = page.locator("main nav[aria-label] button"); if ((await tabs.count()) > tabIdx) { await tabs.nth(tabIdx).click(); await settle(page); } }
      if (realm === "portal" && (sid === "act:reorder" || sid === "act:pay_mpesa")) {   // both buttons live inside an opened order: open the seeded M-Pesa order first, else absence proves nothing
        const ord = page.locator("button[aria-expanded]", { hasText: "M52-SO-" }).first();
        await ord.waitFor({ timeout: 15000 }).catch(() => {});   // the orders list loads after the tab opens
        if (!(await ord.count()) && process.env.M52_DEBUG) console.error("portal orders page:", (await mainText(page)).replace(/\s+/g, " ").slice(0, 400));
        if (!(await ord.count())) return { status: "BLOCKED", why: ["no seeded M52-SO- order in this account's list to open, so the absence of the button proves nothing"], ms: Date.now() - t0 };
        await ord.click(); await settle(page);
      }
      const present = realm === "portal"
        ? { "act:place_order": [ptr(ctx.locale, "portal.cart.place")], "act:reorder": [ptr(ctx.locale, "portal.orders.again")], "act:pay_mpesa": [ptr(ctx.locale, "portal.orders.payMpesa")], "act:submit_claim": [ptr(ctx.locale, "portal.claim.submit")] }[sid]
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
const CODE0 = codeState(ROOT);   // HEAD and tree state at start: stamped on every cell this run writes
ENV.rxVariants = makeVariants(CAT); ENV.RESULTS = RESULTS; ENV.ROOT = ROOT; ENV.matrix = matrix; ENV.opt = opt; ENV.chromium = chromium; ENV.flag = flag;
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
  write(n, v) {   // Windows can refuse an open while another worker or a scanner holds the file: retry briefly instead of losing the run
    fs.mkdirSync(RESULTS, { recursive: true });
    for (let i = 0; ; i++) { try { fs.writeFileSync(this.file(n), JSON.stringify(v)); return; } catch (e) { if (i >= 20) throw e; const t = Date.now() + 100 * (i + 1); while (Date.now() < t) { /* wait */ } } }
  },
};
const IDS = shared.read("_ids.json", {});          // route pattern -> concrete id resolved from a parent list
const SEEN = shared.read("_actions_seen.json", {}); // "screen|hint|viewport" -> true when an ALLOW persona saw the control
const TOKENS = shared.read("_tokens.json", {});     // public route pattern -> concrete path (written by seed_personas.py)
const flushShared = () => { shared.write("_ids.json", IDS); shared.write("_actions_seen.json", SEEN); };
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const FIXED_TOKENS = { "/book/manage/[token]": "/book/manage/m52-booking-manage-token-0001" };   // seed_personas.py g34_booking_manage (synthetic digest-stored manage token, not a secret)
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
/** GET a data endpoint the guard protects (guards that hide no control): 2xx with the right, 401/403 without it */
async function probeRow(page, r, probe, t0) {
  const base = (st, why) => ({ status: st, why: [why], ms: Date.now() - t0 });
  const resp = await page.request.get(API + probe).catch(() => null);
  if (!resp) return base("FAIL", `no answer from GET ${probe}`);
  if (r.expect === "ALLOW") return resp.status() < 300 ? base("PASS", `GET ${probe} answered ${resp.status()} (data gate, no control to hide)`) : base("FAIL", `GET ${probe} answered ${resp.status()} although the persona holds ${r.permission}`);
  return [401, 403].includes(resp.status()) ? base("PASS", `GET ${probe} refused with ${resp.status()} (data gate, no control to hide)`) : base("FAIL", `GET ${probe} answered ${resp.status()} without ${r.permission}`);
}

/** the guarded control is often behind a row, a panel or a tab: open them in turn (reads only) until the control shows */
async function revealControl(page, scan, url) {
  const attempts = [
    async () => { const row = page.locator("main tbody tr, main [role=row]:not(:first-child), main [role=listitem], main li").first(); if (!(await row.count())) return false; const a = row.locator("a, button").first(); await ((await a.count()) ? a : row).click({ timeout: 3000 }); return true; },
    async () => { const b = page.locator("main button[aria-expanded=false]").first(); if (!(await b.count())) return false; await b.click({ timeout: 3000 }); return true; },
    async () => { const tabs = page.locator("main [role=tab][aria-selected=false]"); const n = Math.min(await tabs.count(), 4); for (let i = 0; i < n; i++) { await tabs.nth(i).click({ timeout: 3000 }).catch(() => {}); await sleep(500); const s = await scan(); if (s.enabled) return true; } return false; },
    // a page that shows the control only after something is picked: the first option of each empty select, then the first clickable card
    async () => { const sels = page.locator("main select"); const n = Math.min(await sels.count(), 3); let any = false;
      for (let i = 0; i < n; i++) { const el = sels.nth(i); if (!(await el.isVisible().catch(() => false)) || (await el.inputValue().catch(() => "x"))) continue;
        const v = await el.evaluate((e) => [...e.options].find((o) => o.value && !o.disabled)?.value || "").catch(() => ""); if (!v) continue;
        await el.selectOption(v).catch(() => {}); any = true; await sleep(800); const s = await scan(); if (s.enabled) return true; }
      return any; },
    async () => { const card = page.locator("main div.cursor-pointer, main [role=button]:not(button)").first(); if (!(await card.count())) return false; await card.click({ timeout: 3000 }); return true; },
    // in-page tab bars built from plain buttons (no role=tab): a row of 2+ sibling buttons under one bar, e.g. the BOM page's Overview/Formula/Yield
    async () => { const tabs = page.locator("main div:has(> button + button) > button:not([aria-expanded])"); const n = Math.min(await tabs.count(), 16); const here = page.url(); for (let i = 0; i < n; i++) { if (process.env.M52_DEBUG) console.error("tab click", i, await tabs.nth(i).innerText().catch(() => "?")); await tabs.nth(i).click({ timeout: 3000 }).catch((e) => { if (process.env.M52_DEBUG) console.error("click failed", String(e.message).slice(0, 120)); }); await sleep(500); if (page.url() !== here) { await page.goto(here, { waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page); continue; } const s = await scan(); if (s.enabled) return true; await page.keyboard.press("Escape").catch(() => {});
      if (await page.locator("[role=dialog], [aria-modal=true], .fixed.inset-0").first().isVisible().catch(() => false)) { await page.goto(here, { waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page); await decided(page).catch(() => {}); } } return false; },
    // a row's own "View ..." / "Details" / "Manage" button opens the record panel (shipments: "View POs & containers")
    async () => { const btns = page.locator("main tbody button, main li button, main [role=row] button"); await btns.first().waitFor({ timeout: 10000 }).catch(() => {});
      const texts = await btns.allInnerTexts(); const i = texts.findIndex((t) => /^\s*(View|Details|Open|Manage|Review|Select)/i.test(t)); if (i < 0) return false; await btns.nth(i).click({ timeout: 3000 }); return true; },
  ];
  // revealing only reads: any write a reveal click would send (a row's first button can be Send or Accept) is aborted
  const guard = (route) => (["GET", "HEAD", "OPTIONS"].includes(route.request().method()) ? route.continue() : route.abort());
  await page.route(`${API}/**`, guard);
  try {
    if (process.env.M52_DEBUG) console.error("reveal start", page.url(), (await page.locator("main").innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 150));
    for (const open of attempts) {
      if (open !== attempts[0]) { await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {}); await settle(page); await decided(page).catch(() => {}); await sleep(2500); }   // every attempt starts from the untouched page (a click can open an edit form or a dialog that replaces the list)
      try { if (!(await open())) { if (process.env.M52_DEBUG) console.error("attempt false", attempts.indexOf(open)); continue; } } catch (e) { if (process.env.M52_DEBUG) console.error("attempt threw", attempts.indexOf(open), String(e.message).slice(0, 100)); continue; }
      // the opened panel can load its record after a slow GET under load (pilot "Measurements and result"): look again for ~4 s
      let s = await scan(); for (let w = 0; w < 6 && !s.enabled; w++) { await sleep(700); s = await scan(); } if (s.enabled) return s;
      if (process.env.M52_DEBUG) console.error("reveal attempt", attempts.indexOf(open), JSON.stringify({ v: s.visible, e: s.enabled }), (await page.locator("main").innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 150));
      await page.keyboard.press("Escape").catch(() => {});
    }
  } finally { await page.unroute(`${API}/**`, guard).catch(() => {}); }
  try { await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); } catch { /* the next row navigates again */ }
  return null;
}

// matrix action row -> the scripted flow (m52-actions.mjs) that performs it on its own record; the flow runs per persona as `${flow}@${persona}`
const ROW_FLOW = {
  "nav:products::products.delete": "VO-PD", "nav:suppliers::suppliers.delete": "VO-SU",
  "nav:materials::materials.delete": "VO-MA", "nav:recipes::recipe.delete": "VO-RD", "page:/dashboard/recipes/[id]::recipe.approve": "VO-RA",
  "page:/dashboard/npd/[id]::npd.approve": "VO-NPD", "page:/dashboard/bom/[id]::bom.delete": "VO-BL", "nav:bom#conversion::bom.export": "VO-BX",
  "nav:payroll#reports::payroll_ke.export": "VO-PX", "nav:crm#inbox::crm.edit|crm.edit_all|crm.edit_own_region": "VO-IN",
  "nav:production#warehouse-links::production.approve": "VO-WL",
  "page:/dashboard/recipes/[id]::recipe.delete": "VO-RI", "page:/dashboard/recipes/[id]::recipe.obsolete": "VO-RO",
  "page:/dashboard/bom/[id]::bom.archive": "VO-BA", "page:/dashboard/bom/[id]::bom.ai": "VO-BAI", "nav:maintenance#predictive::maintenance.predict": "VO-MP",
  "page:/dashboard/marketing/trade-spend/[id]::trade_spend.approve": "VO-TS", "page:/dashboard/marketing/brand-spend/[id]::brand_spend.approve": "VO-BS",
  "page:/dashboard/marketing/influencers/[id]::influencers.create": "VO-IL",
  "page:/dashboard/payroll/runs/[id]::payroll_ke.create": "VO-PRC", "page:/dashboard/payroll/runs/[id]::payroll_ke.approve": "VO-PRA",
  "nav:marketing#studio::campaigns.create": "VO-SC", "nav:marketing#studio::campaigns.approve": "VO-SA",
  "nav:bom#substitutes::bom.approve": "VO-SUBP", "nav:bom#substitutes::quality.approve": "VO-SUBQ",
  // R23-18 (m52-vo-flows.mjs): finance, e-signature, template approval and stock forms
  "nav:finance#exchange-rates::finance.create": "VO-FX", "nav:finance#posting-rules::finance.configure": "VO-PRP", "nav:finance#posting-rules::finance.approve": "VO-PRV",
  "nav:documents#esign::esign.request": "VO-ER", "nav:documents#esign::esign.cancel": "VO-EC", "page:/dashboard/documents/templates::document_templates.approve": "VO-DT",
  "nav:inventory::inventory.receive_all": "VO-IR", "nav:inventory::inventory.dispatch_all": "VO-II", "nav:inventory::inventory.transfer_all": "VO-IT",
  "nav:quality#sds::quality.edit": "VO-SDS", "nav:marketing#brand-vault::marketing.edit": "VO-BV", "page:/dashboard/recipes/reconciliation::integrations.edit": "VO-RCN", "page:/dashboard/recipes/pilot::production.view": "VO-PLV", "page:/dashboard/recipes/claims::marketing.approve": "VO-CLR",
  "page:/dashboard/recipes/pilot::production.edit": "VO-PLE", "page:/dashboard/recipes/pilot::quality.approve": "VO-PLQ",
};
let FLOW_CELLS = null;
function flowProof(pid, rowId, cellKey) {
  const id = ROW_FLOW[rowId.replace(/^[^|]+\|/, "")]; if (!id) return null;
  if (!FLOW_CELLS) {
    const dir = path.join(ROOT, "coordination", "milestones", "M52", "gate", "actions"); FLOW_CELLS = {};
    try { for (const f of fs.readdirSync(dir).filter((x) => /^[a-z]+\.json$/.test(x))) Object.assign(FLOW_CELLS, JSON.parse(fs.readFileSync(path.join(dir, f), "utf8")).cells || {}); } catch { /* no flow run yet */ }
  }
  const who = (loginSpec(pid).username || "").replace(/^m52_/, ""); const flow = `${id}@${who}`;
  const c = FLOW_CELLS[`${flow}|${cellKey}`] || { status: "NOT_RUN" }; return { ...c, flow, title: c.flow || "" };
}

// controls that appear only after a known click on their screen (reviewed in gate/rerun_blocked/README.md): url override and labels to click first
const ROW_OPEN = {
  "nav:quality::quality.view|quality.view_all|quality.gate_configure": { url: "/dashboard/quality?tab=gates" },
  "nav:quality::quality.view_all|quality.gate_configure": { url: "/dashboard/quality?tab=gates" },
  "nav:quality::quality.gate_configure": { url: "/dashboard/quality?tab=gates" },
  "nav:sales#quotes::esign.view": { rowClick: ["M52-Q-0001", "Share"] }, 
  // request: M52-Q-0001 has no open envelope: pick the simulated provider and type a signer (nothing is sent: writes are aborted); cancel: M52-Q-0003 carries the seeded open envelope
  "nav:sales#quotes::esign.request": { rowClick: ["M52-Q-0001", "Share"], check: ['input[name^="prov-"]'], fills: [["Signer name", "M52 Signer"], ["Signer e-mail", "signer@example.com"]] },
  "nav:sales#quotes::esign.cancel": { rowClick: ["M52-Q-0003", "Share"], fills: [["Cancel reason", "M52 synthetic reason"]] },
  "nav:documents#esign::esign.request": { clicks: ["DocuSign / Adobe Sign"] }, "nav:documents#esign::esign.cancel": { clicks: ["DocuSign / Adobe Sign"], fills: [["Cancel reason", "M52 synthetic reason"]] },
  "nav:documents#esign::esign.view": { clicks: ["DocuSign / Adobe Sign"] }, "nav:documents#esign::esign.admin": { clicks: ["DocuSign / Adobe Sign"] },
  "page:/dashboard/recipes/pilot::production.edit": { clicks: ["Measurements and result"] },   // the form of the first pilot order (VO-PLE makes them)
  "page:/dashboard/shelf-life/retest-queue::shelf_life.create": { combo: "Lot" },   // the CoA capture button shows once a lot is picked
  "nav:marketing#brand-vault::marketing.edit": { clicks: ["Connection"] },   // "Sync now" lives on the Connection tab
  "nav:utility-management#iot::iot.ingest": { clicks: ["Ingest Data"] }, "nav:utility-management#iot::iot.configure": { clicks: ["+ Threshold"] },
  "page:/dashboard/quality/packaging-specs::quality.create": { clicks: ["M52-MAT-SLES"] }, "page:/dashboard/quality/packaging-specs::quality.approve": { clicks: ["M52-MAT-SLES"] },
  // logistics arrivals: pick the first shipment in the selector, then open the tab that holds the control; shipments: open the first row's "View POs & containers" dialog
  "nav:logistics#arrivals::logistics.view": { pickFirst: "#arrival-shipment-selector", clicks: ["Local Costs & Payments"] },
  "nav:logistics#arrivals::logistics.create": { pickFirst: "#arrival-shipment-selector", clicks: ["Customs Clearance (KRA)"] },
  "nav:logistics#shipments::logistics.create": { clicks: ["View POs & containers"] },
  "nav:procurement#suppliers::quality.view|quality.view_all": { clicks: ["CAPA"] },   // the CAPA history section lives in the dialog opened by the row's CAPA button
  "nav:marketing#studio::campaigns.approve": { pickFirst: "main header select" },   // the approve button shows once a campaign is picked (newest first)
  "nav:maintenance#predictive::maintenance.create": { select: ["REVIEWED"] }, "nav:maintenance#predictive::maintenance.review_prediction": { select: ["REVIEWED"] },
};
async function openRow(page, rowId, locale) {   // reads only: writes are aborted while the opening clicks run
  const o = ROW_OPEN[rowId.replace(/^[^|]+\|/, "")]; if (!o || (!o.clicks && !o.rowClick && !o.select && !o.pickFirst && !o.combo)) return;
  const guard = (route) => (["GET", "HEAD", "OPTIONS"].includes(route.request().method()) ? route.continue() : route.abort());
  await page.route(`${API}/**`, guard);
  try {
    for (const v of o.select || []) { await page.locator("main select").evaluateAll((els, val) => { const el = els.find((e) => [...e.options].some((x) => x.value === val)); if (el) el.dataset.m52pick = "1"; }, v); await page.locator("main select[data-m52pick]").first().selectOption(v).catch(() => {}); await sleep(900); }
    if (o.pickFirst) { const sel = page.locator(o.pickFirst).first(); await sel.waitFor({ timeout: 15000 }).catch(() => {}); let v = "";
      for (let i = 0; i < 30 && !v; i++) { v = await sel.evaluate((e) => [...e.options].find((x) => x.value && !x.disabled)?.value || "").catch(() => ""); if (!v) await sleep(500); }   // under load the options arrive after the select
      if (v) await sel.selectOption(v).catch(() => {}); await sleep(900); }
    if (o.combo) {   // an EntityPicker: focus it, then take its first real option
      const cb = page.getByRole("combobox", { name: tr(locale, o.combo), exact: true }).first(); await cb.click({ timeout: 5000 }).catch(() => {});
      const opt = page.locator('[role=listbox] [role=option]:not([aria-disabled="true"])').first(); await opt.waitFor({ timeout: 15000 }).catch(() => {});
      await opt.click({ timeout: 5000 }).catch(() => {}); await sleep(1200); }
    if (o.rowClick) {
      // a list that shows only its newest rows: find an older record through the page's own search box
      const box = page.locator('main input[type="search"]').first();
      if (!(await page.locator("main tr, main li, main [role=row]").filter({ hasText: o.rowClick[0] }).count()) && await box.count()) { await box.fill(o.rowClick[0]); await sleep(1500); }
      const row = page.locator("main tr, main li, main [role=row]").filter({ hasText: o.rowClick[0] }).first(); await row.locator("button, a").filter({ hasText: tr(locale, o.rowClick[1]) }).first().click({ timeout: 5000 }).catch(() => {}); await sleep(800); }
    for (const l of o.clicks || []) { await page.locator("main button, main [role=tab], main a").filter({ hasText: tr(locale, l) }).first().click({ timeout: 5000 }).catch(() => {}); await sleep(800); }
    for (const sel of o.check || []) { await page.locator(sel).first().check({ timeout: 5000 }).catch(() => {}); await sleep(300); }
    for (const [lab, val] of o.fills || []) { await page.getByLabel(tr(locale, lab)).first().fill(val, { timeout: 5000 }).catch(() => {}); await sleep(200); }
  } finally { await page.unroute(`${API}/**`, guard).catch(() => {}); }
}

async function actionRow(page, pid, r, url, locale, vpName) {
  { const o = ROW_OPEN[r.id.replace(/^[^|]+\|/, "")]; if (o?.url) url = o.url; }
  const t0 = Date.now(); const hint = r.controls?.find((c) => c.hint)?.hint; const probe = r.controls?.find((c) => c.probe)?.probe;
  const base = (st, why, extra = {}) => ({ status: st, why: why ? [why] : [], ms: Date.now() - t0, ...extra });
  if (r.expect === "CHECK" && /::expr:lifecyclePermission$/.test(r.id)) {   // bom/[id]: the next-step button of a DRAFT version is guarded by bom.edit (UNDER_REVIEW: bom.approve, APPROVED: bom.release); the seeded record is a DRAFT
    const sib = matrix.personas[pid]?.rows.find((x) => x.id === `${pid}|page:/dashboard/bom/[id]::bom.edit`);
    if (!sib || !["ALLOW", "DENY"].includes(sib.expect)) return base("BLOCKED", "permission is a runtime expression and the persona has no bom.edit row to derive it from");
    await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); await decided(page);
    const t = await mainText(page); if (await page.getByTestId("access-denied").count() || isBlank(t)) return base("BLOCKED", "the BOM page did not render for this persona");
    const names = ["Submit for Review", "Approve", "Release"].map((k) => tr(locale, k));
    const all = await page.locator("main button").allInnerTexts(); const n = all.filter((x) => names.includes(x.trim())).length;
    const first = page.locator("main button").filter({ hasText: names[0] }).first();
    const draft = !!(await page.getByText(/^\s*DRAFT\s*$/).count());
    if (sib.expect === "ALLOW") return n && await first.isEnabled() ? base("PASS", "the next-step button of the DRAFT BOM is shown and enabled (guard resolves to bom.edit)") : base("BLOCKED", draft ? "no next-step button although the persona may edit" : "the record is not a DRAFT, so the guard resolves to another permission");
    return n ? base("FAIL", "next-step button shown without bom.edit") : base(draft ? "PASS" : "BLOCKED", draft ? "no next-step button on the DRAFT BOM (guard resolves to bom.edit)" : "the record is not a DRAFT");
  }
  if (r.expect === "CHECK") return base("BLOCKED", "permission is a runtime expression");
  if (!hint && probe) return await probeRow(page, r, probe, t0);
  if (!hint) return base("BLOCKED", "no label, data-testid or API probe next to the guard in source (listed in MATRIX.md: action guards without label)");
  const screenKey = `${r.screen}|${hint}`;   // a label seen on desktop counts for mobile too
  if (true) { /* always a fresh load: a previous row on the same URL may have left a tab, a dialog or an error banner open */ /* the exact screen, tab included: a row run on its own must not inherit another tab of the same page */ try { await page.goto(BASE + url, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(page); await decided(page, 15000); } catch { /* checked below */ } }
  await openRow(page, r.id, locale);
  const isTid = hint.startsWith("testid:");
  const label = isTid ? hint.slice(7) : tr(locale, hint);
  // a guarded text field (input/textarea/select) is named by its aria-label, not by inner text
  const mkLoc = () => {
    if (isTid) return page.locator(`[data-testid="${label}"]`);
    const scope = page.locator("main, [role=dialog], [aria-modal=true]"); const q = label.replace(/(["\\])/g, "\\$1");
    return scope.locator("button, [role=button], a, [role=tab], summary").filter({ hasText: label }).or(scope.locator(`input[aria-label="${q}"], textarea[aria-label="${q}"], select[aria-label="${q}"]`));
  };
  const scan = async () => {
    // a control whose whole text is the label wins over one that only contains it (sw "Usimamizi" is also the start of 50 "Usimamizi wa ..." labels)
    const exact = isTid ? null : page.locator("main, [role=dialog], [aria-modal=true]").locator("button, [role=button], a, [role=tab], summary").filter({ hasText: new RegExp(`^\\s*${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*$`) });
    const loc = exact && (await exact.count()) ? exact : mkLoc(); const n = await loc.count(); let visible = 0, enabled = 0, firstEnabled = null;
    for (let i = 0; i < Math.min(n, 8); i++) {
      const el = loc.nth(i);
      if (!(await el.isVisible().catch(() => false))) continue;
      visible++;
      const dis = await el.evaluate((e) => e.disabled || e.getAttribute("aria-disabled") === "true" || !!e.closest("button:disabled")).catch(() => true);
      if (!dis) { enabled++; if (firstEnabled === null) firstEnabled = i; }
    }
    return { loc, visible, enabled, firstEnabled };
  };
  let s = await scan();
  if (r.expect === "ALLOW") {
    for (let i = 0; i < 6 && !s.visible; i++) { await sleep(2500); s = await scan(); }   // a list the control hangs on may still be loading under load
    if (!s.enabled) { const rv = await revealControl(page, scan, url); if (rv) s = rv; }
    if (!s.enabled && s.visible) {   // a control disabled until its form is filled: fill the empty inputs with synthetic values (nothing is sent: writes are aborted)
      const guard = (route) => (["GET", "HEAD", "OPTIONS"].includes(route.request().method()) ? route.continue() : route.abort());
      await page.route(`${API}/**`, guard);
      try {
        const ins = page.locator("main input:visible, main textarea:visible"); const n = Math.min(await ins.count(), 12);
        for (let i = 0; i < n; i++) { const el = ins.nth(i); const t = (await el.getAttribute("type")) || "text"; if (await el.inputValue().catch(() => "x")) continue;
          if (["checkbox", "radio", "file", "hidden", "submit", "button", "search"].includes(t)) continue;
          await el.fill(t === "date" ? new Date().toISOString().slice(0, 10) : t === "number" ? "1" : t === "datetime-local" ? new Date().toISOString().slice(0, 16) : "M52 synthetic reason").catch(() => {}); }
        await sleep(400); s = await scan();
      } finally { await page.unroute(`${API}/**`, guard).catch(() => {}); }
    }
    if (!s.enabled) return base("BLOCKED", s.visible ? "label found but disabled even after opening a row, a panel and the tabs (the page needs data the seed lacks)" : `label "${label}" not found on the screen after opening the first row, a panel and each tab (the seed lacks the record that shows it, or the hint is a heading)`);
    SEEN[screenKey] = true;
    // a control whose effect a scripted flow proved for THIS persona in this locale and viewport (m52-actions.mjs, gate/actions): its cell is that flow's result
    const fp = flowProof(pid, r.id, `${vpName}.${locale}`);
    if (fp?.status === "PASS") return base("PASS", `visible and enabled; proven by flow ${fp.flow} "${fp.title}" on its own record (same persona, locale, viewport): ${(fp.click_log || []).slice(-2).join(" ")}`.slice(0, 400), { flow: fp.flow });
    const notProven = fp ? ` Flow ${fp.flow} is ${fp.status}${fp.reason ? ": " + String(fp.reason).slice(0, 120) : ""}.` : "";
    // a test id on a section, form or text (not a control): the permission shows or hides content, which the scan above has proven
    const tag = isTid ? await s.loc.nth(s.firstEnabled).evaluate((e) => (e.matches("button, a, input, select, textarea, summary, [role=button], [role=tab], [onclick]") ? "" : e.tagName.toLowerCase())).catch(() => "") : "";
    const field = !isTid ? await s.loc.nth(s.firstEnabled).evaluate((e) => (/^(input|textarea|select)$/i.test(e.tagName) ? e.tagName.toLowerCase() : "")).catch(() => "") : "";
    if (field) return base("PASS", `guarded <${field}> "${label}" is shown and enabled for this persona; a text field has nothing of its own to click`);
    if (tag) return base("PASS", `guarded <${tag}> is shown to this persona; it is a container or text, not a control, so there is nothing of its own to click`);
    // decided on the English source label, so every locale treats the same control the same way (the Turkish "kaydet" is in "+ Log ..." buttons too)
    if (!isTid && SKIP_RE.test(hint)) return base("ACTION_VISIBLE_ONLY", "visible and enabled; label is destructive/external so it was never clicked here and no scripted flow of this persona proves its effect." + notProven);
    const sw = await sweepOne(page, s.loc.nth(s.firstEnabled));
    if (sw.opened) return base("PASS", "", { opened: true, mutationsAborted: sw.blocked });
    if (sw.navigated) return base(sw.landed ? "PASS" : "FAIL", sw.landed ? `navigates to ${sw.navigated}; the page rendered` : `navigates to ${sw.navigated}, which did not render for this persona (${sw.landedWhy})`, { opened: false, navigated: sw.navigated });
    return base("ACTION_VISIBLE_ONLY", (sw.blocked.length ? `visible and enabled; the click sends ${sw.blocked[0]} directly (aborted in the sweep, effect not verified here).` : "visible and enabled; click opened no dialog/form and went nowhere, nothing submitted.") + notProven, { opened: false, mutationsAborted: sw.blocked });
  }
  // DENY: the control must be absent or disabled. A stable data-testid proves absence once the screen has rendered (the id exists in the source on a
  // control gated by exactly this permission); a label needs an ALLOW sighting first, because a translated label might simply never match.
  if (isTid) {
    const t = await mainText(page);
    if (await page.getByTestId("access-denied").count() || isBlank(t)) return base("BLOCKED", "the screen did not render for this persona, so the absence of the control proves nothing");
  } else if (!SEEN[screenKey] && screenKey === "nav:my-hr|AI Insights") {   // no persona with hr.view may open My HR, so no ALLOW sighting can exist: prove the guarded page itself
    const url = "/dashboard/ess/ai";
    if (await page.getByRole("link", { name: label }).count()) return base("FAIL", `"${label}" link shown without hr.view`);
    await page.goto(BASE + url, { waitUntil: "domcontentloaded" }); await settle(page);
    const d = await decided(page);   // the old path redirects to the HR workspace, which must itself refuse this persona
    const ok = /\/login/.test(page.url()) || d.denied || isBlank(d.txt);
    return base(ok ? "PASS" : "FAIL", ok ? `no "${label}" link, and ${url} (now ${new URL(page.url()).pathname}) shows the access denial` : `${url} rendered without hr.view at ${page.url()}: ${d.txt.slice(0, 120)}`);
  } else if (!SEEN[screenKey]) return base("BLOCKED", "no ALLOW run has shown this label yet, so absence proves nothing (run an ALLOW persona of the same screen first)");
  if (s.enabled) {
    const same = isTid ? [] : sameWord(locale, label, hint);
    if (same.length) return base("BLOCKED", `"${label}" is also the ${locale} text of ${same.slice(0, 4).map((k) => `"${k}"`).join(", ")}: an enabled control with that word may be a different one; the en run decides this row`);
    return base("FAIL", `control "${label}" is visible and enabled without the right`);
  }
  return base("PASS", s.visible ? "present but disabled" : (isTid ? "hidden (testid absent)" : "hidden"));
}

async function sweepOne(page, locator) {
  const blocked = [];
  const handler = (route) => { const m = route.request().method(); if (m === "GET" || m === "HEAD" || m === "OPTIONS") return route.continue(); blocked.push(`${m} ${route.request().url().replace(API, "")}`.slice(0, 100)); return route.abort(); };
  await page.route(`${API}/**`, handler);
  let opened = false, navigated = "", landed = false, landedWhy = "";
  try {
    const start = page.url();
    const before = await page.evaluate(() => document.querySelectorAll("input,textarea,select,[role=dialog]").length).catch(() => 0);
    await locator.click({ timeout: 3000 });
    for (let i = 0; i < 6; i++) {   // a router.push or a lazy dialog can take longer than one tick
      await sleep(300);
      if (page.url() !== start || (await page.evaluate(() => !!document.querySelector("[role=dialog],[aria-modal=true],.fixed.inset-0")).catch(() => false))) break;
    }
    if (page.url() !== start) {
      navigated = page.url().replace(BASE, ""); await settle(page);
      const t = await mainText(page).catch(() => ""); const denied = await page.getByTestId("access-denied").count().catch(() => 0);
      landed = !denied && !isBlank(t) && !/\/login/.test(page.url()); landedWhy = denied ? "access denied" : isBlank(t) ? "empty page" : /\/login/.test(page.url()) ? "sent to login" : "";
      await page.goBack({ waitUntil: "domcontentloaded" }).catch(() => {}); await settle(page);
    }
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
  return { opened, blocked, navigated, landed, landedWhy };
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
    const out = page.locator("button, a").filter({ hasText: /^\s*(sign ?out|log ?out|toka|ondoka|çıkış( yap)?)\s*$/i });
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

/** Field-app actions that SUBMIT (closure item 6): check in, order, collect, M-Pesa STK, start trip, proof of delivery. Geolocation is granted to the context; the signature is drawn on the real canvas. */
async function fieldAct(page, sid, ctx) {
  const clicks = []; const L = (s) => clicks.push(`${clicks.length + 1}. ${s}`); const loc = ctx.locale;
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); const rxOf = (k) => new RegExp(esc(tr(loc, k).split("{")[0].split("·")[0].trim() || k), "i");
  const write = async (what, fn, rx) => {
    L(what);
    const w = page.waitForResponse((r) => rx.test(r.url()) && !["GET", "HEAD", "OPTIONS"].includes(r.request().method()), { timeout: 25000 }).catch(() => null);
    await fn(); const r = await w;
    if (!r) throw new Error(`no backend write after: ${what} (UI: ${(await page.locator("[role=alert], [role=status], .text-red-600, .text-red-700, .bg-red-50").allInnerTexts().catch(() => [])).join(" | ").slice(0, 160)})`);
    if (r.status() >= 400) throw new Error(`${r.request().method()} ${r.url().replace(API, "")} answered ${r.status()}: ${(await r.text()).slice(0, 160)}`);
    return { status: r.status(), body: await r.json().catch(() => ({})) };
  };
  const readback = async (p_, needles) => {
    const r = await page.request.get(API + p_); const txt = await r.text(); const hit = needles.filter(Boolean).find((n) => txt.includes(String(n)));
    if (r.status() !== 200 || !hit) throw new Error(`readback GET ${p_} -> ${r.status()}, none of [${needles.filter(Boolean).join(", ")}] found`);
    L(`backend readback GET ${p_} contains "${hit}"`);
  };
  const out = (ok, why) => ({ status: ok ? "PASS" : "FAIL", why: ok ? [] : [why], clicks });
  const home = async () => { await page.goto(BASE + "/dashboard/field", { waitUntil: "domcontentloaded" }); await settle(page); await decided(page); L("open /dashboard/field"); };
  const openTab = async (key) => { const b = page.locator("main nav[aria-label] button").filter({ hasText: rxOf(key) }).first(); if (await b.count()) { await b.click(); await settle(page); L(`open tab "${key}"`); } };
  const openStop = async () => { const b = page.locator("main button[aria-expanded]").first(); await b.waitFor({ timeout: 12000 }); await b.click(); await sleep(500); L("open the first stop"); };
  const mode = async (i) => { await page.locator("[role=tab]").nth(i).click(); await sleep(400); };
  try {
    await home();
    if (sid === "act:check_in") {
      await openTab("My route"); await openStop(); await mode(0);
      await page.getByLabel(rxOf("Visit result")).selectOption({ index: 0 }); L("choose the first visit result");
      const w = await write("click Save visit", () => page.getByRole("button", { name: rxOf("Save visit") }).click(), /\/field\/visits$/);
      await readback("/api/v1/field/today", [w.body.id, "NO_ORDER", "no order"]); return out(true, "");
    }
    if (sid === "act:take_order") {
      await openTab("My route"); await openStop(); await mode(2);
      const s = page.getByLabel(rxOf("Search products")).first(); await s.fill("POVU"); await sleep(900); L("search products: POVU");
      const q = page.locator("input[type=number]:visible").first(); await q.fill("2"); L("quantity 2 on the first product");
      // a rep holds no sales.view, so the readback is the rep's own day: today's sold amount grows by the order
      const sold = async () => (await (await page.request.get(API + "/api/v1/field/today")).json()).sold_today;
      const before = await sold();
      const w = await write("click Send order", () => page.getByRole("button", { name: rxOf("Send order · {kes}") }).click(), /\/field\/orders$/);
      const after = await sold(); L(`backend readback GET /api/v1/field/today sold_today ${before} -> ${after} (order ${w.body.order_no})`);
      return out(!!w.body.order_no && after > before, `order ${w.body.order_no}: sold_today ${before} -> ${after}`);
    }
    if (sid === "act:collect_at_stop" || sid === "act:record_collection") {
      if (sid === "act:collect_at_stop") { await openTab("My route"); await openStop(); await mode(3); } else { await openTab("My collections"); await openStop(); }
      await page.getByRole("combobox", { name: rxOf("Invoice") }).first().selectOption({ index: 1 }).catch(() => { throw new Error("no open invoice to collect against (the seed has none for this customer)"); }); L("choose the first open invoice");
      await page.getByLabel(rxOf("Payment method")).selectOption({ index: 0 }).catch(() => {});
      const amt = page.getByLabel(rxOf("Amount")).first(); await amt.fill("1"); L("amount 1");   // picking an invoice pre-fills its whole balance; the seed has one open invoice per customer and every cell records a collection against it
      const w = await write("click Record collection", () => page.getByRole("button", { name: rxOf("Record collection") }).click(), /\/field\/collections$/);
      await readback("/api/v1/field/collections", [w.body.id, w.body.receipt_no]); return out(true, "");
    }
    if (sid === "act:mpesa_stk") {
      if ((extDefs[ctx.pid]?.caps || []).includes("rep")) { await openTab("My route"); await openStop(); await mode(3); } else { await openTab("My collections"); await openStop(); }   // the same collection form: at a stop, or in the collect tab
      await page.getByRole("combobox", { name: rxOf("Invoice") }).first().selectOption({ index: 1 }).catch(() => { throw new Error("no open invoice for the STK push"); });
      await page.getByRole("combobox", { name: rxOf("Payment method") }).first().selectOption("MPESA").catch(() => {});   // the phone field only exists for M-Pesa
      await page.getByLabel(rxOf("Amount")).first().fill("1");
      const ph = page.getByLabel(rxOf("Customer phone"));   // the server sends STK requests only to the number on file; the form pre-fills it from the stop (a walk flow may change it)
      if (!(await ph.inputValue()).trim()) { await ph.fill("+254700000001"); L("customer phone +254700000001"); } else L(`customer phone on file ${await ph.inputValue()}`);
      const w = await write("click Send M-Pesa request", () => page.getByRole("button", { name: rxOf("Send M-Pesa request to phone") }).click(), /\/stk$/);
      return out(w.status === 201, `STK answered ${w.status}`);
    }
    if (sid === "act:start_trip" || sid === "act:pod") {
      await openTab("My deliveries");
      const startBtn = page.getByRole("button", { name: rxOf("Start trip") }).first();
      if (sid === "act:start_trip" || (await startBtn.count())) {
        await write("click Start trip", () => startBtn.click({ timeout: 8000 }), /\/trips\/.*\/start$/);
        await readback("/api/v1/field/trips", ["IN_TRANSIT"]);
        if (sid === "act:start_trip") return out(true, "");
      }
      const rb = page.getByLabel(rxOf("Received by")).first();
      for (const b of await page.locator("main button[aria-expanded]").all()) { if (await rb.isVisible().catch(() => false)) break; await b.click().catch(() => {}); await sleep(400); }
      await rb.waitFor({ state: "visible", timeout: 8000 }); await rb.fill("Wanjiku Test"); L("received by Wanjiku Test");
      const cv = page.locator("canvas").first(); await cv.scrollIntoViewIfNeeded(); const bb = await cv.boundingBox();   // sw/tr and mobile push the pad below the fold: strokes off-screen leave Confirm disabled
      if (!bb) throw new Error("no signature canvas");
      await page.mouse.move(bb.x + 30, bb.y + 40); await page.mouse.down(); await page.mouse.move(bb.x + 140, bb.y + 90, { steps: 8 }); await page.mouse.move(bb.x + 220, bb.y + 50, { steps: 8 }); await page.mouse.up(); L("draw the signature");
      const w = await write("click Confirm delivery", () => page.getByRole("button", { name: rxOf("Confirm delivery") }).click(), /\/trip-orders\/.*\/deliver$/);
      await readback("/api/v1/field/trips", ["DELIVERED"]); return out(true, "");
    }
    if (sid === "act:van_stock") {   // the seller sees the stock a supervisor loaded (seed g34_van_stock), cannot load more herself (supervisor-only), and sells from it at the POS
      const V = "/api/v1/van-sales";
      const vr = await page.request.get(API + V + "/vans");
      if (vr.status() === 403) return { status: "BLOCKED", why: ["owner decision: this link-only seller holds no sales/field/logistics right, so the /van-sales module guard (route_guard.py, asserted by test_m52_s01_t006_authz_db and test_m48_s01_t024_field_persona) answers 403 to GET /van-sales/vans although the Field app links to the van POS. The flow below is scripted and runs once the persona holds a sales right (e.g. staff perms sales.create) or the guard exempts the van driver; stock is already seeded (g34_van_stock)."], clicks };
      const vans = await vr.json();
      const van = (Array.isArray(vans) ? vans : []).find((v) => /field_van_seller/.test(v.van_code)) || (Array.isArray(vans) ? vans[0] : null);
      if (!van) throw new Error(`no van visible to the seller (GET vans answered ${JSON.stringify(vans).slice(0, 160)})`);
      const stock = async () => { const r = await page.request.get(API + `${V}/vans/${van.id}/stock`); if (r.status() !== 200) throw new Error(`GET stock answered ${r.status()}`); return await r.json(); };
      const qty = (rows) => rows.reduce((a, x) => a + Number(x.quantity), 0);
      const rows0 = await stock(); const before = qty(rows0); if (!(before > 0)) throw new Error("no stock loaded on the van (seed step g34_van_stock)");
      await page.goto(BASE + "/dashboard/van-sales/stock", { waitUntil: "domcontentloaded" }); await settle(page); L("open /dashboard/van-sales/stock");
      await page.locator("main select").first().selectOption(van.id); L("select the van");
      const shown = await page.locator("main tbody tr", { hasText: String(Number(rows0[0].quantity)) }).first().waitFor({ timeout: 15000 }).then(() => true, () => false);   // the table fills after the van's stock query answers
      if (!shown) throw new Error(`the stock table does not show the loaded quantity (${rows0[0].quantity}); table: ${(await page.locator("main").innerText()).slice(0, 300)}`);
      L(`stock table shows the loaded stock (${before} units)`);
      // loading stock is for supervisors and logistics managers: the seller's attempt is refused by the server
      await page.getByRole("button", { name: rxOf("+ Load Stock") }).click(); L("click + Load Stock");
      await page.getByRole("button", { name: rxOf("+ Add Item") }).click();
      const inputs = page.locator("main input:visible"); await inputs.nth(0).fill(rows0[0].item_id); await inputs.nth(2).fill("1");
      const lw = page.waitForResponse((r) => /\/stock\/load$/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }).catch(() => null);
      await page.getByRole("button", { name: rxOf("Confirm Load") }).click(); L("click Confirm Load as the seller");
      const lr = await lw; if (!lr || lr.status() !== 403) throw new Error(`a seller's stock load answered ${lr ? lr.status() : "nothing"}, expected 403`);
      L("server refused the load with 403 (supervisor only)");
      if (qty(await stock()) !== before) throw new Error("the refused load changed the van stock");
      // POS sale
      await page.goto(BASE + `/dashboard/van-sales/pos?van_id=${van.id}`, { waitUntil: "domcontentloaded" }); await settle(page); L("open the Mobile POS for the van");
      const pick = async (name, term) => { const cb = page.getByRole("combobox", { name: rxOf(name) }).first(); await cb.click(); await cb.fill(term); await page.locator("[role=option]:not([aria-disabled=true])").first().waitFor({ timeout: 12000 }).catch(() => { throw new Error(`no ${name} found for "${term}"`); }); await page.locator("[role=option]:not([aria-disabled=true])").first().click(); L(`pick the ${name} "${term}"`); };
      await pick("Customer", "M52-SHOP");
      await page.getByRole("button", { name: rxOf("+ Add Item") }).click();
      await pick("Product", "M52-DS-750");
      const nums = page.locator("main input[type=number]"); await nums.nth(0).fill("1"); await nums.nth(1).fill("280"); L("quantity 1 at price 280");
      const sale = await write("click Confirm Sale", () => page.getByRole("button", { name: rxOf("Confirm Sale") }).click(), /\/vans\/[^/]+\/transactions$/);
      const pay = await write("click Collect", () => page.getByRole("button", { name: rxOf("Collect KES {total_amount}") }).click(), /\/transactions\/[^/]+\/payments$/);
      const after = qty(await stock()); L(`backend readback stock ${before} -> ${after}`);
      await readback(`${V}/vans/${van.id}/transactions`, [sale.body.txn_no, sale.body.id]);
      return out(!!sale.body.txn_no && after === before - 1 && pay.status === 201, `sale ${sale.body.txn_no}: stock ${before} -> ${after}, payment ${pay.status}`);
    }
  } catch (e) { return { status: "FAIL", why: [String(e.message).slice(0, 300)], clicks }; }
  return null;
}

// ---------------------------------------------------------------- field / ess shell rows
async function fieldRow(page, spec, r, ctx) {
  const m = /\|ext:(field|ess):(.*)$/.exec(r.id); if (!m) return null;
  const [, realm, sid] = m; const caps = new Set(extDefs[ctx.pid]?.caps || []); const t0 = Date.now();
  if (r.expect === "DENY" && r.route && sid.startsWith("deny:")) return await checkDeny(page, ctx.pid, r, r.route, null);
  if (realm === "ess" && r.expect === "ALLOW" && r.type === "route") return await checkAllow(page, ctx.pid, r, r.route, ctx, { sweep: true });
  if (realm === "ess" && r.expect === "ALLOW" && (sid === "act:apply_leave" || sid === "act:submit_request")) {
    const loc = ctx.locale; const name = (k) => new RegExp("^" + tr(loc, k).replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "$", "i"); const tag = "M52 walk " + Date.now().toString(36);
    const fail = (w) => ({ status: "FAIL", why: [w], ms: Date.now() - t0 });
    try {
      if (sid === "act:apply_leave") {
        await page.goto(BASE + "/dashboard/ess/leave", { waitUntil: "domcontentloaded" }); await settle(page);
        await page.getByRole("button", { name: name("+ Apply Leave") }).click();
        const form = page.locator("main .glow-card").filter({ has: page.getByText(tr(loc, "Apply for Leave")) });
        const sel = form.locator("select"); for (let i = 0; i < 20 && (await sel.locator("option").count()) < 2; i++) await sleep(500); if ((await sel.locator("option").count()) < 2) return { status: "BLOCKED", why: ["no leave type visible (seed)"], ms: Date.now() - t0 };
        await sel.selectOption({ index: 1 });
        const d = new Date(Date.now() + (30 + Math.floor(Math.random() * 3000)) * 864e5); let iso = ""; let resp = null;
        // a random weekday can be a public holiday ("no working days" 422): move to the next weekday and submit again, at most 4 times
        for (let attempt = 0; attempt < 5; attempt++) {
          while (d.getDay() === 0 || d.getDay() === 6) d.setDate(d.getDate() + 1); iso = d.toISOString().slice(0, 10);
          await form.locator("input[type=date]").nth(0).fill(iso); await form.locator("input[type=date]").nth(1).fill(iso); await form.locator("textarea").fill(tag);
          [resp] = await Promise.all([page.waitForResponse((x) => /\/ess-self\/leave$/.test(x.url()) && x.request().method() === "POST", { timeout: 20000 }).catch(() => null),
            form.getByRole("button", { name: name("Submit Request") }).click()]);
          if (!resp || resp.status() !== 422 || !/no working days/i.test(await resp.text())) break;
          d.setDate(d.getDate() + 1);
        }
        if (!resp) return fail(`no POST /ess-self/leave after Submit (leave type ${await sel.inputValue()}, dates ${iso})`);
        if (resp.status() >= 400) return fail(`POST /ess-self/leave answered ${resp.status()}: ${(await resp.text()).slice(0, 300)}`);
        const ok = page.getByText(tr(loc, "Leave request submitted")); await ok.first().waitFor({ timeout: 20000 }).catch(() => null);
        if (!(await ok.count())) return fail("saved, but no confirmation shown");
        return await page.locator("tbody tr").filter({ hasText: iso }).count() ? { status: "PASS", why: [], ms: Date.now() - t0 } : fail("submitted but the row is not in the history");
      }
      await page.goto(BASE + "/dashboard/ess/requests", { waitUntil: "domcontentloaded" }); await settle(page);
      await page.getByRole("button", { name: name("+ New Request") }).click();
      const form = page.locator("main .glow-card").first();
      await form.locator("input").first().fill(tag); await form.locator("textarea").fill("Synthetic POVU request from the persona walk");
      await form.getByRole("button", { name: name("Submit Request") }).click();
      const ok = page.getByText(tr(loc, "Request submitted")); await ok.first().waitFor({ timeout: 15000 }).catch(() => null);
      if (!(await ok.count())) return fail("not submitted: " + ((await page.locator("[role=alert]").allInnerTexts().catch(() => [])).join(" | ") || "no message").slice(0, 160));
      return (await page.getByText(tag).count()) ? { status: "PASS", why: [], ms: Date.now() - t0 } : fail("submitted but the row is not listed");
    } catch (e) { return fail("exception: " + String(e.message).slice(0, 160)); }
  }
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
    if (r.expect === "ALLOW" && ["act:check_in", "act:take_order", "act:collect_at_stop", "act:record_collection", "act:mpesa_stk", "act:start_trip", "act:pod", "act:van_stock"].includes(sid)) {
      if (sid === "act:start_trip") {   // test-only: the driver app lists trips of yesterday and today; put the seeded M52-TRIP-* fixtures back to planned, dated today
        try { execFileSync("python", [path.join(ROOT, "backend", "scripts", "m52_reset_driver_trip.py")], { env: process.env, encoding: "utf8", timeout: 30000 }); } catch (e) { return { status: "BLOCKED", why: ["driver trip fixture failed: " + String(e.message).slice(0, 150)], ms: Date.now() - t0 }; }
      }
      const fa = await fieldAct(page, sid, ctx); if (fa) return { ...fa, ms: Date.now() - t0 };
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
    if (r.expect === "DENY" && ["act:record_collection", "act:mpesa_stk", "act:start_trip", "act:pod"].includes(sid)) {
      await page.goto(BASE + "/dashboard/field", { waitUntil: "domcontentloaded" }); await settle(page);
      const n = await page.locator("main nav[aria-label] button").count();
      return { status: n <= order.length ? "PASS" : "FAIL", why: [`the ${sid === "act:record_collection" ? "collect" : sid === "act:mpesa_stk" ? "route and collect" : "trips"} tab is absent (${n} tabs, ${order.length} expected), so its actions are unreachable`], ms: Date.now() - t0 };
    }
    if (r.expect === "DENY" && sid === "act:van_stock") {   // van load/sell is the van-sales POS: opened directly it must redirect or show the denial
      const url = "/dashboard/van-sales/pos";
      await page.goto(BASE + url, { waitUntil: "domcontentloaded" }); await settle(page);
      const d = await decided(page);   // the old path redirects to Sales > Van Sales, which must itself refuse this persona
      const ok = /\/login/.test(page.url()) || d.denied || isBlank(d.txt);
      return { status: ok ? "PASS" : "FAIL", why: [ok ? `van-sales POS (now ${new URL(page.url()).pathname}) shows the access denial` : `van-sales POS rendered for a DENY row at ${page.url()}: ` + d.txt.slice(0, 120)], ms: Date.now() - t0 };
    }
    if (sid === "act:mpesa_stk" || sid === "act:van_stock" || sid === "act:start_trip" || sid === "act:pod" || sid === "act:record_collection")
      return { status: "BLOCKED", why: ["a DENY row here is asserted by the tab being absent (above); nothing to submit"], ms: 0 };
  }
  return null;
}

// ---------------------------------------------------------------- public personas
/** /portal (known web identity) and /kb/members (members-only reader): both need a signed-in portal account. Anonymous: the page asks to sign in and shows no
 *  member data. Signed in as the seeded shop owner (on the seeded members access list): /portal opens, /kb/members lists and reads the seeded article. */
async function memberVisit(browser, route, locale, vpName, t0) {
  const ARTICLE = "M52 POVU shop members guide";
  const owner = Object.values(extDefs).find((d) => d.key === "portal_customer_owner");
  if (!owner) return { status: "BLOCKED", why: ["no portal_customer_owner persona to sign in with"], ms: 0 };
  const fresh = async () => {
    const c = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
    await c.addInitScript((l) => { try { localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
    return c;
  };
  const why = []; let status = "PASS";
  const ca = await fresh(); const pa = await ca.newPage();
  try {
    await pa.goto(BASE + route, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(pa);
    for (let i = 0; i < 25 && !(await pa.locator("input[type=password], a[href='/portal/login']").count()); i++) await sleep(400);
    const body = await pa.evaluate(() => document.body.innerText || "");
    if (!(await pa.locator("input[type=password], a[href='/portal/login']").count())) { status = "FAIL"; why.push("anonymous visit shows no sign-in"); }
    if (body.includes(ARTICLE)) { status = "FAIL"; why.push("anonymous visit shows member data"); }
  } catch (e) { status = "FAIL"; why.push("anonymous: " + String(e.message).slice(0, 120)); }
  await ca.close();
  const cb = await fresh(); const pb = await cb.newPage();
  try {
    const lg = await login(pb, { kind: "portal", email: owner.email });
    if (!lg.ok) { await cb.close(); return { status: "BLOCKED", why: ["portal sign-in failed: " + lg.note], ms: Date.now() - t0 }; }
    if (route === "/portal") {
      const res = await checkAllow(pb, "pub", { id: `pub:${route}` }, route, { sweepEnabled: false }, { sweep: false });
      if (res.status !== "PASS") { status = "FAIL"; why.push(...res.why); }
      if (/\/portal\/login/.test(pb.url())) { status = "FAIL"; why.push("signed-in shop user was sent to the sign-in page"); }
    } else {
      await pb.goto(BASE + route, { waitUntil: "domcontentloaded", timeout: 60000 }); await settle(pb);
      const art = pb.getByRole("button", { name: ARTICLE });
      await art.waitFor({ timeout: 20000 }).catch(() => {});
      if (!(await art.count())) { status = "FAIL"; why.push("the member on the access list does not see the members-only article"); }
      else { await art.click(); await pb.getByRole("heading", { name: ARTICLE }).waitFor({ timeout: 10000 }).catch(() => {}); if (!(await pb.locator("article").count())) { status = "FAIL"; why.push("the member could not open the article"); } }
    }
  } catch (e) { status = "FAIL"; why.push("signed in: " + String(e.message).slice(0, 120)); }
  await cb.close();
  return { status, why: status === "PASS" ? ["anonymous visit asks to sign in and shows no member data; the signed-in portal account on the access list sees the page"] : why, ms: Date.now() - t0 };
}

async function publicRow(browser, r, locale, vpName) {
  const m = /\|pub:(.*)$/.exec(r.id); if (!m) return null; const t0 = Date.now();
  let route = m[1].replace(/\s*\(.*\)\s*$/, "");
  if (r.expect === "ALLOW" && (route === "/portal" || route === "/kb/members")) return await memberVisit(browser, route, locale, vpName, t0);
  const c = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
  await c.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
  const page = await c.newPage(); let res;
  try {
    if (/\[[^\]]+\]/.test(route)) { const t = TOKENS[route.replace(/\/\[\[?\.\.\.[^\]]+\]\]?/, "")] || TOKENS[route] || FIXED_TOKENS[route]; if (!t) { await c.close(); return { status: "BLOCKED", why: [`no synthetic token/slug for ${route} (seeded: /kb, /nps, /survey, /forms, /book, /site; not seeded: document/quote links, deal plans, payment links, pack QR codes, business cards, landing pages)`], ms: 0 }; } route = t; }
    if (r.expect === "ALLOW") res = await checkAllow(page, "pub", r, route, { sweepEnabled: false }, { sweep: false });
    else {
      route = route.replace(/<[^>]+>/g, "m52-no-such-token");
      const col = await collect(page, { allow: [/^(400|404|410|422) /, /^console /] }); let status = "PASS"; const why = [];   // an unknown token IS refused with a 4xx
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
    if (key === "addin_user" && sid === "route:authorize") {   // consent page: Allow -> the one-time code is shown (Gmail flow), never put in a URL
      const rnd = (n) => Array.from({ length: n }, () => "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"[Math.floor(Math.random() * 64)]).join("");
      await page.goto(`${BASE}/addin/authorize?host=gmail&challenge=${rnd(43)}&state=${rnd(12)}`, { waitUntil: "domcontentloaded" }); await settle(page);
      const allow = page.getByRole("button", { name: /^(Allow|Ruhusu|İzin ver)$/i });
      await allow.waitFor({ timeout: 15000 }).catch(() => null); if (!(await allow.count())) return out(false, "no Allow button (not signed in?)");
      await allow.click(); const code = page.locator("[data-testid=addin-code]"); await code.waitFor({ timeout: 15000 }).catch(() => null);
      return out(((await code.textContent().catch(() => "")) || "").trim().length > 10, "no add-in code shown after Allow");
    }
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
    const list = await (await call("GET", "/api/v1/users/?limit=50&search=m52_field_rep_foot", {})).json().catch(() => []);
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

  if (key === "till_cashier") {
    if (sid === "route:pos") return await checkAllow(page, ctx.pid, r, "/dashboard/pos", ctx, { sweep: true });
    if (sid === "act:open_session" || sid === "act:sell_and_close") {   // leaves the till closed so reruns work
      const loc = ctx.locale, name = (k) => new RegExp("^" + tr(loc, k).replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "$", "i");
      const btn = (k) => page.getByRole("button", { name: name(k) });
      const open = async () => {
        await page.goto(BASE + "/dashboard/pos", { waitUntil: "domcontentloaded" }); await settle(page);
        for (let i = 0; i < 20 && !(await page.locator("main").getByText(/OPEN|NO OPEN SESSION|WAZI|AÇIK/i).count()); i++) await sleep(500);
        if (await btn("Close Register").count()) throw new Error("a register is already open (rerun after closing it)");
        await btn("Open Register").first().click(); await sleep(400);
        const dlg = page.locator("div.fixed").filter({ has: page.getByText(tr(loc, "Register ID")) });
        await dlg.locator("input").nth(0).fill("M52-" + Date.now().toString(36).toUpperCase()); await dlg.locator("input").nth(1).fill("500");
        await dlg.getByRole("button", { name: name("Open") }).click();
        await page.getByText(tr(loc, "— OPEN").trim()).first().waitFor({ timeout: 15000 });
      };
      const close = async () => {
        await btn("Close Register").first().click(); await sleep(400);
        const dlg = page.locator("div.fixed").filter({ has: page.getByText(tr(loc, "Actual Cash in Drawer (KES)")) });
        await dlg.locator("input").first().fill("500"); await dlg.getByRole("button", { name: name("Close Register") }).click();
        await page.getByText(tr(loc, "NO OPEN SESSION")).first().waitFor({ timeout: 15000 });
      };
      try {
        await open();
        if (sid === "act:open_session") { await close(); return out(true, ""); }
        await page.locator("main button:not([disabled])").filter({ has: page.locator(".font-mono") }).first().click();   // a product tile (sku in mono)
        await btn("Pay Now").click(); await sleep(400);
        const dlg = page.locator("div.fixed").filter({ has: page.getByText(tr(loc, "Amount Due")) });
        await dlg.getByRole("button", { name: /cash|pesa taslimu|nakit/i }).first().click().catch(() => {});
        await dlg.getByRole("button", { name: name("Complete Sale") }).click();
        await page.getByText(tr(loc, "complete")).first().waitFor({ timeout: 15000 });
        await close(); return out(true, "");
      } catch (e) { await close().catch(() => {}); return out(false, String(e.message).slice(0, 200)); }
    }
    if (sid === "deny:finance") return await checkDeny(page, ctx.pid, r, "/dashboard/finance", null);
  }
  return null;
}

async function tokenSession(browser, holder) {
  if (holder.page) return holder.page;
  const c = await browser.newContext({ viewport: VP.desktop }); const p = await c.newPage(); p.setDefaultTimeout(20000);
  const lg = await login(p, { kind: "staff", username: "m52_api_client_pat" });
  if (!lg.ok) throw new Error("token session login failed: " + lg.note);
  holder.page = p; holder.ctx = c; return p;
}

// ---------------------------------------------------------------- one job = persona x locale x viewport
async function runJob(browser, pid, locale, vpName, results) {
  const spec = loginSpec(pid);
  const persona = matrix.personas[pid];
  const cellKey = `${vpName}.${locale}`;
  const store = results;
  const GLOBAL_OK = ["global:login", "global:home", "global:menu", "global:two_factor", "global:locale_switch", "global:logout_session", "global:offline", "global:notifications", "global:global_search", "global:change_password"];
  let wantRows = persona.rows.filter((r) => r.expect !== "NOT_APPLICABLE").filter((r) => !SCREEN || SCREEN.split(",").some((x) => r.id.includes(x)))
    .filter((r) => !r.id.includes("|global:") || GLOBAL_OK.some((g) => r.id.endsWith(g)));
  const order = (r) => (r.id.endsWith("global:logout_session") || r.id.endsWith("act:sign_out") ? 3 : r.id.endsWith("global:change_password") ? 2.5 : r.id.endsWith("global:locale_switch") ? 2 : r.id.endsWith("global:offline") ? 1 : 0);
  wantRows = wantRows.map((r, i) => [r, i]).sort((a, b) => order(a[0]) - order(b[0]) || a[1] - b[1]).map((x) => x[0]);
  const todo = wantRows.filter((r) => { const prev = store.cells[`${r.id}|${cellKey}`]; if (flag("force") || !prev) return true; if (flag("retry") && prev.status !== "PASS" && prev.status !== "ACTION_VISIBLE_ONLY") return true; if (flag("retry-visible") && prev.status === "ACTION_VISIBLE_ONLY") return true; return false; });
  const rows = LIMIT ? todo.slice(0, LIMIT) : todo;
  if (!rows.length) return { pid, locale, vpName, ran: 0 };
  const stats = {};
  const bump = (s) => { stats[s] = (stats[s] || 0) + 1; };
  const save = (r, res, extra = {}) => { store.cells[`${r.id}|${cellKey}`] = { status: res.status, reason: res.why?.join(" | ") || "", ms: res.ms, code_sha: CODE0.sha, ...(CODE0.tree_dirty ? { tree_dirty: true } : {}), ...(res.tolerated?.length ? { tolerated: res.tolerated.slice(0, 5) } : {}), ...(res.whitelisted?.length ? { whitelisted_4xx: res.whitelisted.slice(0, 5) } : {}), ...(res.clicks ? { click_log: res.clicks } : {}), ...extra }; bump(res.status); };
  let ctx = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile", deviceScaleFactor: 1, permissions: ["geolocation"], geolocation: { latitude: -1.286389, longitude: 36.817223 } });
  await ctx.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); } catch (e) {} try { localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
  let page = await ctx.newPage(); page.setDefaultTimeout(20000);
  let lg = await login(page, spec);
  if (!lg.ok) { await sleep(3000); lg = await login(page, spec); }
  if (!lg.ok) {
    for (const r of rows) { if (/\|pub:/.test(r.id)) continue; save(r, { status: "BLOCKED", why: ["login failed: " + lg.note] }); }
    saveResults(pid, store); await ctx.close(); return { pid, locale, vpName, ran: rows.length, ...stats, loginFailed: lg.note };
  }
  let n = 0; const tok = {};   // lazily opened session of the token-minting persona (m52_api_client_pat) for mcp_client
  for (const r of rows) {
    let cx = null, res = null, shot = null; const rid = r.id.split("|").slice(1).join("|");
    if (spec.kind === "none" && !/\|pub:/.test(r.id)) { save(r, { status: "BLOCKED", why: ["no login: this persona has none (its link or session is created by the flow it describes)"], ms: 0 }); continue; }
    for (let attempt = 0; attempt < 2; attempt++) {
    cx = { pid, locale, vp: vpName, sweepEnabled: !flag("no-sweep") && r.expect === "ALLOW", sweepInfo: null };
    res = null; shot = null;
    if (rid.startsWith("nav:documents#esign::") && r.expect === "ALLOW") {   // test-only: the seeded open envelope first in the provider list (the walk's e-signature flow pushes it off)
      try { execFileSync("python", [path.join(ROOT, "backend", "scripts", "m52_fixture_esign_open.py")], { env: process.env, encoding: "utf8", timeout: 30000 }); } catch (e) { res = { status: "BLOCKED", why: ["e-signature fixture failed: " + String(e.message).slice(0, 150)], ms: 0 }; }
    }
    if (!res) try {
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
      else if (rid === "global:notifications") res = spec.kind === "staff" ? await notificationsRow(page, ENV, vpName, locale) : { status: "BLOCKED", why: ["staff shell only"], ms: 0 };
      else if (rid === "global:global_search") res = spec.kind === "staff" ? await globalSearchRow(page, ENV, persona, matrix, locale) : { status: "BLOCKED", why: ["staff shell only"], ms: 0 };
      else if (rid === "global:change_password") res = spec.kind === "staff" ? await changePasswordRow(page, ENV) : { status: "BLOCKED", why: ["staff shell only"], ms: 0 };
      else if (/\|pub:/.test(r.id)) res = await publicRow(browser, r, locale, vpName);
      else if (/\|special:/.test(r.id)) res = await tokenRow(extDefs[pid]?.key === "mcp_client" ? await tokenSession(browser, tok) : page, spec, r, cx);
      else if (/\|ext:(field|ess):/.test(r.id)) res = await fieldRow(page, spec, r, cx);
      else if (spec.kind === "portal" || spec.kind === "supplier") res = await partnerRow(page, spec, r, cx);
      else if (r.id.includes("::") && (r.type === "action" || r.type === "action_denied")) {
        let { url } = rowUrl(pid, r);
        if (url && url.includes("[")) {   // a detail page: open a real record (resolved from its list, or seeded in _ids.json), never the literal "[id]" (that renders "not found", where absence proves nothing)
          const pat = url.split("?")[0]; const id = IDS[pat] || (r.expect === "ALLOW" ? await resolveId(page, pat) : null);
          url = id ? url.replace(/\[[^/\]]+\]/, id) : null;
          if (!url) res = { status: "BLOCKED", why: ["no record of this detail page to open (none in its list for an ALLOW persona yet, and none seeded)"], ms: 0 };
        }
        if (!res) res = url ? await actionRow(page, pid, r, url, locale, vpName) : { status: "BLOCKED", why: ["no url"], ms: 0 };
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
        if (res && !flag("no-shots") && r.expect === "ALLOW" && res.status !== "BLOCKED" && (!SHOT_CELLS.length || SHOT_CELLS.includes(`${locale}-${vpName}`))) {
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
  await ctx.close().catch(() => {}); if (tok.ctx) await tok.ctx.close().catch(() => {});
  return { pid, locale, vpName, ran: n, ...stats };
}

// ---------------------------------------------------------------- public flows (run with --flows): real pages and endpoints, synthetic data, local mode

/** Newest message to `email` in the local Mailpit (M52_MAILPIT, its HTTP side, as in m52-actions.mjs), or null. Test stack only: mail never leaves the machine. */
const MAILPIT = (process.env.M52_MAILPIT || "http://127.0.0.1:48025").replace(/\/$/, "");
async function mailpitNewest(email) {
  try {
    const r = await fetch(`${MAILPIT}/api/v1/search?limit=1&query=${encodeURIComponent(`to:"${email}"`)}`);
    return ((await r.json()).messages || [])[0] || null;
  } catch { return null; }
}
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
    out[key] = { status, note: res.note || "", ms: Date.now() - t0, code_sha: CODE0.sha, tree_dirty: CODE0.tree_dirty };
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
    const mid = T("media:public"); if (!mid) return { status: "BLOCKED", note: "no media fixture" };
    const m = await page.request.post(`${API}/api/v1/public/media-files/member/${mid}`);
    if (m.status() !== 200) return { ok: false, note: `member url answered ${m.status()}` };
    const tok = (await m.json()).url.split("/media-files/")[1];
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
  // ---- closure item 6: the token links the owner listed (signature, payment, document viewer, one-to-one video) ----
  await flow("quote_link_sign", async (page) => {
    // one quote per locale x viewport (a signed quote cannot be signed again); the code only goes to an address on file for the customer
    const u = T(`/d/[token]#${locale}.${vpName}`) || T("/d/[token]"); if (!u) return { status: "BLOCKED", note: "no quote link fixture (re-run seed_personas.py; fixture quote_link)" };
    await page.goto(BASE + u, { waitUntil: "load" }); await settle(page);
    const email = T("quote_signer_email") || `signer-${rand(6)}@example.com`;
    const named = page.locator("input[aria-label]:not([type=email]):not([inputmode=numeric])").first();
    await named.waitFor({ timeout: 15000 }).catch(() => {});   // the first /d page of a run loads its quote late
    if (!(await named.count())) return { ok: false, note: "no signer name field on the quote page (is the quote offered for signature?)" };
    await named.fill("Wanjiku Test"); await page.locator("input[type=email]").first().fill(email);
    const send = page.locator("[inputmode=numeric]").first().locator("xpath=preceding::button[1]");
    const mailpitBefore = await mailpitNewest(email);
    const [codeResp] = await Promise.all([page.waitForResponse((r) => /signer-code/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), send.click()]);
    if (codeResp.status() !== 200 && codeResp.status() !== 202) return { ok: false, note: `send code answered ${codeResp.status()}` };
    let code = "";
    try { code = execFileSync("python", [path.join(ROOT, "backend", "scripts", "m52_outbox_code.py"), email], { env: process.env, encoding: "utf8", timeout: 30000 }).trim(); } catch { /* no mail */ }
    if (!/^\d{6}$/.test(code) && process.env.M52_BACKEND_LOG) {   // dev delivery mode logs the code instead of mailing it
      await sleep(800);
      const marker = `[DEV SIGNER CODE] To=${email} code=`.toLowerCase();
      const log = fs.readFileSync(process.env.M52_BACKEND_LOG, "utf8"), at = log.toLowerCase().lastIndexOf(marker);
      if (at >= 0) code = log.slice(at + marker.length, at + marker.length + 6);
    }
    for (let i = 0; i < 20 && !/^\d{6}$/.test(code); i++) {   // SMTP mode: the code is mailed to the local Mailpit
      await sleep(500);
      const m = await mailpitNewest(email);
      if (m && m.ID !== mailpitBefore?.ID) code = (/\b(\d{6})\b/.exec(m.Snippet || "") || [])[1] || "";
    }
    if (!/^\d{6}$/.test(code)) return { status: "BLOCKED", note: "the signer code is not in the local visitor outbox, the backend log (M52_BACKEND_LOG) or the local Mailpit (M52_MAILPIT)" };
    await page.locator("[inputmode=numeric]").first().fill(code); await page.locator("input[type=checkbox]").first().check();
    const [dec] = await Promise.all([page.waitForResponse((r) => /\/decision$/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), page.locator("button.bg-emerald-600").first().click()]);
    await page.reload({ waitUntil: "load" }); await settle(page);
    const body = await page.evaluate(() => document.body.innerText);
    return { ok: dec.status() === 200 && /accepted|signed|kubaliwa|kabul/i.test(body), note: `decision ${dec.status()}; page after reload: ${body.slice(0, 80).replace(/\s+/g, " ")}` };
  });
  await flow("docs_viewer", async (page) => {
    const u = T("/docs/[token]"); if (!u) return { status: "BLOCKED", note: "no document link fixture (quote_link)" };
    const [view] = await Promise.all([page.waitForResponse((r) => /\/view$/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }).catch(() => null), page.goto(BASE + u, { waitUntil: "load" })]); await settle(page);
    const body = await page.evaluate(() => document.body.innerText);
    return { ok: body.trim().length > 20 && !!view && view.status() < 300, note: `view recorded ${view ? view.status() : "no request"}; text ${body.slice(0, 60).replace(/\s+/g, " ")}` };
  });
  await flow("pay_link_mpesa", async (page) => {
    const u = T(`/pay/[token]#${locale}.${vpName}`) || T("/pay/[token]"); if (!u) return { status: "BLOCKED", note: "no payment-link fixture (fixture payment_link)" };
    await page.goto(BASE + u, { waitUntil: "load" }); await settle(page);
    const phone = page.locator("[inputmode=tel]").first(); if (!(await phone.count())) return { ok: false, note: "no phone field: " + (await page.evaluate(() => document.body.innerText)).slice(0, 80) };
    await phone.fill("0700123456");
    const amt = page.locator("[inputmode=decimal]").first();   // partial payment: a pending attempt reserves its amount, so six runs share one invoice
    if (await amt.count()) await amt.fill("100");
    const [resp] = await Promise.all([page.waitForResponse((r) => /\/mpesa$/.test(r.url()) && r.request().method() === "POST", { timeout: 20000 }), page.locator("button.bg-green-600").first().click()]);
    await sleep(500);
    const msg = await page.locator("[role=status]").first().innerText().catch(() => "");
    return { ok: resp.status() === 200 && msg.length > 3, note: `M-Pesa request ${resp.status()}; message "${msg.slice(0, 80)}"` };
  });
  await flow("video_message_view", async (page) => {
    const u = T("/v/[token]"); if (!u) return { status: "BLOCKED", note: "no video link fixture (fixture video_message)" };
    const [meta] = await Promise.all([page.waitForResponse((r) => /\/public\/video\/[^/]+$/.test(r.url()) && r.request().method() === "GET", { timeout: 20000 }).catch(() => null), page.goto(BASE + u, { waitUntil: "load" })]); await settle(page);
    const body = await page.evaluate(() => document.body.innerText);
    const bad = await page.request.get(API + "/api/v1/public/video/m52-no-such-token");
    return { ok: !!meta && meta.status() === 200 && /POVU intro/.test(body) && [404, 410].includes(bad.status()), note: `metadata ${meta ? meta.status() : "none"}; unknown token ${bad.status()}; page "${body.slice(0, 50).replace(/\s+/g, " ")}"` };
  });
}

/** T047 closure items 1-2: join every applicable matrix cell with results/*.json. Prints the cells with no result and the result keys that no longer exist in the matrix; --prune deletes the orphans. */
function auditCoverage(prune) {
  let applicable = 0, covered = 0; const missing = {}, orphans = {}, status = {};
  for (const pid of Object.keys(matrix.personas)) {
    const res = loadResults(pid); const want = new Set();
    for (const row of matrix.personas[pid].rows) for (const k of Object.keys(row.cells)) { if (row.expect === "NOT_APPLICABLE" || row.cells[k] === "NOT_APPLICABLE") continue; want.add(`${row.id}|${k}`); }
    applicable += want.size;
    for (const k of want) {
      const c = res.cells[k];
      if (c) { covered++; status[c.status] = (status[c.status] || 0) + 1; } else { const g = k.split("|").slice(1, 2).join("").replace(/::.*$/, "").replace(/\[.*$/, ""); (missing[pid] ||= {})[g] = (missing[pid]?.[g] || 0) + 1; }
    }
    const orph = Object.keys(res.cells).filter((k) => !want.has(k));
    if (orph.length) { orphans[pid] = orph; if (prune) { for (const k of orph) delete res.cells[k]; saveResults(pid, res); } }
  }
  const nm = Object.values(missing).reduce((s, g) => s + Object.values(g).reduce((a, b) => a + b, 0), 0), no = Object.values(orphans).reduce((s, g) => s + g.length, 0);
  const out = { at: new Date().toISOString(), applicable_cells: applicable, with_result: covered, without_result: nm, orphan_result_keys: no, orphans_pruned: !!prune, status_of_covered: status, personas_with_missing: Object.keys(missing).length, missing_by_persona_and_screen: missing, orphan_keys: orphans };
  const dir = path.join(ROOT, "coordination", "milestones", "M52", "gate", "actions"); fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "COVERAGE_AUDIT.json"), JSON.stringify(out, null, 1));
  console.log(`applicable ${applicable}; with result ${covered}; WITHOUT result ${nm}; orphan result keys ${no}${prune ? " (deleted)" : ""}; statuses ${JSON.stringify(status)}`);
  console.log("closure target: without_result = 0, orphan_result_keys = 0");
}

async function main() {
  if (flag("audit")) { auditCoverage(flag("prune")); return; }
  if (flag("actions") || flag("a11y") || flag("layout")) {
    ENV.IDS = IDS; ENV.LOCALES = LOCALES; ENV.VIEWPORTS = VIEWPORTS; ENV.WORKERS = WORKERS;
    await runMode(flag("actions") ? "actions" : flag("a11y") ? "a11y" : "layout", ENV); return;
  }
  if (flag("flows")) {
    const b = await chromium.launch();
    for (const l of LOCALES) for (const v of VIEWPORTS) {
      // the public endpoints allow only a few submissions per IP and hour (working as designed): clear the throwaway Redis between runs
      if (process.env.M52_REDIS_CONTAINER) { try { execFileSync("docker", ["exec", process.env.M52_REDIS_CONTAINER, "redis-cli", "flushall"]); } catch { /* not available */ } }
      await runFlows(b, l, v);
    }
    await b.close(); return;
  }
  console.log(`code: ${CODE0.sha} tree_dirty=${CODE0.tree_dirty}${CODE0.tree_dirty ? " " + CODE0.dirty_paths.join(",") : ""}`);
  const ids = personaIds().sort((a, b) => (b === "S.owner") - (a === "S.owner"));   // the owner first: every DENY action row needs an ALLOW sighting of its label
  if (!ids.length) { console.error("no persona matches", FILTER); process.exit(2); }
  const browser = await chromium.launch();
  const jobs = [];
  const results = {};
  for (const pid of ids) results[pid] = loadResults(pid);
  for (const pid of ids) for (const l of LOCALES) for (const v of VIEWPORTS) jobs.push([pid, l, v]);
  const summary = [];
  let next = 0;
  const lock = {}; // one results object per persona, jobs of the same persona share it (single JS thread, so no races)
  // jobs of one external login never overlap: a portal/supplier password change signs its other sessions out (pwf fingerprint),
  // and field/POS cells consume shared state (the next planned trip, the one till register)
  const busy = new Set();
  const loginKey = (pid) => { if (pid.startsWith("S.")) return null; const s = loginSpec(pid); return s.email || s.username || null; };
  async function worker() {
    while (next < jobs.length) {
      const i = jobs.findIndex((j, n) => n >= next && !busy.has(loginKey(j[0])));
      if (i < 0) { await sleep(500); continue; }
      [jobs[next], jobs[i]] = [jobs[i], jobs[next]];
      const [pid, l, v] = jobs[next++];
      const key = loginKey(pid); if (key) busy.add(key);
      try {
        const r = await runJob(browser, pid, l, v, results[pid], lock);
        summary.push(r); console.log(JSON.stringify(r));
      } finally { if (key) busy.delete(key); }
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
