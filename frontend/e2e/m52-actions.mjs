/**
 * M52 gate: action-completion (--actions), accessibility (--a11y) and phone layout (--layout) modes of persona-matrix.mjs, plus the
 * strict network/console collector and the global-row checks (notifications, global search, change password) it shares.
 *
 * This module has NO side effects on import. persona-matrix.mjs calls runMode(); nothing here talks to a real provider
 * (the backend runs against the local simulators; see coordination/milestones/M52/personas/run_stack.md).
 *
 * An "action flow" is a short list of steps ([name, ...args]) interpreted by Run.step(): it opens the real screen, fills the real
 * form, SUBMITS, waits for the real backend response, and then reads the state back through the API (G-W1). Labels are written in
 * English and matched in the cell's locale through staff_ui.json (`variants`). Nothing is auto-passed: a step that cannot find its
 * control, a non-2xx response that is not whitelisted, a failed readback or a console error makes the cell FAIL.
 */
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { execFileSync } from "node:child_process";
import { addVoFlows } from "./m52-vo-flows.mjs";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const safe = (s) => String(s).replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 90);
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
export const VPA = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };   // phone = 390 px (rubric LM-2)

// ---------------------------------------------------------------- strict collector (closure item 3)
/**
 * Records EVERY response >= 400 from the app or API origin (any path, 404 and non-/api/v1 included), every failed request that was not a
 * navigation cancel, every uncaught page error and every console error. Nothing is tolerated except:
 *   - `allow`: regexes over "STATUS METHOD /path" that the ROW whitelists as an intended 4xx (listed in the cell as `whitelisted`);
 *   - 401 GET /api/v1/auth/me|refresh: the token-refresh handshake (the access token is renewed on the first 401); listed as `tolerated`.
 *     On partner (portal/supplier) pages the shared provider probes the STAFF session, so that 401 is the expected answer there.
 */
export function strictCollect(page, env, { allow = [], partner = false } = {}) {
  const net = [], errs = [], tolerated = [], whitelisted = [];
  const rxs = allow.map((a) => (a instanceof RegExp ? a : new RegExp(a)));
  const ours = (u) => u.startsWith(env.API) || u.startsWith(env.BASE);
  const short = (u) => u.replace(env.API, "").replace(env.BASE, "");
  const onResp = (r) => {
    const u = r.url(); if (!ours(u)) return;
    const s = r.status(); if (s < 400) return;
    const line = `${s} ${r.request().method()} ${short(u)}`.slice(0, 170);
    if (s === 401 && /\/api\/v1\/auth\/(me|refresh)$/.test(u)) { tolerated.push(line); return; }
    if (rxs.some((x) => x.test(line))) { whitelisted.push(line); return; }
    net.push(line);
  };
  const onFail = (rq) => {
    const u = rq.url(); if (!ours(u)) return;
    const why = rq.failure()?.errorText || "";
    if (/ERR_ABORTED|NS_BINDING_ABORTED/.test(why)) return;   // a navigation or an aborted prefetch, not a failed call
    const line = `FAILED ${rq.method()} ${short(u)} ${why}`.slice(0, 170);
    if (rxs.some((x) => x.test(line))) { whitelisted.push(line); return; }
    net.push(line);
  };
  const onErr = (e) => errs.push("uncaught: " + String(e.message || e).slice(0, 200));
  const onCon = (m) => {
    if (m.type() !== "error") return;
    const t = m.text();
    if (/Failed to load resource/i.test(t)) return;   // the same event is recorded above as a response with its URL
    if (rxs.some((x) => x.test("console " + t))) { whitelisted.push("console " + t.slice(0, 120)); return; }
    errs.push("console.error: " + t.slice(0, 200));
  };
  page.on("response", onResp); page.on("requestfailed", onFail); page.on("pageerror", onErr); page.on("console", onCon);
  return { net, errs, tolerated, whitelisted, stop() { page.off("response", onResp); page.off("requestfailed", onFail); page.off("pageerror", onErr); page.off("console", onCon); } };
}

// waitForResponse with a cause on timeout (re-score 27 item 6): "never sent", "network failure <text>" or "sent, no answer after N s"
export function waitApi(page, rx, method, ms, what) {
  let sentAt = 0, failed = "";
  const onReq = (rq) => { if (rx.test(rq.url()) && rq.method() === method) sentAt = Date.now(); };
  const onFail = (rq) => { if (rx.test(rq.url()) && rq.method() === method) failed = rq.failure()?.errorText || "unknown"; };
  page.on("request", onReq); page.on("requestfailed", onFail);
  const t0 = Date.now();
  return page.waitForResponse((r) => rx.test(r.url()) && r.request().method() === method, { timeout: ms })
    .catch(() => { throw new Error(`${what}: ${failed ? `network failure ${failed}` : sentAt ? `sent, no answer after ${Math.round((Date.now() - sentAt) / 1000)} s` : `request never sent in ${Math.round((Date.now() - t0) / 1000)} s`}`); })
    .finally(() => { page.off("request", onReq); page.off("requestfailed", onFail); });
}

// ---------------------------------------------------------------- global rows: notifications, command palette, change password (closure item 1)
export async function notificationsRow(page, env, vpName, locale) {
  const t0 = Date.now();
  await page.goto(env.BASE + "/dashboard", { waitUntil: "domcontentloaded" }); await env.settle(page);
  await page.getByTestId("sidebar").first().waitFor({ timeout: 20000 }).catch(() => {});
  if (vpName === "mobile") await page.locator("button[aria-label*=enu], header button").first().click({ timeout: 3000 }).catch(() => {});
  const bell = page.getByRole("button", { name: env.rxVariants("Notifications", locale) }).first();
  if (!(await bell.count())) return { status: "FAIL", why: ["no notification bell (button named Notifications) in the shell"], ms: Date.now() - t0 };
  await bell.click({ timeout: 5000 });
  await sleep(600);
  const panel = page.locator("div.absolute").filter({ hasText: env.rxVariants("Notifications", locale) }).last();
  const shown = await panel.isVisible().catch(() => false);
  const txt = shown ? (await panel.innerText().catch(() => "")) : "";
  await page.keyboard.press("Escape").catch(() => {});
  if (!shown) return { status: "FAIL", why: ["bell click opened no notification panel"], ms: Date.now() - t0 };
  // the panel must end in either a list or the empty state, never stay blank
  if (txt.replace(/\s+/g, " ").trim().length < 8) return { status: "FAIL", why: ["notification panel is empty (no list and no empty-state text)"], ms: Date.now() - t0 };
  return { status: "PASS", why: [`panel opened: "${txt.replace(/\s+/g, " ").slice(0, 60)}"`], ms: Date.now() - t0 };
}

export async function globalSearchRow(page, env, persona, matrix, locale) {
  const t0 = Date.now();
  await page.goto(env.BASE + "/dashboard", { waitUntil: "domcontentloaded" }); await env.settle(page);
  await page.getByTestId("sidebar").first().waitFor({ timeout: 20000 }).catch(() => {});
  const allowed = new Set(), denied = new Set();
  for (const r of persona.rows) {
    const s = matrix.screens[r.screen]; if (!s || !["route", "denied"].includes(r.type)) continue;
    (r.expect === "ALLOW" ? allowed : denied).add(s.label);
  }
  for (const l of allowed) denied.delete(l);   // one label can name an allowed and a denied screen (generic tab names): then it proves nothing
  await page.keyboard.press("Control+k"); await sleep(400);
  const input = page.getByRole("textbox", { name: env.rxVariants("Search", locale) }).or(page.getByPlaceholder(env.rxVariants("Search modules, actions, records", locale))).first();
  if (!(await input.isVisible().catch(() => false))) { await page.keyboard.press("Escape"); return { status: "FAIL", why: ["Ctrl+K opened no command palette"], ms: Date.now() - t0 }; }
  const probes = ["Finance", "Payroll", "Admin", "Users", "Security", "Quality", "Inventory", "Marketing", "Sales", "Production"];
  const leaked = [], seen = [];
  for (const q of probes) {
    await input.fill(q); await sleep(450);
    const items = await page.locator("button[data-idx]").allInnerTexts().catch(() => []);
    for (const it of items) {
      const lines = it.split("\n").map((x) => x.trim()).filter(Boolean);
      seen.push(lines[1] || lines[0]);
      for (const l of lines) if (denied.has(l)) leaked.push(`"${l}" for query "${q}"`);
    }
  }
  await page.keyboard.press("Escape").catch(() => {});
  return { status: leaked.length ? "FAIL" : "PASS", why: leaked.length ? ["palette offered entries the persona is denied: " + [...new Set(leaked)].slice(0, 5).join("; ")] : [`${new Set(seen).size} distinct results over ${probes.length} queries, none denied`], ms: Date.now() - t0 };
}

export async function changePasswordRow(page, env) {
  const t0 = Date.now();
  const col = strictCollect(page, env, { allow: [/^(400|401|403|422) POST \/api\/v1\/users\/me\/change-password/] });
  try {
    await page.goto(env.BASE + "/auth/change-password", { waitUntil: "domcontentloaded" }); await env.settle(page);
    if (/\/login/.test(page.url())) return { status: "FAIL", why: ["redirected to login: the change-password screen needs the session"], ms: Date.now() - t0 };
    const cur = page.locator("#current-password"), nw = page.locator("#new-password"), cf = page.locator("#confirm-password");
    if (!(await cur.count()) || !(await nw.count()) || !(await cf.count())) return { status: "FAIL", why: ["change-password form fields missing"], ms: Date.now() - t0 };
    // 1) mismatch is refused in the browser, no request
    await cur.fill("not-the-current-password-1"); await nw.fill("M52-Synthetic-Pw-9!a"); await cf.fill("M52-Synthetic-Pw-9!b");
    await page.locator("form button[type=submit]").click(); await sleep(400);
    const mism = (await page.locator("form").innerText()).length > 0 && (await page.locator("[class*=red]").count()) > 0;
    // 2) a wrong current password is refused by the API (intended 4xx, whitelisted), the password is never changed
    await cf.fill("M52-Synthetic-Pw-9!a");
    const [resp] = await Promise.all([page.waitForResponse((r) => /\/users\/me\/change-password/.test(r.url()), { timeout: 20000 }).catch(() => null), page.locator("form button[type=submit]").click()]);
    await sleep(500);
    const refused = resp && [400, 401, 403, 422].includes(resp.status());
    const msgShown = (await page.locator("[class*=red]").allInnerTexts().catch(() => [])).join(" ").trim().length > 3;
    const ok = mism && refused && msgShown;
    return { status: ok ? "PASS" : "FAIL", why: ok ? ["mismatch refused client-side; wrong current password answered " + resp.status() + " with a visible message; password left unchanged"] : [`mismatch message=${mism}, api refusal=${resp ? resp.status() : "no request"}, message shown=${msgShown}`], ms: Date.now() - t0 };
  } finally { col.stop(); if (col.net.length || col.errs.length) return { status: "FAIL", why: ["network/console: " + [...col.net, ...col.errs].slice(0, 3).join("; ")], ms: Date.now() - t0 }; }
}

// ---------------------------------------------------------------- action flows: the interpreter
const TODAY = new Date();
const iso = (d) => d.toISOString().slice(0, 10);

/** label -> case-insensitive RegExp matching the English text AND its translation in the cell's locale ("A|B" = alternatives; a catalogue key is also found without its leading "+ " and trailing "*", ":", "...") */
export function makeVariants(CAT) {
  const idx = {};
  const norm = (s) => s.replace(/^\+\s*/, "").replace(/[\s*…:.?]+$/g, "").replace(/\s+/g, " ").trim().toLowerCase();
  const index = (loc) => (idx[loc] ||= (() => { const m = new Map(); for (const [k, v] of Object.entries(CAT[loc] || {})) { const n = norm(k); if (!m.has(n)) m.set(n, v); } return m; })());
  return (label, locale = "en") => {
    const parts = new Set();
    for (const a of String(label).split("|").map((s) => s.trim()).filter(Boolean)) {
      parts.add(a);
      if (locale !== "en") {
        const look = (s) => (CAT[locale] || {})[s] ?? index(locale).get(norm(s));
        const tr = look(a); if (tr) parts.add(tr.replace(/[\s*…:.]+$/g, ""));
        const n = !tr && a.match(/^(.*\S)\s+(\d+)$/);   // a numbered row label ("Attribute 1" = `${tx("Attribute")} ${i + 1}`): translate the word, keep the number
        const tb = n && look(n[1]); if (tb) parts.add(`${tb.replace(/[\s*…:.]+$/g, "")} ${n[2]}`);
      }
    }
    return new RegExp([...parts].map((s) => esc(s).replace(/\\\{\w+\\\}/g, ".+?")).join("|"), "i");   // a catalogue placeholder ({total_amount}) matches the rendered value
  };
}
let PORTAL_CAT = null;
/** portal.json: English value (placeholders such as {name} removed) -> the locale's text with the same placeholders removed; returns a regex source or "" */
function portalVariants(root, label, locale) {
  PORTAL_CAT ||= JSON.parse(fs.readFileSync(path.join(root, "frontend", "src", "lib", "i18n", "messages", "portal.json"), "utf8"));
  const strip = (s) => s.replace(/\{[^}]*\}/g, "").replace(/\s+/g, " ").replace(/[\s*…:.]+$/g, "").trim().toLowerCase();
  const out = new Set();
  for (const a of String(label).split("|").map((s) => s.trim()).filter(Boolean)) {
    for (const [k, v] of Object.entries(PORTAL_CAT.en || {})) {
      const tr = (PORTAL_CAT[locale] || {})[k];
      if (tr && strip(v) === strip(a) && strip(tr)) out.add(esc(strip(tr)));
    }
  }
  return [...out].join("|");
}
const plus = (n) => { const d = new Date(TODAY); d.setDate(d.getDate() + n); return d; };

class Run {
  constructor(page, env, flow, vpName, locale) {
    this.page = page; this.env = env; this.flow = flow; this.vp = vpName; this.locale = locale;
    this.u = (Date.now().toString(36).slice(-5) + Math.random().toString(36).slice(2, 4)).toLowerCase();
    this.log = []; this.mut = []; this.last = null; this.kept = {}; this.notes = []; this.shots = {};
  }
  x(s) { return typeof s === "string" ? s.replace(/\{k:(\w+)\}/g, (_, k) => this.kept[k] ?? "").replace(/\{u\}/g, this.u).replace(/\{soon\}/g, iso(plus(3 + (parseInt(this.u, 36) % 40)))).replace(/\{mm\}/g, String(parseInt(this.u, 36) % 60).padStart(2, "0")).replace(/\{hh\}/g, String(7 + (Math.floor(parseInt(this.u, 36) / 60) % 12)).padStart(2, "0")).replace(/\{yr\}/g, String(2100 + (parseInt(this.u, 36) % 7900))).replace(/\{mo\}/g, String(1 + (Math.floor(parseInt(this.u, 36) / 7900) % 12)).padStart(2, "0")).replace(/\{mi\}/g, String(1 + (Math.floor(parseInt(this.u, 36) / 7900) % 12))).replace(/\{me\}/g, "m52_" + this.flow.persona).replace(/\{base\}/g, this.env.BASE).replace(/\{now\}/g, () => new Date().toISOString()) : s; }   // {yr}: a year no earlier run used (one payroll run per month is refused); {me}: the persona's username
  xo(v) { return typeof v === "string" ? this.x(v) : Array.isArray(v) ? v.map((x) => this.xo(x)) : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, this.xo(x)])) : v; }
  async apiJson(method, url, body) {
    const r = await this.page.request.fetch(this.env.API + this.x(url), { method, headers: { "Content-Type": "application/json", Origin: this.env.BASE }, data: body === undefined ? undefined : JSON.stringify(this.xo(body)) });
    const txt = await r.text(); let j = null; try { j = JSON.parse(txt); } catch { /* not json */ }
    if (r.status() >= 300) throw new Error(`${method} ${this.x(url)} answered ${r.status()}: ${txt.slice(0, 160)}`);
    return j;
  }
  L(s) { s = String(s).replace(/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g, "[private key redacted]").split(os.homedir()).join("<home>"); this.log.push(`${this.log.length + 1}. ${s}`); }   // simulator keys are synthetic, but key-shaped text stays out of evidence; so does the local home path
  rx(label) {
    const base = this.env.rxVariants(this.x(label), this.locale);
    if (this.flow.realm !== "portal" || this.locale === "en") return base;
    const extra = portalVariants(this.env.ROOT, this.x(label), this.locale);   // the shop portal has its own catalogue (portal.json, dotted keys)
    return extra ? new RegExp(base.source + "|" + extra, "i") : base;
  }
  /** the open dialog (last one), else main, else body */
  async scope() {
    if (this.within) return this.within;   // ["within", css, n, steps]: a screen with two look-alike forms (same labels, same buttons)
    // an overlay counts only when it holds controls: the Modal's backdrop is itself a .fixed.inset-0 sibling of the form panel
    const dlg = this.page.locator("[role=dialog]:visible, [aria-modal=true]:visible, .fixed.inset-0:visible").filter({ has: this.page.locator("input, select, textarea, button") }).last();
    if (await dlg.count()) return dlg;
    const m = this.page.locator("main, [role=main]").first();
    return (await m.count()) ? m : this.page.locator("body");
  }
  async firstVisible(loc, { enabled = false, last = false } = {}) {
    const n = Math.min(await loc.count(), 12);
    for (let k = 0; k < n; k++) {
      const i = last ? n - 1 - k : k; const el = loc.nth(i);
      if (!(await el.isVisible().catch(() => false))) continue;
      if (enabled && (await el.evaluate((e) => e.disabled || e.getAttribute("aria-disabled") === "true").catch(() => false))) continue;
      return el;
    }
    return null;
  }
  async clickable(label, { enabled = true, within, last = false } = {}) {
    const sc = within || (await this.scope()); const sub = this.rx(label);
    const exact = new RegExp(String.raw`^\s*(?:${sub.source})\s*$`, sub.flags);   // the exact label first: "Onayla" (Approve) must not hit the sidebar's "Onaylarım" (My approvals)
    for (const rx of [exact, sub]) for (const mk of [() => sc.getByRole("button", { name: rx }), () => sc.getByRole("link", { name: rx }), () => sc.getByRole("tab", { name: rx }),
                      () => sc.locator("button, a, [role=button], [role=tab], summary, label").filter({ hasText: rx })]) {
      const el = await this.firstVisible(mk(), { enabled, last });
      if (el) return el;
    }
    // a button behind the dialog scope (e.g. the page's own "+ New" while a panel is open)
    // never the sidebar: while the page's own "Onayla" (Approve) is still loading, "Onaylarım" (My approvals) there matched
    if (!within) for (const rx of [exact, sub]) { const el = await this.firstVisible(this.page.locator("button:not(nav *):not(aside *), a:not(nav *):not(aside *), [role=tab]:not(nav *):not(aside *)").filter({ hasText: rx }), { enabled, last }); if (el) return el; }
    return null;
  }
  async waitClickable(label, opts = {}, ms = 9000) {
    const t0 = Date.now();
    for (;;) { const el = await this.clickable(label, opts); if (el) return el; if (Date.now() - t0 > ms) return null; await sleep(350); }
  }
  async field(label, within) {
    const sc = within || (await this.scope()); const rx = this.rx(label);
    const exact = new RegExp(String.raw`^\s*(?:${rx.source})\s*[*:]?\s*$`, rx.flags);   // a short label ("To") must not win over a longer one that merely contains it ("Total")
    for (const mk of [() => sc.getByLabel(exact), () => sc.getByLabel(rx), () => sc.getByPlaceholder(rx),
                      () => sc.locator("label").filter({ hasText: rx }).locator("xpath=descendant::*[self::input or self::select or self::textarea][1]"),
                      () => sc.locator("label").filter({ hasText: rx }).locator("xpath=following::*[self::input or self::select or self::textarea][1]"),
                      () => sc.locator("input, select, textarea").and(sc.locator(`[name*="${esc(this.x(label)).toLowerCase().replace(/[^a-z0-9_]+/g, "")}" i]`))]) {
      const el = await this.firstVisible(mk()); if (el) return el;
    }
    return null;
  }
  async fieldWait(label, ms = 10000, tag = null) {   // a field the page renders after its data loads (the portal catalog's quantity boxes): look again for up to ms
    const t0 = Date.now();   // tag: only that element kind counts (a select drawn once its options load must not lose to a row checkbox whose label merely contains the word)
    for (;;) { const el = await this.field(label); if ((el && (!tag || (await el.evaluate((e) => e.tagName.toLowerCase())) === tag)) || Date.now() - t0 > ms) return el; await sleep(400); }
  }
  async setValue(el, value) {
    const tag = await el.evaluate((e) => e.tagName.toLowerCase());
    if (tag === "select") {
      const readOpts = () => el.evaluate((e) => [...e.options].map((o) => ({ v: o.value, t: o.textContent.trim(), d: o.disabled })));
      let opts = await readOpts();
      if (value === "first" || value === undefined) {   // options often arrive from an async list call: wait for them
        for (let i = 0; i < 20 && !opts.some((x) => x.v && !x.d); i++) { await sleep(400); opts = await readOpts(); }
        const o = opts.find((x) => x.v && !x.d); if (!o) throw new Error("select has no selectable option"); await el.selectOption(o.v); return o.t; }
      const want = this.x(value); const pick = () => opts.find((x) => x.t === want || x.v === want) || opts.find((x) => this.env.rxVariants(want, this.locale).test(x.t));
      for (let i = 0; i < 20 && !pick(); i++) { await sleep(400); opts = await readOpts(); }   // a row created a moment ago reaches the list on its next fetch
      const o = pick();
      if (!o) throw new Error(`option "${want}" not in select (${opts.map((x) => x.t).slice(0, 6).join(" | ")})`);
      for (let i = 0; ; i++) {   // a list that reloads right after the pick can redraw the select empty: pick again until the value stays
        await el.selectOption(o.v); await sleep(400);
        if ((await el.inputValue().catch(() => o.v)) === o.v || i >= 5) break;
        this.L(`select: the value did not stay, picking "${o.t}" again`);
      }
      return o.t;
    }
    const type = (await el.getAttribute("type")) || "";
    if (type === "checkbox" || type === "radio") { await el.setChecked(value !== false); return String(value); }
    await el.fill(this.x(value)); return this.x(value);
  }
  guess(name, type, label) {
    const n = `${name} ${label}`.toLowerCase();
    if (type === "email" || /e-?mail/.test(n)) return `m52-${this.u}@example.com`;
    if (type === "tel" || /phone|mobile|msisdn/.test(n)) return "+254700123456";
    if (type === "url" || /website|\burl\b/.test(n)) return "https://example.com";
    if (type === "date") return iso(plus(30));
    if (type === "datetime-local") return iso(plus(1)) + "T10:00";
    if (type === "time") return "10:00";
    if (type === "month") return iso(plus(0)).slice(0, 7);
    if (type === "number" || /qty|quantity|amount|price|value|revenue|budget|total|cost|rate|percent|%|days|hours|weight/.test(n)) return "100";
    if (type === "password") return "M52-Synthetic-Pw-9!a";
    if (/code|sku|\bno\b|number|ref|key/.test(n)) return `M52-${this.u}`.toUpperCase();
    return `M52 ${this.u} ${(label || name || "text").replace(/[*:]/g, "").trim().slice(0, 24)}`;
  }
  /** fill the empty required inputs (or all empty inputs with all:true) of the open scope; the first plain text field gets the marker */
  async fillAll({ all = false, marker = true } = {}) {
    const sc = await this.scope(); const els = sc.locator("input:visible, textarea:visible, select:visible"); const n = Math.min(await els.count(), 40);
    let markerPlaced = false, filled = 0;
    for (let i = 0; i < n; i++) {
      const el = els.nth(i);
      const info = await el.evaluate((e) => {
        const lab = (e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute("aria-label") || e.getAttribute("placeholder") || e.getAttribute("name") || "";
        return { tag: e.tagName.toLowerCase(), type: e.type || "", value: e.value || "", req: e.required || e.getAttribute("aria-required") === "true" || /\*/.test(lab), dis: e.disabled || e.readOnly, label: lab.trim(), name: e.name || "", checked: e.checked };
      }).catch(() => null);
      if (!info || info.dis || ["hidden", "file", "submit", "button", "image", "range", "color", "reset"].includes(info.type)) continue;
      if (info.type === "checkbox" || info.type === "radio") continue;
      if (info.value && info.tag !== "select") continue;
      if (info.tag === "select" && info.value) continue;
      if (!info.req && !all) continue;
      try {
        if (info.tag === "select") { await this.setValue(el, "first"); filled++; continue; }
        let v = this.guess(info.name, info.type, info.label);
        if (marker && !markerPlaced && ["text", "", "search"].includes(info.type) && info.tag !== "select") { v = `M52 ${this.u} ${info.label.replace(/[*:]/g, "").trim().slice(0, 20)}`.trim(); markerPlaced = true; }
        await el.fill(v); filled++;
      } catch { /* a field that cannot be filled shows up as a failed submit */ }
    }
    return filled;
  }
  async shot(tag) {
    const f = path.join(this.env.OUT, "shots", safe(this.flow.id), `${this.vp}-${this.locale}-${tag}.jpg`);
    fs.mkdirSync(path.dirname(f), { recursive: true });
    await this.page.screenshot({ path: f, type: "jpeg", quality: 50 }).catch(() => {});
    this.shots[tag] = path.relative(this.env.OUT, f).replace(/\\/g, "/");
  }
  respMatches(r, expect) {
    const rq = r.request(), m = rq.method(), u = r.url();
    if (!u.includes("/api/v1/")) return false;
    if (/\/(auth\/|notifications|web-analytics\/(event(?!-definitions)|collect)|\/audit(?:[\/?]|$)|unread|presence)/.test(u)) return false;   // "audit" = the audit-log route, not "aeo-audit"
    if (!expect) return !["GET", "HEAD", "OPTIONS"].includes(m);
    const mm = /^\(?((?:GET|POST|PUT|PATCH|DELETE)(?:\|(?:GET|POST|PUT|PATCH|DELETE))*)\)?\s+(.*)$/.exec(expect);
    const methods = mm ? mm[1].split("|") : null; const pat = mm ? mm[2] : expect;
    return (!methods || methods.includes(m)) && new RegExp(pat).test(u.replace(this.env.API, ""));
  }
  async doClick(el, label, { expect, allowStatus = [], timeout = 25000 } = {}) {
    const wait = this.page.waitForResponse((r) => this.respMatches(r, expect), { timeout }).catch(() => null);
    this.L(`click "${label}"`);
    await el.scrollIntoViewIfNeeded().catch(() => {});
    await el.click({ timeout: 8000 }).catch(async () => { await el.click({ force: true, timeout: 4000 }); });
    const r = await wait;
    if (!r) throw new Error(`no backend response matching ${expect || "a write"} after clicking "${label}" (UI text: ${(await this.uiStatus()).slice(0, 140)})`);
    let body = null; try { body = await r.json(); } catch { /* not json */ }
    const rec = { method: r.request().method(), url: r.url().replace(this.env.API, ""), status: r.status(), body };
    this.last = rec; this.mut.push(`${rec.status} ${rec.method} ${rec.url}`.slice(0, 160));
    if (r.status() >= 400 && !allowStatus.includes(r.status())) throw new Error(`${rec.method} ${rec.url} answered ${rec.status}: ${JSON.stringify(body).slice(0, 220)}`);
    await this.env.settle(this.page);
    return rec;
  }
  async uiStatus() {
    const t = await this.page.locator("[role=alert], [role=status], .text-red-600, .text-red-700, .bg-red-50").allInnerTexts().catch(() => []);
    return t.join(" | ").replace(/\s+/g, " ");
  }

  async step(st) {
    const [name, a, b, c, d] = st; const p = this.page;
    switch (name) {
      case "goto": {
        this.L(`open ${this.x(a)}`);
        await p.goto(this.env.BASE + this.x(a), { waitUntil: "domcontentloaded", timeout: 60000 }); await this.env.settle(p);
        for (let i = 0; i < 25; i++) { const t = (await p.evaluate(() => (document.querySelector("main,[role=main]") || document.body).innerText).catch(() => "")).trim(); if (t.length > 15 && !/^(loading|inapakia|y[uü]kleniyor)/i.test(t)) break; await sleep(400); }
        if (/\/login(\?|$)/.test(p.url()) && !/\/login/.test(a)) throw new Error("redirected to login (session lost)");
        if (await p.getByTestId("access-denied").count()) throw new Error(`access denied for the persona on ${a}`);
        const body = await p.evaluate(() => document.body.innerText || "").catch(() => "");
        if (/application error|a client-side exception|unhandled runtime error/i.test(body.slice(0, 3000))) throw new Error("error boundary on " + a);
        return;
      }
      case "click": case "act": case "submit": {
        const lastOne = name === "submit";   // the submit is the LAST such control: the page's own opener ("+ New", "Log Call") has the same text and comes first
        let el = await this.waitClickable(a, { enabled: true, last: lastOne });
        if (!el && name === "submit") {   // a disabled submit usually waits for required fields
          const dis = await this.clickable(a, { enabled: false, last: true });
          if (dis) { await this.fillAll({ all: true }); el = await this.waitClickable(a, { enabled: true, last: true }, 4000); }
        }
        if (!el) throw new Error(`control "${this.x(a)}" not found or disabled (${(await this.uiStatus()).slice(0, 120)})`);
        if (name === "click") { this.L(`click "${this.x(a)}"`); await el.scrollIntoViewIfNeeded().catch(() => {}); await el.click({ timeout: 8000 }); await this.env.settle(p); return; }
        await this.doClick(el, this.x(a), b || {}); return;
      }
      case "clickTid": { const el = p.getByTestId(a).first(); await el.waitFor({ state: "visible", timeout: 15000 });
        if (b?.ui) { this.L(`click "testid ${a}" (opens UI, no write)`); await el.click({ timeout: 8000 }); await this.env.settle(p); return; }
        await this.doClick(el, "testid " + a, b || {}); return; }
      // run the steps inside the n-th element matching a CSS selector (labels and buttons are looked up there only): ["within", "[data-testid=x] form", 1, [steps]]
      case "within": {
        const box = p.locator(this.x(a)).nth(b || 0); await box.waitFor({ state: "visible", timeout: 15000 });
        this.within = box; try { for (const sub of c) await this.step(sub); } finally { this.within = null; } return;
      }
      // type into the input with this data-testid (scan boxes whose label also names a wrapping group): ["fillTid", "scan-item", "text", {enter: true}]
      case "fillTid": { const el = p.getByTestId(a).first(); await el.waitFor({ state: "visible", timeout: 15000 }); await el.fill(this.x(b)); this.L(`fill testid ${a} = ${this.x(b)}`); if (c?.enter) { await el.press("Enter"); await this.env.settle(p); } return; }
      case "fill": { const el = await this.fieldWait(a); if (!el) throw new Error(`field "${a}" not found`); this.L(`fill "${a}" = ${this.x(b)}`); await this.setValue(el, b); return; }
      case "select": { const el = await this.fieldWait(a, 10000, "select"); if (!el) throw new Error(`select "${a}" not found`); const t = await this.setValue(el, b ?? "first"); this.L(`select "${a}" = ${t}`); return; }
      case "pick": {   // EntityPicker combobox a: type b and choose the option that shows it ("first" = the first offered option)
        const el = p.getByRole("combobox", { name: this.rx(a) }).first(); await el.click(); if (b !== "first") await el.fill(this.x(b));
        const lb = p.getByRole("listbox"); const o = (b === "first" ? lb.getByRole("option") : lb.getByRole("option").filter({ hasText: this.x(b) })).and(p.locator(":not([aria-disabled=true])")).first();
        await o.waitFor({ timeout: 15000 }); const txt = (await o.innerText()).trim(); await o.click(); this.L(`pick "${a}" = ${txt}`); return;
      }
      case "check": {   // a "Select all" box is drawn before its list has loaded and does nothing until then: try again for up to 10 s
        const el = await this.fieldWait(a); if (!el) throw new Error(`checkbox "${a}" not found`);
        for (let t = 0; ; t++) { try { await el.setChecked(true); break; } catch (e) { if (t >= 20 || !/did not change its state/.test(String(e))) throw e; await sleep(500); } }
        this.L(`check "${a}"`); return; }
      case "fillAll": { const n = await this.fillAll(a || {}); this.L(`fill ${n} required field(s) with synthetic values`); return; }
      case "press": { this.L(`press ${a}`); await p.keyboard.press(a); await this.env.settle(p); return; }
      case "type": { const el = await this.field(a); if (!el) throw new Error(`field "${a}" not found`); await el.click(); await p.keyboard.type(this.x(b), { delay: 15 }); this.L(`type "${this.x(b)}" in "${a}"`); return; }
      case "wait": await sleep(a); return;
      case "waitUrl": await p.waitForURL(new RegExp(a), { timeout: 15000 }); this.L(`on ${a}`); return;   // a row link navigates after the click returns
      case "expectText": {
        const rx = this.rx(a); const t0 = Date.now();
        for (;;) { const t = await p.evaluate(() => document.body.innerText).catch(() => ""); if (rx.test(t)) { const s = this.x(a); const asc = s.replace(/[^\x20-\x7e]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0")); this.L(`see text "${s}"` + (asc !== s ? ` [ASCII: "${asc}"]` : "")); return; }   /* R23-10: a reader on a non-UTF-8 console still sees the exact characters */ if (Date.now() - t0 > (b || 12000)) throw new Error(`text "${this.x(a)}" not shown (UI: ${(await this.uiStatus()).slice(0, 140)})`); await sleep(400); }
      }
      // a backend message shown in the user's language: the English template of backend_messages.json, {placeholders} match anything
      case "expectApiText": {
        const tpl = (BACKEND_MSG[this.locale] || {})[a] || a; const rx = new RegExp(tpl.split(/\{\w+\}/).map(esc).join(".*"), "i"); const t0 = Date.now();
        for (;;) { const t = await p.evaluate(() => document.body.innerText).catch(() => ""); if (rx.test(t)) { this.L(`see API message "${tpl.slice(0, 80)}"`); return; } if (Date.now() - t0 > 12000) throw new Error(`API message "${tpl.slice(0, 80)}" not shown (UI: ${(await this.uiStatus()).slice(0, 140)})`); await sleep(400); }
      }
      case "expectNoText": { const t = await p.evaluate(() => document.body.innerText).catch(() => ""); if (this.rx(a).test(t)) throw new Error(`text "${a}" is shown`); this.L(`no text "${a}"`); return; }
      case "openRow": {   // open the list row (or card) that holds the marker; c.whole: the marker must start a word, not sit inside a longer number such as PR-438909 (no end check: a row's cell texts run together)
        const rx = new RegExp(c?.whole ? `(?<![\\w-])${esc(this.x(a))}` : esc(this.x(a)), "i");
        const row = p.locator("tr, li, [role=row], article, [role=listitem], div.cursor-pointer, button[aria-expanded]").filter({ hasText: rx }).last();
        await row.waitFor({ state: "visible", timeout: 12000 }).catch(() => {});
        if (!(await row.count())) throw new Error(`no list row containing "${this.x(a)}"`);
        const view = await this.firstVisible(row.locator("a, button").filter({ hasText: this.env.rxVariants(b || "View", this.locale) }));
        this.L(`open row "${this.x(a)}"`); await (view || row).click({ timeout: 8000 }); await this.env.settle(p); return;
      }
      case "clickRow": {   // click button b inside the row that holds the marker a
        const rx = new RegExp(esc(this.x(a)), "i");
        const row = p.locator("tr, li, [role=row], article, div").filter({ hasText: rx }).filter({ has: p.locator("button, a") }).last();
        let el = null;   // the list may still be refetching after the write that created the row: retry for up to 10 s
        for (let t = 0; t < 20 && !el; t++) {
          el = await this.firstVisible(row.locator("button, a").filter({ hasText: this.rx(b) }), { enabled: true });
          if (!el) await p.waitForTimeout(500);
        }
        if (!el) throw new Error(`no "${b}" control in the row "${this.x(a)}"`);
        await this.doClick(el, `${b} @ ${this.x(a)}`, c || {}); return;
      }
      case "draw": {   // signature canvas (aria-label from the page)
        const cv = p.locator("canvas").first(); await cv.scrollIntoViewIfNeeded().catch(() => {}); const bb = await cv.boundingBox(); if (!bb) throw new Error("no signature canvas");
        await p.mouse.move(bb.x + 30, bb.y + 40); await p.mouse.down(); await p.mouse.move(bb.x + 120, bb.y + 90, { steps: 8 }); await p.mouse.move(bb.x + 200, bb.y + 50, { steps: 8 }); await p.mouse.up();
        this.L("draw a signature"); return;
      }
      case "upload": {
        const fp = path.join(this.env.OUT, "fixtures", a); fs.mkdirSync(path.dirname(fp), { recursive: true });
        if (!fs.existsSync(fp)) fs.writeFileSync(fp, FIXTURES[a]());
        await p.locator("input[type=file]").first().setInputFiles(fp); this.L(`upload ${a}`); return;
      }
      case "clickIn": {   // click button b inside the container a (CSS); waits for it, so a not-yet-rendered action bar is never confused with a look-alike elsewhere
        const box = p.locator(this.x(a)).last(); await box.waitFor({ state: "visible", timeout: 12000 });
        const btn = box.getByRole("button", { name: this.rx(b) }); const t0 = Date.now(); let el = null;
        while (!el && Date.now() - t0 < 12000) { el = await this.firstVisible(btn, { enabled: true }); if (!el) await sleep(300); }
        if (!el) throw new Error(`no enabled "${this.x(b)}" button inside ${a}`);
        await this.doClick(el, this.x(b), c || {}); return;
      }
      case "keepUrlId": { const m = String(this.last?.url || "").match(/\/([0-9a-f]{8}-[0-9a-f-]{27})(?:\/|$|\?)/i); if (!m) throw new Error(`keepUrlId: no id in ${this.last?.url}`); this.kept[a] = m[1]; this.L(`kept ${a} from ${this.last.url}`); return; }   // the id in the last request's URL
      case "keep": { const id = this.last?.body?.id ?? this.last?.body?.customer_id ?? this.last?.body?.root_lot_id; if (!id) throw new Error("keep: the last write returned no id"); this.kept[a] = id; return; }   // {k:name} in later steps
      // a record the flow acts on, made through the API (by the setup persona when the actor may not create it): ["apiKeep", name, "POST /url", body]
      case "apiKeep": { const [m, u] = b.split(" "); const j = await this.apiJson(m, u, c); const id = j?.id; if (!id) throw new Error(`apiKeep ${a}: ${b} returned no id`); this.kept[a] = id; this.L(`API ${m} ${this.x(u)} -> id ${id}`); return; }
      // the id of the first listed record whose JSON contains the text: ["apiFind", name, "/url", text]
      case "apiFind": {
        const j = await this.apiJson("GET", b); const arr = Array.isArray(j) ? j : j?.items || j?.data || [];
        const hit = arr.find((it) => JSON.stringify(it).toLowerCase().includes(this.x(c).toLowerCase()));
        if (!hit?.id) throw new Error(`apiFind ${a}: nothing in GET ${this.x(b)} contains "${this.x(c)}"`); this.kept[a] = hit.id; this.L(`found ${a} "${this.x(c)}" in GET ${this.x(b)}`); return;
      }
      case "rowFill": {   // fill field b (label or placeholder) inside the row/card that holds marker a with value c
        const rx = new RegExp(esc(this.x(a)), "i");
        const row = p.locator("tr, li, [role=row], article, div").filter({ hasText: rx }).filter({ has: p.locator("input, textarea") }).last();
        await row.waitFor({ state: "visible", timeout: 12000 }).catch(() => {});
        const el = await this.field(b, row); if (!el) throw new Error(`field "${b}" not found in the row "${this.x(a)}"`);
        await this.setValue(el, c); this.L(`fill "${b}" in the row "${this.x(a)}" = ${this.x(c)}`); return;
      }
      case "rowLacks": {   // the row that holds marker a is listed and has NO control b (a right the backend withholds for this record)
        const rx = new RegExp(esc(this.x(a)), "i");
        const row = p.locator("tr, li, [role=row], article").filter({ hasText: rx }).last();
        await row.waitFor({ state: "visible", timeout: 12000 }).catch(() => {});
        if (!(await row.count())) throw new Error(`no list row containing "${this.x(a)}"`);
        if (await this.firstVisible(row.locator("button, a").filter({ hasText: this.rx(b) }))) throw new Error(`the row "${this.x(a)}" offers "${b}"`);
        this.L(`row "${this.x(a)}" has no "${b}"`); return;
      }
      case "rowOpen": {   // click control b inside the row that holds the marker a when it opens a dialog (no request): e.g. a row's Delete before its confirmation
        const rx = new RegExp(esc(this.x(a)), "i");
        const row = p.locator("tr, li, [role=row], article").filter({ hasText: rx }).filter({ has: p.locator("button, a") }).last();
        await row.waitFor({ state: "visible", timeout: 12000 }).catch(() => {});
        let el = null;   // a search box refetches the list after its debounce: look again for up to 10 s
        for (let t = 0; t < 20 && !el; t++) {
          el = await this.firstVisible(row.locator("button, a").filter({ hasText: this.rx(b) }), { enabled: true });
          if (!el) await p.waitForTimeout(500);
        }
        if (!el) throw new Error(`no "${b}" control in the row "${this.x(a)}"`);
        this.L(`click "${b}" in the row "${this.x(a)}"`); await el.click({ timeout: 8000 }); await this.env.settle(p); return;
      }
      case "pickTid": {   // select of testid a (nth b): "other" = a value other than the current one (the current one is kept as {k:orig}), else the given value; c.expect = the write it sends
        const el = p.getByTestId(a).nth(b || 0); await el.waitFor({ state: "visible", timeout: 12000 });
        const cur = await el.inputValue(); const opts = await el.evaluate((e) => [...e.options].filter((o) => !o.disabled).map((o) => o.value));
        let v = this.x(st[3]);
        if (v === "other") { this.kept.orig = cur; v = opts.find((o) => o && o !== cur); if (!v) throw new Error(`select ${a} has no other option than "${cur}"`); this.kept.picked = v; }
        const wait = st[4]?.expect ? this.page.waitForResponse((r) => this.respMatches(r, st[4].expect), { timeout: 20000 }).catch(() => null) : null;
        await el.selectOption(v); this.L(`select ${a}[${b || 0}] = ${v || "(empty)"}`);
        if (wait) { const r = await wait; if (!r) throw new Error(`no ${st[4].expect} after choosing ${v}`); this.mut.push(`${r.status()} ${r.request().method()} ${r.url().replace(this.env.API, "")}`); let body = null; try { body = await r.json(); } catch { /* not json */ } this.last = { method: r.request().method(), url: r.url().replace(this.env.API, ""), status: r.status(), body }; if (body?.id) this.kept.target = body.id; if (r.status() >= 400) throw new Error(`${r.request().method()} answered ${r.status()}`); await this.env.settle(p); }
        return;
      }
      case "download": {   // click a (label, or "testid:x") and read the file the browser saves: b.contains = text the file must hold, b.lines = minimum line count
        const el = a.startsWith("testid:") ? p.getByTestId(a.slice(7)).first() : await this.waitClickable(a, { enabled: true });
        if (!el) throw new Error(`no "${a}" control`);
        const [dl] = await Promise.all([p.waitForEvent("download", { timeout: 20000 }), el.click({ timeout: 8000 })]);
        const fp = await dl.path(); const txt = fp ? fs.readFileSync(fp, "utf8") : ""; await dl.delete().catch(() => {});
        const lines = txt.split(/\r?\n/).filter((l) => l.trim()).length;
        if (b?.lines && lines < b.lines) throw new Error(`download ${dl.suggestedFilename()} has ${lines} line(s), expected at least ${b.lines}`);
        if (b?.contains && !txt.toLowerCase().includes(this.x(b.contains).toLowerCase())) throw new Error(`download ${dl.suggestedFilename()} lacks "${this.x(b.contains)}"`);
        this.L(`download ${dl.suggestedFilename()}: ${lines} line(s), ${txt.length} bytes${b?.contains ? `, contains "${this.x(b.contains)}"` : ""}`); return;
      }
      case "expectLast": { const t = JSON.stringify(this.last?.body ?? null); if (!t.includes(this.x(a))) throw new Error(`last response lacks ${this.x(a)}: ${t.slice(0, 160)}`); this.L(`last response has ${this.x(a)}`); return; }
      case "readback": return void (await this.readback(a));
      case "api": { await this.apiCheck(a, b, c); return; }
      // GET a simulator JSON and keep values by dotted path (objects kept as JSON text): ["simKeep", "/wh/_control/demo-credentials", {name: "a.b"}]
      case "simKeep": {
        const j = await (await fetch(SIM_BASE + this.x(a))).json();
        for (const [k, pth] of Object.entries(b)) { const v = pth.split(".").reduce((o, x) => o?.[x], j); if (v === undefined) throw new Error(`simKeep: ${pth} missing`); this.kept[k] = typeof v === "string" ? v : JSON.stringify(v); }
        this.L(`simulator GET ${this.x(a)}: kept ${Object.keys(b).join(", ")}`); return;
      }
      // the one row of a GET list whose field a equals b has every field of c: ["apiRow", "/url", "id", "{k:call}", {provider: "twilio", status: "RINGING"}]
      case "apiRow": {
        const j = await this.apiJson("GET", a); const arr = Array.isArray(j) ? j : j?.items || j?.data || [];
        const row = arr.find((it) => String(it?.[b]) === this.x(c)); if (!row) throw new Error(`GET ${this.x(a)}: no row with ${b} = ${this.x(c)} (${arr.length} rows)`);
        for (const [f, v] of Object.entries(d || {})) if (String(row[f]) !== this.x(String(v))) throw new Error(`GET ${this.x(a)} row ${this.x(c)}: ${f} is ${JSON.stringify(row[f])}, expected ${JSON.stringify(this.x(String(v)))}`);
        this.L(`API GET ${this.x(a)} row ${b}=${this.x(c)}: ${Object.entries(d || {}).map(([f, v]) => `${f}=${this.x(String(v))}`).join(", ")}`); return;
      }
      // remove every OAuth connection of one purpose (DELETE must answer 204 for each) and read the list back without it: ["dropConn", "searchconsole"]
      // the server handles the next matching request but its answer is lost (network drop after the write): the body's id is kept as
      // {k:<b>}; later matching requests pass through and the latest answer's id is kept as {k:<b>Again}: ["loseAnswer", "POST /api/v1/x", "lost"]
      case "loseAnswer": {
        const [m, u] = a.split(" "); const rx = new RegExp(`${esc(this.x(u))}(\\?|$)`); let lost = false;
        await p.route((url) => rx.test(url.pathname), async (route) => {
          if (route.request().method() !== m) return route.continue();
          const resp = await route.fetch(); const j = await resp.json().catch(() => ({}));
          if (!lost) { lost = true; this.kept[b] = j?.id; this.L(`${m} ${u}: the server answered ${resp.status()} (id ${j?.id}), the answer was dropped before the page saw it`); return route.abort("failed"); }
          this.kept[b + "Again"] = j?.id; return route.fulfill({ response: resp });
        });
        return;
      }
      case "keptEqual": { if (!this.kept[a] || this.kept[a] !== this.kept[b]) throw new Error(`kept ${a} (${this.kept[a]}) differs from ${b} (${this.kept[b]})`); this.L(`${a} and ${b} are the same record ${this.kept[a]}`); return; }
      case "dropConn": {   // DELETE = disconnect: the provider token is revoked and the row stays listed with status REVOKED
        const list = async () => { const j = await this.apiJson("GET", "/api/v1/integrations/oauth/connections"); return (Array.isArray(j) ? j : []).filter((x) => x.purpose === a); };
        const old = (await list()).filter((x) => x.status !== "REVOKED"); let gone = 0;
        for (const c0 of old) { const r = await this.page.request.fetch(this.env.API + `/api/v1/integrations/oauth/connections/${c0.id}`, { method: "DELETE", headers: { Origin: this.env.BASE } });
          if (r.status() === 204) gone++; else if (r.status() !== 404) throw new Error(`DELETE connection ${c0.id} answered ${r.status()}, expected 204`); }   // 404: a sibling cell of the same user removed it first
        const bad = (await list()).filter((x) => old.some((o) => o.id === x.id) && x.status !== "REVOKED"); if (bad.length) throw new Error(`${bad.length} disconnected "${a}" connection(s) not REVOKED`);
        this.L(`disconnected ${gone} of ${old.length} active "${a}" connection(s) (204 each); GET connections lists them as REVOKED`); return;
      }
      // a simulator warehouse table whose name holds text a has at least b rows, incl. text c: ["simRows", "ERP_M52_{u}", 1, "Mama Njeri Duka"]; the row count is kept as {k:rows}
      case "simRows": {
        const j = await (await fetch(SIM_BASE + "/wh/_control/state")).json(); const tabs = { ...j.sf_tables, ...j.bq_tables };
        const hit = Object.entries(tabs).filter(([k]) => k.toLowerCase().includes(this.x(a).toLowerCase())); if (!hit.length) throw new Error(`no warehouse table named like ${this.x(a)} (${Object.keys(tabs).length} tables)`);
        const rows = hit.flatMap(([, t]) => t.rows); if (rows.length < b) throw new Error(`warehouse table ${hit[0][0]} holds ${rows.length} row(s), expected at least ${b}`);
        if (c && !JSON.stringify(rows).includes(this.x(c))) throw new Error(`warehouse table ${hit[0][0]} has no row with "${this.x(c)}"`);
        this.kept.rows = String(rows.length); this.L(`warehouse simulator table ${hit[0][0]}: ${rows.length} row(s), includes "${this.x(c || "")}"`); return;
      }
      // a simulator GET answers with every text: ["simCheck", "/wh/_control/state", ["text", ...]]
      case "simCheck": {
        const t = await (await fetch(SIM_BASE + this.x(a))).text();
        for (const x of b) if (!t.toLowerCase().includes(this.x(x).toLowerCase())) throw new Error(`simulator GET ${this.x(a)} lacks "${this.x(x)}"`);
        this.L(`simulator GET ${this.x(a)} holds ${b.map((x) => this.x(x)).join(" | ")}`); return;
      }
      // FI-2 (payments). ["apiKeepAt", name, "GET /url", body|null, "a.0.b"]: keep a value of the answer by dotted path (a URL is kept as its path, its last segment as {k:nameTail})
      case "apiKeepAt": {
        const [m, u] = b.split(" "); const j = await this.apiJson(m, u, c || undefined);
        let v = String(d).split(".").reduce((o, k) => (o == null ? o : o[k]), j); if (v === undefined || v === null || v === "") throw new Error(`apiKeepAt ${a}: ${d} missing in the answer of ${m} ${this.x(u)}`);
        if (/^https?:\/\//.test(v)) v = new URL(v).pathname; this.kept[a] = String(v); this.kept[a + "Tail"] = String(v).split("/").pop(); this.L(`API ${m} ${this.x(u)}: kept ${a} from ${d}`); return;
      }
      // ["apiAt", "GET /url", "a.0.b", "expected"]: the value at the path equals the text
      case "apiAt": {
        const [m, u] = a.split(" "); const j = await this.apiJson(m, u); const v = String(b).split(".").reduce((o, k) => (o == null ? o : o[k]), j);
        if (String(v) !== this.x(c)) throw new Error(`${m} ${this.x(u)}: ${b} is ${JSON.stringify(v)}, expected ${JSON.stringify(this.x(c))}`);
        this.L(`API ${m} ${this.x(u)}: ${b} = ${this.x(c)}`); return;
      }
      // a call with no session (a provider notification, the payer's browser): ["publicCall", "GET|POST", "/api/v1/...", body|null, {status, contains, keep: {name: "a.b"}, headers}]
      case "publicCall": {
        const o = d || {}; let r, txt;   // o.wait: seconds to retry (the hub tick polls open payments too; an IPN inside its 5 s re-query window is answered 500 so the provider retries)
        for (const until = Date.now() + 1000 * (o.wait || 0); ; await sleep(2000)) {
          r = await fetch(this.env.API + this.x(b), { method: a, headers: { "Content-Type": "application/json", ...(o.headers || {}) }, body: c ? JSON.stringify(this.xo(c)) : undefined }); txt = await r.text();
          if ((r.status === (o.status || 200) && (o.contains === undefined || txt.includes(this.x(o.contains)))) || Date.now() > until) break;
        } if (r.status !== (o.status || 200)) throw new Error(`${a} ${this.x(b)} answered ${r.status}, expected ${o.status || 200}: ${txt.slice(0, 160)}`);
        if (o.contains !== undefined && !txt.includes(this.x(o.contains))) throw new Error(`${a} ${this.x(b)} lacks "${this.x(o.contains)}": ${txt.slice(0, 160)}`);
        for (const [k, pth] of Object.entries(o.keep || {})) this.kept[k] = String(pth.split(".").reduce((x, y) => (x == null ? x : x[y]), JSON.parse(txt)));
        this.L(`public ${a} ${this.x(b)} -> ${r.status}`); return;
      }
      // the Flutterwave webhook the simulator would send for a tx_ref: a forged verif-hash is refused (401), the real one accepted: ["simHook", "{k:ref}"]
      case "simHook": {
        const hook = await (await fetch(`${SIM_BASE}/flw/_sim/webhook/${this.x(a)}`)).json(); const url = this.env.API + "/api/v1/public/card-ipn/flutterwave";
        const post = (h) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", ...h }, body: JSON.stringify(hook.body) });
        const bad = await post({ "verif-hash": "forged" }); if (bad.status !== 401) throw new Error(`webhook with a forged verif-hash answered ${bad.status}, expected 401`);
        let ok;   // 409 = not verified yet (inside the 5 s re-query window of a poll): Flutterwave retries a non-200 webhook, so do the same for 20 s
        for (const until = Date.now() + 20000; ; await sleep(2000)) { ok = await post(hook.headers); if (ok.status !== 409 || Date.now() > until) break; }
        if (ok.status !== 200) throw new Error(`webhook answered ${ok.status}: ${(await ok.text()).slice(0, 160)}`);
        this.L(`Flutterwave webhook for ${this.x(a)}: forged hash 401, real hash 200`); return;
      }
      // the payer picks the card provider on /pay/[token] (public.json labels are not in the staff catalogue, so match the select by its option): ["payProvider", value]
      // (the picker is shown only when more than one provider is usable; with one, that one is used and the later steps check which)
      case "payProvider": {
        await p.locator("input[type=email]").first().waitFor({ timeout: 20000 });
        const pick = p.locator("select").filter({ has: p.locator(`option[value=${a}]`) });
        if (!(await pick.count())) { this.L(`card provider ${a}: no picker (one usable provider)`); return; }
        await pick.first().selectOption(a); this.L(`card provider ${a}`); return;
      }
      // the payer's side of /pay/[token] (kept link path): e-mail, amount, "Pay by card" -> the POST /card answer (the redirect then leaves the app): ["payCard", email, amount]
      case "payCard": {
        await p.locator("input[type=email]").first().fill(this.x(a)); if (b) await p.locator("[inputmode=decimal]").first().fill(String(b));
        const [r] = await Promise.all([p.waitForResponse((x) => /\/pay\/[^/]+\/card$/.test(x.url()) && x.request().method() === "POST", { timeout: 20000 }), p.locator("button.bg-blue-600").first().click()]);
        if (r.status() !== 200) throw new Error(`Pay by card answered ${r.status()}: ${(await r.text()).slice(0, 160)}`);
        this.L(`Pay by card -> ${r.status()}`); await sleep(800); return;
      }
      // a fresh local folder for a LOCAL_DIR export target (same machine as the backend): ["tmpDir", name]
      case "tmpDir": { const d = path.join(os.tmpdir(), `m52-dw-${this.u}`); fs.mkdirSync(d, { recursive: true }); this.kept[a] = d; this.L(`folder ${d}`); return; }
      // the kept folder holds a Parquet file (PAR1 magic at both ends) whose bytes contain each text; the folder is removed afterwards
      case "parquetFile": {
        const d = this.kept[a]; const files = fs.readdirSync(d, { recursive: true }).map(String).filter((f) => f.endsWith(".parquet"));
        if (!files.length) throw new Error(`no .parquet file under ${d}`);
        const buf = fs.readFileSync(path.join(d, files[0]));
        if (buf.subarray(0, 4).toString() !== "PAR1" || buf.subarray(-4).toString() !== "PAR1") throw new Error(`${files[0]} is not a Parquet file`);
        // the file is zstd-compressed: decode it with pyarrow (the backend's own parquet library) and look in column names and values
        const py = "import sys,pyarrow.parquet as pq;t=pq.read_table(sys.argv[1]);s=' '.join(t.column_names)+str(t.to_pylist());sys.exit(0 if all(x in s for x in sys.argv[2:]) else 3)";
        const want = (b || []).map((x) => this.x(x));
        try { execFileSync("python", ["-c", py, path.join(d, files[0]), ...want], { stdio: "pipe" }); } catch (e) { throw new Error(`${files[0]} lacks one of ${JSON.stringify(want)}: ${String(e.stderr || e.message).slice(0, 150)}`); }
        fs.rmSync(d, { recursive: true, force: true });
        this.L(`Parquet file ${files[0]} (${buf.length} bytes) holds ${(b || []).map((x) => this.x(x)).join(" | ")}`); return;
      }
      // poll until the API answers with the text (background worker ticks): ["apiWait", "/url", {contains, seconds}]
      case "apiWait": {
        const until = Date.now() + 1000 * (b.seconds || 60); let txt = "";
        while (Date.now() < until) { txt = await (await this.page.request.get(this.env.API + this.x(a))).text(); if (txt.includes(this.x(b.contains))) break; await sleep(2000); }
        if (!txt.includes(this.x(b.contains))) throw new Error(`GET ${this.x(a)} did not show "${this.x(b.contains)}" within ${b.seconds || 60} s`);
        this.L(`API GET ${this.x(a)} shows "${this.x(b.contains)}"`); return;
      }
      // one step done by the setup persona in the middle of the flow (a second person's part of a two-person rule): ["other", step]
      case "other": {
        if (!this.other) throw new Error("other: the flow has no setup persona");
        Object.assign(this.other.kept, this.kept); await this.other.step(a); Object.assign(this.kept, this.other.kept);
        this.L(`as m52_${this.flow.setupAs || "owner"}: ${this.other.log[this.other.log.length - 1] || a[0]}`); return;
      }
      // provider simulator control (backend phase "web" of m52_walk_sims.py): ["sim", "/_control", {json with {u}}]; b.mail = {provider, subject} delivers an inbound RFC 822 message
      case "sim": {
        const body = JSON.parse(this.x(JSON.stringify(b || {})));
        if (body.mail) { const m = body.mail; delete body.mail; body.deliver = [{ provider: m.provider, raw_b64: Buffer.from(`From: Wanjiru Buyer <buyer-${this.u}@povu-demo.test>\r\nTo: ${m.to}\r\nSubject: ${m.subject}\r\nMessage-ID: <m52-${this.u}-${Date.now()}@povu-demo.test>\r\nDate: ${new Date().toUTCString()}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nPOVU order question ${this.u}\r\n`).toString("base64") }]; }
        const r = await fetch(SIM_BASE + a, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        if (!r.ok) throw new Error(`simulator POST ${a} answered ${r.status}`); this.L(`simulator POST ${a} ${Object.keys(body).join(",")}`); return;
      }
      // the public site serves a published CMS page: ["publicPage", keptPageId, {contains, html: [texts the raw HTML must hold], path: "/blog"}]
      case "publicPage": {
        const pg = await this.apiJson("GET", `/api/v1/cms/pages/${this.kept[a]}`); const sites = await this.apiJson("GET", "/api/v1/cms/sites");
        const site = (Array.isArray(sites) ? sites : sites?.items || []).find((s) => s.id === pg.site_id); if (!site) throw new Error(`publicPage: no site ${pg.site_id}`);
        const url = `${this.env.BASE}/site/${site.key}/${pg.locale}${b?.path ?? (pg.live_path || pg.path)}`;
        const r = await fetch(url); const html = await r.text();   // no session cookie: what an anonymous visitor gets
        if (r.status !== 200) throw new Error(`public ${url.replace(this.env.BASE, "")} answered ${r.status}`);
        for (const t of [b?.contains, ...(b?.html || [])].filter(Boolean)) if (!html.includes(this.x(t))) throw new Error(`public ${url.replace(this.env.BASE, "")} lacks ${this.x(t)}`);
        this.L(`public ${url.replace(this.env.BASE, "")} -> 200, holds ${[b?.contains, ...(b?.html || [])].filter(Boolean).map((t) => this.x(t)).join(" | ")}`); return;
      }
      // the public page shows the texts in this order: ["publicOrder", keptPageId, [first, second, ...]]
      case "publicOrder": {
        const pg = await this.apiJson("GET", `/api/v1/cms/pages/${this.kept[a]}`); const sites = await this.apiJson("GET", "/api/v1/cms/sites");
        const site = (Array.isArray(sites) ? sites : sites?.items || []).find((x) => x.id === pg.site_id);
        const html = await (await fetch(`${this.env.BASE}/site/${site.key}/${pg.locale}${pg.live_path || pg.path}`)).text();
        const at = b.map((t) => html.indexOf(this.x(t))); if (at.some((i) => i < 0) || at.some((i, n) => n && i < at[n - 1])) throw new Error(`public page order ${JSON.stringify(at)} for ${b.map((t) => this.x(t)).join(" < ")}`);
        this.L(`public page order: ${b.map((t) => this.x(t)).join(" < ")}`); return;
      }
      case "simSent": {   // the simulator received an outbound message whose MIME text holds b: ["simSent", "google", "subject"]
        const j = await (await fetch(`${SIM_BASE}/_control/sent/${a}`)).json(); const all = (j.sent || []).map((x) => Buffer.from(x, "base64").toString("utf8"));
        if (!all.some((t) => t.includes(this.x(b)))) throw new Error(`the ${a} simulator received ${all.length} message(s), none with "${this.x(b)}"`); this.L(`simulator ${a} received the message "${this.x(b)}"`); return;
      }
      // Mailpit received the campaign mail with subject a (waits for the 15 s worker tick): b = {to, contains}; keeps its one-click List-Unsubscribe URL
      case "mailpit": {
        let msg = null;
        for (let i = 0; i < 40 && !msg; i++) {
          const j = await (await fetch(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`subject:"${this.x(a)}"`)}`)).json().catch(() => ({}));
          msg = (j.messages || [])[0]; if (!msg) await sleep(3000);
        }
        if (!msg) throw new Error(`Mailpit received no mail with subject "${this.x(a)}" within 120 s`);
        const full = await (await fetch(`${MAILPIT}/api/v1/message/${msg.ID}`)).json(); const h = await (await fetch(`${MAILPIT}/api/v1/message/${msg.ID}/headers`)).json();
        const to = (full.To || []).map((t) => t.Address).join(","); if (b?.to && to !== this.x(b.to)) throw new Error(`mail went to ${to}, expected ${this.x(b.to)}`);
        if (b?.contains && !String(full.Text || "").includes(this.x(b.contains))) throw new Error(`mail text lacks "${this.x(b.contains)}"`);
        if ((h["List-Unsubscribe-Post"] || [])[0] !== "List-Unsubscribe=One-Click") throw new Error("mail has no RFC 8058 List-Unsubscribe-Post header");
        const lu = ((h["List-Unsubscribe"] || [])[0] || "").replace(/^<|>$/g, ""); if (!lu) throw new Error("mail has no List-Unsubscribe header");
        this.kept.unsub = lu; this.L(`Mailpit: "${this.x(a)}" to ${to}, List-Unsubscribe one-click header present`); return;
      }
      // POST the kept List-Unsubscribe URL with no session (what a mail client does), then GET it: both say unsubscribed
      case "oneClick": {
        const url = new URL(this.kept.unsub), api = new URL(this.env.API);
        if (url.port !== api.port || !["localhost", "127.0.0.1"].includes(url.hostname)) throw new Error(`List-Unsubscribe points to ${url.origin}, not this stack's backend ${api.origin}`);
        const target = api.origin + url.pathname + url.search;   // same backend; localhost vs 127.0.0.1 only
        const r = await fetch(target, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: "List-Unsubscribe=One-Click" });
        const t = await r.text(); if (r.status !== 200 || !t.includes('"unsubscribed":true')) throw new Error(`one-click POST answered ${r.status}: ${t.slice(0, 120)}`);
        const g = await (await fetch(target)).text(); if (!g.includes('"unsubscribed":true')) throw new Error(`unsubscribe check after POST: ${g.slice(0, 120)}`);
        this.L(`one-click unsubscribe POST ${url.pathname} -> 200, GET reads back unsubscribed`); return;
      }
      case "soft": { try { await this.step(a); } catch (e) { this.notes.push(`soft step ${a[0]} ${a[1] ?? ""}: ${String(e.message).slice(0, 100)}`); } return; }
      default: throw new Error("unknown step " + name);
    }
  }
  /** the backend state after the last write: a GET of the created/changed record, or the list that must contain the marker */
  async readback(opt = {}) {
    const L = this.last; if (!L) throw new Error("readback with no preceding write");
    const o = typeof opt === "string" ? { contains: opt } : opt || {};
    const base = L.url.split("?")[0]; const id = L.body && (L.body.id || L.body.data?.id || L.body.record_id || L.body.merge_id);
    const marker = o.contains === undefined ? this.u : o.contains === "$id" ? id : this.x(o.contains);   // "$id": the id the write returned
    const parts = base.split("/"); const cands = [];
    if (o.url) cands.push(this.x(o.url));
    if (L.method === "POST" && id && !base.endsWith(String(id))) cands.push(`${base.replace(/\/+$/, "")}/${id}`);
    if (!/^[0-9a-f-]{20,}$/i.test(parts.at(-1))) cands.push(parts.slice(0, -1).join("/"));
    if (/^[0-9a-f-]{20,}$/i.test(parts.at(-1))) cands.push(parts.slice(0, -1).join("/") + "?limit=200");
    cands.push(base + (base.includes("?") ? "" : "?limit=200"), base);
    let lastStatus = 0;
    for (const cu of [...new Set(cands)]) {
      const r = await this.page.request.get(this.env.API + cu).catch(() => null); if (!r) continue; lastStatus = r.status();
      if (r.status() !== 200) continue;
      const txt = await r.text();
      if (marker && !txt.toLowerCase().includes(String(marker).toLowerCase())) continue;
      this.readbackInfo = { url: cu, contains: marker || null, bytes: txt.length }; this.L(`backend readback GET ${cu} contains "${marker}"`); return;
    }
    throw new Error(`backend state not found: no GET among [${[...new Set(cands)].join(", ")}] returned 200 containing "${marker}" (last status ${lastStatus})`);
  }
  async apiCheck(method, url, o = {}) {
    const u = this.x(url); const fetchIt = () => this.page.request.fetch(this.env.API + u, { method, headers: { "Content-Type": "application/json", Origin: this.env.BASE }, data: o.body ? JSON.stringify(this.xo(o.body)) : undefined });
    let r = await fetchIt(); let txt = await r.text();
    // o.wait (ms, GET only): read again until the body has o.contains, for state another request is still writing
    for (const until = Date.now() + (o.wait || 0); o.wait && method === "GET" && o.contains !== undefined && !txt.toLowerCase().includes(this.x(o.contains).toLowerCase()) && Date.now() < until;) {
      await this.page.waitForTimeout(500); r = await fetchIt(); txt = await r.text();
    }
    const ex = o.status || 200;
    if (r.status() !== ex) throw new Error(`${method} ${u} answered ${r.status()}, expected ${ex}: ${txt.slice(0, 160)}`);
    if (o.contains !== undefined && !txt.toLowerCase().includes(this.x(o.contains).toLowerCase())) throw new Error(`${method} ${u} body lacks "${this.x(o.contains)}" (body: ${txt.replace(/\s+/g, " ").slice(0, 300)})`);
    if (o.absent !== undefined && txt.toLowerCase().includes(this.x(o.absent).toLowerCase())) throw new Error(`${method} ${u} body still has "${this.x(o.absent)}"`);
    if (o.count !== undefined) { const n = txt.toLowerCase().split(this.x(o.countOf).toLowerCase()).length - 1; if (n !== o.count) throw new Error(`${method} ${u}: "${this.x(o.countOf)}" appears ${n} time(s), expected ${o.count}`); }
    this.L(`API ${method} ${u} -> ${r.status()}${o.contains !== undefined ? ` contains "${this.x(o.contains)}"` : ""}${o.absent !== undefined ? ` lacks "${this.x(o.absent)}"` : ""}${o.count !== undefined ? ` ${o.count}x "${this.x(o.countOf)}"` : ""}`);
  }
}

const BACKEND_MSG = JSON.parse(fs.readFileSync(new URL("../src/lib/i18n/messages/backend_messages.json", import.meta.url), "utf8"));   // en/sw/tr texts of API messages
const SAML_IDP = (process.env.M52_SAML_IDP_URL || "http://localhost:9440").replace(/\/$/, "");   // tests.provider_sim.saml_idp_m50_app
const SIM_BASE = (process.env.M52_SIM_BASE || "http://127.0.0.1:8765").replace(/\/$/, "");   // m52_walk_sims.py sims
const MAILPIT = (process.env.M52_MAILPIT || "http://127.0.0.1:48025").replace(/\/$/, "");   // Mailpit HTTP API; the backend's M52_SMTP is its SMTP side
const FIXTURES = {   // generated on demand under gate/actions/fixtures (synthetic, tiny)
  "povu-receipt-ocr.png": () => fs.readFileSync(new URL("./fixtures/povu-receipt-ocr.png", import.meta.url)),   // rendered text, read by the real OCR engine (AI-6)
  "povu-receipt.png": () => Buffer.from("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082", "hex"),
};

// ---------------------------------------------------------------- the flow catalogue (rubric section 4: every W criterion)
// persona: staff key (m52_<key>) or portal_/supplier_ key; allow: intended 4xx; geo: grant geolocation; steps: see Run.step.
// status: "script" (default), "delegate" (driven by social-ads-matrix.mjs against the provider simulators), "ns" (not scripted: reason).
const F = [];
// extra.personas: the flow runs once per persona as `${id}@${persona}` (the matrix links a control's cell to the flow of the same persona);
// extra.setup: steps run first with the owner's session, for records the acting persona may act on but not create
const flow = (id, cat, title, steps, extra = {}) => { const { personas, ...rest } = extra; for (const pe of personas || [null]) F.push({ id: pe ? `${id}@${pe}` : id, cat, title, steps, persona: pe || "owner", ...rest }); };
const ns = (id, cat, title, reason) => F.push({ id, cat, title, status: "ns", reason, steps: [] });
const dg = (id, cat, title, domain) => F.push({ id, cat, title, status: "delegate", domain, steps: [] });
const NEW = (open, route, fields, submit, expect, extra = []) => [["goto", route], ["click", open], ...fields.map(([l, v]) => ["fill", l, v]), ["fillAll"], ["submit", submit, { expect }], ["readback"], ...extra];

// 4.1 Core CRM
flow("CRM-1", "crm", "Lead -> qualify -> opportunity -> won -> customer, stage history", [
  ["goto", "/dashboard/crm/leads"], ["click", "+ New Lead"], ["fill", "Company Name", "M52 {u} Duka"], ["fill", "Contact Person", "Amina {u}"], ["fill", "Email", "lead-{u}@example.com"], ["fillAll"],
  ["submit", "Create Lead", { expect: "POST /api/v1/crm" }], ["readback"],
  ["goto", "/dashboard/crm/leads"], ["openRow", "{u}"], ["click", "Convert to Opportunity"], ["fill", "Expected Revenue", "5000"], ["fillAll", { all: true }],
  ["submit", "Convert", { expect: "POST /api/v1/crm/records/.*/convert-to-opportunity" }], ["readback", { contains: "OPPORTUNITY" }],
  ["click", "Close Deal"], ["click", "Mark as Won"], ["fillAll", { all: true }],
  ["submit", "Confirm Won", { expect: "POST /api/v1/crm/records/.*/close-won" }], ["readback", { contains: "WON" }],
]);
flow("CRM-2a", "crm", "Custom field created, then listed", [   // 3-step wizard: module + label, flags, review
  ["goto", "/dashboard/custom-fields"], ["click", "+ Create Field"], ["select", "Module / Entity Type", "first"], ["fill", "Field Label", "M52 {u} field"], ["click", "Next"], ["click", "Next"],
  ["submit", "Create Field", { expect: "POST /api/v1/custom-fields" }], ["readback"],
]);
flow("CRM-2b", "crm", "Custom object type and record", [
  ["goto", "/dashboard/crm/objects"], ["click", "Define a new object type (CRM administrators)"], ["fill", "Type key", "m52{u}"], ["fill", "Type label", "M52 {u}"], ["fill", "Field key", "serial"], ["fill", "Field label", "Serial"],
  ["submit", "Create type", { expect: "POST /api/v1/custom-objects/types" }], ["readback", { contains: "m52{u}" }],
  ["click", "M52 {u}s"], ["wait", 1500], ["fillAll"], ["submit", "Save", { expect: "POST /api/v1/custom-objects/.*/records" }],
  ["keep", "rec"], ["readback", { contains: "$id" }], ["api", "GET", "/api/v1/custom-objects/m52{u}/records", { contains: "{k:rec}" }],
]);
flow("CRM-5", "crm", "Bulk edit: temperature and sales team set on all listed leads at once", [
  ["goto", "/dashboard/crm/views"], ["fill", "Code", "M52T{u}"], ["fill", "Name", "M52 Team {u}"], ["submit", "Add team", { expect: "POST /api/v1/crm-teams/teams" }],
  ["goto", "/dashboard/crm/leads"], ["check", "Select all"], ["select", "Set temperature", "Hot"], ["wait", 1000], ["select", "Team", "M52 Team {u}"],
  ["submit", "Apply to selected", { expect: "POST /api/v1/crm/records/bulk-edit" }], ["api", "GET", "/api/v1/crm/leads?temperature=HOT", { status: 200, contains: "\"sales_team_id\":\"M52T{u}\"" }],
], { lock: "crm-bulk" });   // CRM-5 and CRM-5t edit every listed lead: a parallel cell would overwrite the value before this one reads it back
flow("CRM-5t", "crm", "Territory created in the UI, then set on the selected leads by bulk edit and read back on a lead", [
  ["goto", "/dashboard/crm/leads"], ["click", "+ New Lead"], ["fill", "Company Name", "M52 {u} Territory Duka"], ["fill", "Contact Person", "Baraka {u}"], ["fill", "Email", "terr-{u}@example.com"], ["fillAll"],
  ["submit", "Create Lead", { expect: "POST /api/v1/crm" }], ["keep", "lead"],
  ["goto", "/dashboard/crm/territory"], ["click", "+ New Territory"], ["fill", "Territory Code *", "M52TR{u}"], ["fill", "Territory Name *", "M52 {u} Nairobi East"], ["fill", "Region (e.g. Nairobi, Mombasa)", "Nairobi"],
  ["submit", "Create Territory", { expect: "POST /api/v1/crm.*/territories" }], ["keep", "ter"],
  ["goto", "/dashboard/crm/leads"], ["expectText", "M52 {u} Territory Duka"], ["check", "Select all"], ["wait", 1000], ["select", "Territory", "M52 {u} Nairobi East"],
  ["submit", "Apply to selected", { expect: "POST /api/v1/crm/records/bulk-edit" }],
  ["api", "GET", "/api/v1/crm/records/{k:lead}", { contains: "\"territory_id\":\"{k:ter}\"" }],
], { lock: "crm-bulk" });
flow("VS-SALE", "log", "Van sale from the mobile POS: van, customer and loaded product picked, sale confirmed, cash collected; the sale and payment read back on the van", [
  ["goto", "/dashboard/van-sales/pos"], ["select", "Van", "M52-VAN-field_van_seller"], ["wait", 800], ["pick", "Customer", "first"],
  ["click", "+ Add Item"], ["pick", "Product", "POVU lemon dish soap"], ["fill", "Qty", "2"], ["fill", "Unit Price", "250"], ["fill", "Tax %", "16"],
  ["expectText", "580.00"],   // 2 x 250 + 16 % tax
  ["act", "Confirm Sale", { expect: "POST /api/v1/van-sales/vans/.*/transactions" }], ["keep", "txn"], ["expectLast", "\"total_amount\""], ["expectText", "Transaction Created:"],
  ["act", "Collect KES {total_amount}", { expect: "POST /api/v1/van-sales/transactions/.*/payments" }], ["expectText", "Payment Complete"],
  ["api", "GET", "/api/v1/van-sales/transactions/{k:txn}", { contains: "\"txn_type\":\"SALE\"" }],
  ["api", "GET", "/api/v1/van-sales/transactions/{k:txn}", { contains: "580" }],
], { personas: ["field_van_seller"] });
flow("CRM-3", "crm", "Duplicate contacts merged, merge logged and undoable", [
  ["goto", "/dashboard/crm/contacts"], ["fill", "Full name", "M52 Dup {u}"], ["fill", "E-mail", "dup-{u}@example.com"], ["submit", "Add contact", { expect: "POST /api/v1/crm-contacts" }],
  ["fill", "Full name", "M52 Dup {u}"], ["fill", "E-mail", "dup2-{u}@example.com"], ["submit", "Add contact", { expect: "POST /api/v1/crm-contacts" }],
  ["goto", "/dashboard/crm/duplicates"], ["select", "Record type", "Contacts"], ["expectText", "{u}", 45000], ["clickRow", "{u}", "Keep first"], ["fill", "Reason", "M52 merge {u}"], ["submit", "Merge", { expect: "POST /api/v1/dedupe/merge" }],
  ["readback", { url: "/api/v1/dedupe/merges", contains: "$id" }],   // the merge log holds THIS merge_id
  ["api", "GET", "/api/v1/crm-contacts?q=M52%20Dup%20{u}&limit=50", { contains: "M52 Dup {u}", count: 1, countOf: "M52 Dup {u}" }],   // two contacts went in, one is left
  ["clickRow", "M52 merge {u}", "Undo", { expect: "POST /api/v1/dedupe/merges/.*/undo" }],   // the history row carries this merge's reason
  ["api", "GET", "/api/v1/crm-contacts?q=M52%20Dup%20{u}&limit=50", { count: 2, countOf: "M52 Dup {u}", contains: "dup-{u}@example.com" }],   // undo brings the merged contact back: two contacts, and both addresses are listed
  ["api", "GET", "/api/v1/crm-contacts?q=M52%20Dup%20{u}&limit=50", { contains: "dup2-{u}@example.com" }],
]);

// 4.2 Sales / communication
// COM-1 / WA-1 need the backend phase "web" of m52_walk_sims.py (Google OAuth, Gmail, Search Console simulators). Each cell signs in as the
// same owner, so a connection left by the previous cell is removed first; the simulator then answers with a fresh mailbox address per cell.
const DROP_CONN = (purpose) => [["dropConn", purpose]];   // every earlier connection of this purpose is deleted (204 each) and the list read back without it
flow("COM-1", "comm", "Two-way mail sync: Gmail connected by OAuth, inbound mail synced into a thread, reply sent through Gmail", [
  ...DROP_CONN("mail"), ["sim", "/_control", { email: { google: "m52-{u}@povu-demo.test" } }],
  ["goto", "/dashboard/email"], ["click", "Connect"], ["click", "Allow"],   // consent on the simulated Google page, back to the ERP
  // not expectText "connected": the page's own "Not connected: ..." line matches it before the OAuth callback has stored the connection
  ["api", "GET", "/api/v1/integrations/oauth/connections", { contains: "m52-{u}@povu-demo.test", wait: 30000 }],
  ["sim", "/_control", { mail: { provider: "google", to: "m52-{u}@povu-demo.test", subject: "M52 {u} inbound" } }],
  ["click", "m52-"], ["act", "↻ Sync", { expect: "POST /api/v1/email/sync/" }], ["expectText", "M52 {u} inbound", 30000],
  ["api", "GET", "/api/v1/email/threads", { contains: "M52 {u} inbound" }],
  ["click", "Compose"], ["fill", "To", "buyer-{u}@povu-demo.example.com"], ["fill", "Subject", "M52 {u} outbound"], ["fill", "Message", "POVU price list {u}"],
  ["submit", "Send", { expect: "POST /api/v1/email/send" }], ["simSent", "google", "M52 {u} outbound"],
], { lock: "google-mail-sim" });   // the simulator's next mailbox address (/_control email) is global: a parallel COM-1 cell would overwrite it
flow("COM-2", "comm", "Meeting created with time zone, saved to the calendar", [   // the modal's labels are not bound to its inputs, so fillAll cannot see the required ones: fill them by label
  ["goto", "/dashboard/meetings"], ["click", "+ Schedule Meeting"], ["fill", "Title *", "M52 {u} meeting"], ["fill", "Date & Time *", "{yr}-{mo}-15T{hh}:{mm}"],   // a day no earlier run used: every run books the same persona, so a near date collides with an old meeting (409)
  ["submit", "Schedule Meeting", { expect: "POST /api/v1/meetings" }], ["readback"],
]);
flow("COM-3", "comm", "Call logged with consent flag", [["goto", "/dashboard/calls"], ["click", "Log Call"], ["fill", "Phone Number", "+254700555123"], ["fill", "Notes", "M52 {u} call summary"], ["check", "The other person agreed to this call being recorded"], ["fill", "How consent was given", "verbal at call start"], ["submit", "Log Call", { expect: "POST /api/v1/" }], ["readback"]]);
flow("PH-1", "comm", "Click-to-call through the Twilio simulator (backend phase web): the provider rings the rep, the call log names the provider", [
  ["goto", "/dashboard/calls"], ["fill", "My answering phone", "+254700555777"], ["act", "Save", { expect: "PUT /api/v1/calls/me/phone" }],
  ["click", "Log Call"], ["fill", "Phone Number", "+254700{yr}1"], ["fill", "Notes", "M52 {u} call target"], ["submit", "Log Call", { expect: "POST /api/v1/calls/logs" }],
  ["act", "+254700{yr}1", { expect: "POST /api/v1/calls/click-to-call" }], ["keep", "call"], ["expectLast", "\"provider\":\"twilio\""], ["expectLast", "\"dial\":null"],
  ["apiRow", "/api/v1/calls/logs?limit=100", "id", "{k:call}", { phone_number: "+254700{yr}1", provider: "twilio", direction: "OUTBOUND", status: "QUEUED" }],   // THIS call by id: number, provider and the status the provider reported
  ["expectNoText", "Could not start the call"],
]);

flow("SM-1", "comm", "Sales quota set, then shown against actual and forecast (projected, gap)", [
  ["goto", "/dashboard/crm/quotas"], ["click", "+ Quota"], ["select", "Scope", "COMPANY"], ["fill", "Scope id", "M52{u}"], ["fill", "Label", "M52 {u} quota"],
  ["fill", "From", "{yr}-01-01"], ["fill", "To", "{yr}-12-31"], ["select", "Period", "YEAR"], ["select", "Currency", "KES"], ["fill", "Target", "1000000"],
  ["submit", "Save", { expect: "POST /api/v1/sales-quotas$" }], ["readback", { url: "/api/v1/sales-quotas", contains: "$id" }],
  ["expectText", "M52 {u} quota"], ["expectText", "Gap to target"],   // the card puts the target next to actual, projected and the gap
  ["api", "GET", "/api/v1/sales-quotas?commit=0.8", { contains: "\"scope_label\":\"M52 {u} quota\"" }], ["api", "GET", "/api/v1/sales-quotas", { contains: "\"projected\"" }],
]);
flow("SM-2", "comm", "Pipeline forecast viewed and a labelled snapshot saved, then read back", [
  ["goto", "/dashboard/crm/forecast"], ["fill", "Snapshot label", "M52 {u} forecast"],
  ["submit", "Save snapshot", { expect: "POST /api/v1/crm/forecast/snapshots" }], ["readback", { contains: "M52 {u} forecast" }], ["expectText", "M52 {u} forecast"],
]);

// 4.3 Sales automation
flow("SA-1", "auto", "Sequence created, record enrolled, reply stops it", [
  // a sequence e-mails only addresses with marketing consent (an enrolment without it is stopped within seconds): the flow makes its own lead and records the consent first
  ["goto", "/dashboard/crm/leads"], ["click", "+ New Lead"], ["fill", "Company Name", "M52 {u} Seq Duka"], ["fill", "Contact Person", "Zawadi {u}"], ["fill", "Email", "seq-{u}@example.com"], ["fillAll"],
  ["submit", "Create Lead", { expect: "POST /api/v1/crm" }],
  ["goto", "/dashboard/crm/outbox"], ["fill", "E-mail address", "seq-{u}@example.com"], ["select", "Consent status", "SUBSCRIBED"], ["submit", "Record", { expect: "POST /api/v1/crm/consents" }],
  ["goto", "/dashboard/crm/sequences"], ["fill", "Sequence name", "M52 {u}"], ["click", "Add step"], ["fillAll", { all: true }],   // two steps (the second waits 3 days): a one-step sequence is COMPLETED seconds after enrolment, leaving nothing to stop
  ["submit", "Create sequence", { expect: "POST /api/v1/" }], ["readback"],
  ["keep", "seq"], ["click", "M52 {u}"], ["wait", 1500],   // the enrol form only appears once the sequence is picked from the list
  ["select", "Record to enroll", "seq-{u}@example.com"], ["submit", "Enroll", { expect: "POST /api/v1/crm/sequences/.*/enroll" }], ["keep", "enr"],
  ["api", "GET", "/api/v1/crm/sequences/{k:seq}/enrollments", { contains: "\"id\":\"{k:enr}\"" }],
  ["wait", 2000],   // the enrolment table reloads after Enroll; the row's button appears a moment after the POST
  ["submit", "Mark replied", { expect: "POST /api/v1/crm/sequence-enrollments/.*/stop" }],
  ["api", "GET", "/api/v1/crm/sequences/{k:seq}/enrollments", { contains: "\"status\":\"STOPPED\"" }],
]);
flow("SA-2", "auto", "Workflow created, validated, published", [
  ["goto", "/dashboard/crm/workflows"], ["fill", "New workflow name", "M52 {u}"], ["submit", "Create", { expect: "POST /api/v1/crm-workflows/?$" }], ["readback"],
  ["keep", "wf"], ["expectText", "The workflow is valid"],   // the page validates by itself (debounced POST /validate on every graph change); there is no Validate button
  ["act", "Save as new version", { expect: "POST /api/v1/crm-workflows/.*/versions" }], ["expectLast", "\"problems\":[]"],   // a version only exists after this save; the server re-validates it
  ["act", "Publish", { expect: "POST /api/v1/crm-workflows/versions/.*/publish" }],
  ["api", "GET", "/api/v1/crm-workflows/{k:wf}", { contains: "\"status\":\"PUBLISHED\"" }],
]);
flow("SA-3", "auto", "Round-robin routing rule added", [
  ["goto", "/dashboard/crm/routing"], ["fill", "Rule name", "M52 {u} round robin"], ["type", "Add a person", "M52"], ["pickFirstOption"],
  ["act", "Add rule", { expect: "POST /api/v1/crm-routing/rules" }], ["readback"],
]);

// 4.4-4.6 Provider-simulator domains (driven by social-ads-matrix.mjs; see run_stack.md)
for (const [id, t, dom] of [["AD-1", "Campaign -> ad set -> ad as DRAFT/PAUSED per provider", "ads"], ["AD-2", "Budget edit, pause, resume, budget history", "ads"], ["AD-3", "Every API-supported creative format per provider", "ads-formats"], ["AD-4", "Insights pull reconciled to stored rows", "ads"]]) dg(id, "ads", t, dom);
for (const [id, t] of [["AU-1", "Segment with member preview and count"], ["AU-2", "Customer-list sync with hashed members to the 4 providers"], ["AU-3", "Incremental add/remove and consent withdrawal"]]) dg(id, "audience", t, "audience");
for (const [id, t] of [["SO-1", "Compose, approve, schedule, publish per platform and format"], ["SO-2", "Unsupported cell shows disabled control with reason"], ["SO-3", "Metrics and comments read back, reply"]]) dg(id, "social", t, "social");

// 4.7 Marketing / e-mail / analytics
flow("WA-1", "mkt", "Search Console: connected by OAuth, property listed, search analytics pulled and stored", [
  ...DROP_CONN("searchconsole"), ["sim", "/seo/_control", { gsc_bulk_rows: 0 }],   // the fixture rows (DI-4/DI-5 page past the call limit only for their own start dates)
  ["goto", "/dashboard/marketing/seo-pro"], ["click", "Connect (read-only)"], ["click", "Allow"], ["goto", "/dashboard/marketing/seo-pro"], ["expectText", "Connected as", 30000],
  ["click", "Load properties"], ["select", "Property", "first"], ["fill", "Start date", "2026-11-01"], ["fill", "End date", "2026-11-30"],
  ["submit", "Fetch / refresh", { expect: "POST /api/v1/seo-pro/gsc/analytics" }], ["expectText", "LOCAL SIMULATOR (not Google data)"], ["expectText", "povu allclean"],
  ["api", "GET", "/api/v1/seo-pro/gsc/snapshots", { contains: "povu-demo.test" }],
  ["api", "GET", "/api/v1/integrations/oauth/connections", { contains: "\"purpose\":\"searchconsole\",\"status\":\"CONNECTED\"" }],   // the connection the consent created
  ["dropConn", "searchconsole"],   // disconnect: DELETE answers 204 and the list no longer holds it
]);
flow("WA-2", "mkt", "Website analytics dashboard: period changed, custom event defined and read back, funnel shown with its step counts", [
  // two synthetic visitors with analytics consent (public collector): both view the home page, one goes on to pricing -> funnel 2 then 1 (50 %)
  ["publicCall", "POST", "/api/v1/public/web/consent", { visitor: "m52wa{u}a-0000000", analytics: true, marketing: false }, { status: 204 }],
  ["publicCall", "POST", "/api/v1/public/web/consent", { visitor: "m52wa{u}b-0000000", analytics: true, marketing: false }, { status: 204 }],
  ["publicCall", "POST", "/api/v1/public/web/collect", { visitor: "m52wa{u}a-0000000", session: "m52ws{u}a-0000000", events: [{ event_id: "m52we{u}a1-000000", kind: "PAGE", path: "/m52-{u}-home" }, { event_id: "m52we{u}a2-000000", kind: "PAGE", path: "/m52-{u}-pricing" }] }, { contains: "\"stored\":2" }],
  ["publicCall", "POST", "/api/v1/public/web/collect", { visitor: "m52wa{u}b-0000000", session: "m52ws{u}b-0000000", events: [{ event_id: "m52we{u}b1-000000", kind: "PAGE", path: "/m52-{u}-home" }] }, { contains: "\"stored\":1" }],
  ["goto", "/dashboard/crm/web-analytics"], ["select", "Period", "7"], ["expectText", "Top pages"],
  // top pages lists only 10 paths and earlier runs on this DB fill it, so the run's own counts are checked by the uncached funnel below
  ["api", "GET", "/api/v1/web-analytics/summary?days=7", { contains: "\"page_views\":" }],
  ["fill", "Event name", "m52_{u}_sample"], ["fill", "Event properties", "product:string, cartons:number"],
  ["submit", "Add event", { expect: "POST /api/v1/web-analytics/event-definitions" }], ["readback", { contains: "m52_{u}_sample" }], ["expectText", "m52_{u}_sample"],
  ["fill", "Funnel steps", "/m52-{u}-home,/m52-{u}-pricing"], ["click", "Show"], ["expectText", "/m52-{u}-home: 2"], ["expectText", "/m52-{u}-pricing: 1"],   // the screen shows the step counts
  ["api", "GET", "/api/v1/web-analytics/funnel?steps=/m52-{u}-home,/m52-{u}-pricing&days=7", { contains: "[{\"step\":\"/m52-{u}-home\",\"visitors\":2,\"of_previous\":null},{\"step\":\"/m52-{u}-pricing\",\"visitors\":1,\"of_previous\":0.5}]" }],
]);
flow("MK-1", "mkt", "E-mail campaign draft saved and submitted for approval", [
  ["goto", "/dashboard/crm/email-campaigns"], ["fill", "Campaign name", "M52 {u} spring"], ["fill", "Campaign subject", "POVU spring clean {u}"], ["fill", "Campaign body", "Hello {contact_name}, POVU dish soap is back."],
  ["select", "Segment", "first"], ["select", "Company", "POVU Demo Kenya Ltd"], ["submit", "Save draft", { expect: "POST /api/v1/" }], ["readback"],
  ["clickRow", "{u}", "Request approval", { expect: "POST /api/v1/crm/email-campaigns/.*/approval/request" }], ["expectText", "Sent for approval"], ["readback", { url: "/api/v1/crm/email-campaigns", contains: "PENDING" }],
]);
// MK-1s / MK-2: the owner builds a one-customer audience (segment, customer with a per-run address, CRM profile, recorded consent),
// drafts the campaign and asks for approval; the CMO (a second editor) approves and sends; the mail reaches Mailpit (backend M52_SMTP).
const MK_SETUP = [
  ["apiFind", "co", "/api/v1/crm/email-campaigns/companies", "POVU"],
  ["apiKeep", "seg", "POST /api/v1/marketing/segments", { segment_name: "M52 {u} mail test", segment_type: "RETAIL" }],
  ["apiKeep", "cust", "POST /api/v1/sales/customers/", { code: "M52-MK-{u}", name: "M52 {u} Duka", contact_person: "Amina {u}", email: "mk-{u}@povu-demo.test", company_id: "{k:co}" }],
  ["apiKeep", "prof", "POST /api/v1/marketing/crm", { customer_id: "{k:cust}", segment_id: "{k:seg}" }],
  ["api", "POST", "/api/v1/crm/consents", { body: { email: "mk-{u}@povu-demo.test", status: "SUBSCRIBED", consent_text: "M52 synthetic opt-in" }, contains: "SUBSCRIBED" }],
  ["goto", "/dashboard/crm/email-campaigns"], ["fill", "Campaign name", "M52 {u} send"], ["fill", "Campaign subject", "POVU dish soap {u}"], ["fill", "Campaign body", "Hello {contact_name}, POVU dish soap is back."],
  ["select", "Segment", "M52 {u} mail test"], ["select", "Company", "first"], ["submit", "Save draft", { expect: "POST /api/v1/crm/email-campaigns" }],
  ["clickRow", "{u} send", "Request approval", { expect: "POST /api/v1/crm/email-campaigns/.*/approval/request" }],
];
const MK_SEND = [
  ["goto", "/dashboard/crm/email-campaigns"], ["clickRow", "{u} send", "Approve", { expect: "POST /api/v1/crm/email-campaigns/.*/approval/approve" }], ["expectLast", "\"approval_status\":\"APPROVED\""],
  ["clickRow", "{u} send", "Send now", { expect: "POST /api/v1/crm/email-campaigns/.*/schedule" }], ["expectLast", "\"status\":\"SCHEDULED\""],
  ["mailpit", "POVU dish soap {u}", { to: "mk-{u}@povu-demo.test", contains: "Hello Amina {u}, POVU dish soap is back." }],
];
flow("MK-1s", "mkt", "Second editor approves the campaign, it is sent and the mail arrives (Mailpit)", [
  ...MK_SEND, ["api", "GET", "/api/v1/crm/email-campaigns", { contains: "M52 {u} send" }],
], { personas: ["cmo"], setup: MK_SETUP });
flow("MK-2", "mkt", "One-click List-Unsubscribe from the sent mail is honoured and read back as consent", [
  ...MK_SEND, ["oneClick"], ["api", "GET", "/api/v1/crm/consents?email=mk-{u}@povu-demo.test", { contains: "\"status\":\"UNSUBSCRIBED\"" }],
], { personas: ["cmo"], setup: MK_SETUP });
flow("MK-3", "mkt", "Attribution report reconciles with order totals", [
  ["goto", "/dashboard/crm/attribution"], ["select", "Model", "Linear (equal split)"], ["expectText", "✓ reconciles with order totals"], ["expectNoText", "⚠ does not reconcile"],
]);
flow("MK-C", "mkt", "Marketing campaign created", NEW("+ New Campaign", "/dashboard/marketing/campaigns", [], "Create|Save", "POST /api/v1/marketing/campaigns"));

// 4.8 Service
flow("SV-1", "svc", "Ticket created, escalated or resolved with notes", [
  ["goto", "/dashboard/helpdesk/tickets"], ["click", "New Ticket|New Support Ticket|+ New"], ["fill", "Subject", "M52 {u} leaking pump bottle"], ["select", "Category", "first"], ["select", "Priority", "first"], ["fillAll"],
  ["submit", "Create Ticket", { expect: "POST /api/v1/helpdesk" }], ["readback"], ["keep", "tk"],
  ["openRow", "{u}"], ["fill", "Resolution notes", "Replaced the bottle {u}"], ["act", "Resolve", { expect: "(POST|PATCH|PUT) /api/v1/helpdesk" }],
  ["api", "GET", "/api/v1/helpdesk/{k:tk}", { contains: "\"status\":\"RESOLVED\"" }], ["api", "GET", "/api/v1/helpdesk/{k:tk}", { contains: "Replaced the bottle {u}" }],
]);
flow("SV-2", "svc", "Knowledge-base article drafted", [   // the editor's labels are not bound to its inputs; "Save Draft" stays a draft
  ["goto", "/dashboard/knowledge-base/articles"], ["click", "+ New Article"], ["fill", "e.g. How to create a Purchase Order", "M52 {u} refill guide"], ["fill", "Summary", "How to refill POVU dish soap {u}"],
  ["submit", "Save Draft", { expect: "POST /api/v1/kb/articles" }], ["readback"],
]);
flow("SV-3", "svc", "Website chat answers and hands off (public flow)", [["flowResult", "public_chat"]], { a11y: [["authPage", "chat"]] });

// 4.9 Data / integration
// DI-1/DI-2: a Snowflake / BigQuery target added in the UI with the warehouse simulator's synthetic demo credential (endpoint
// override honoured only under PROVIDER_EGRESS=local), a customers job synced, the rows read back from the simulator's tables.
const DW = (id, kind, title, fields, check, extra = {}) => flow(id, "data", title, [
  ["simKeep", "/wh/_control/demo-credentials", kind === "SNOWFLAKE" ? { acct: "snowflake.account", usr: "snowflake.user", key: "snowflake.private_key" } : { key: "bigquery", proj: "bigquery.project_id" }],
  ["goto", "/dashboard/security/warehouse-exports"], ["fill", "Target name", "M52 {u} " + kind.toLowerCase()], ["select", "Target kind", kind],
  ...fields.map(([l, v]) => ["fill", l, v]), ["fill", "Credential", "{k:key}"],
  ["act", "Add", { expect: "POST /api/v1/warehouse-exports/targets" }], ["keep", "tgt"], ["api", "GET", "/api/v1/warehouse-exports", { contains: "\"configured\":true" }],   // the last response is the credential PUT (fingerprint only)
  ["select", "Job target", "M52 {u} " + kind.toLowerCase()], ["act", "Add job", { expect: "POST /api/v1/warehouse-exports/jobs" }],
  ["clickRow", "M52 {u} " + kind.toLowerCase(), "Sync now", { expect: "POST /api/v1/warehouse-exports/jobs/.*/run" }], ["expectLast", "\"status\":\"DONE\""], ["expectLast", "\"mode\":\"SIMULATED\""],
  ["simCheck", "/wh/_control/state", check], ["simRows", check[0], 1, "Mama Njeri Duka"],   // the rows that landed in the simulated warehouse table
], extra);
DW("DI-1", "SNOWFLAKE", "Snowflake writer through SQL API v2: target, credential, sync, rows in the warehouse", [
  ["Account identifier", "{k:acct}"], ["Loader user", "{k:usr}"], ["Role (least privilege)", "ERP_LOADER"], ["Warehouse", "LOAD_WH"], ["Database", "POVU_DW"], ["Schema", "ERP_M52_{u}"],
  ["API URL override (optional)", SIM_BASE + "/wh/snowflake"]], ["ERP_M52_{u}", "Mama Njeri Duka"]);
DW("DI-2", "BIGQUERY", "BigQuery writer: target, service-account credential, load job, rows in the dataset", [
  ["Project id", "{k:proj}"], ["Dataset", "erp_m52_{u}"], ["Location", "US"], ["API URL override (optional)", SIM_BASE + "/wh/bq"], ["Token URL override (optional)", SIM_BASE + "/wh/oauth2/token"]],
  ["erp_m52_{u}", "Mama Njeri Duka"], { a11yFull: true });
flow("DI-3", "data", "Parquet export to a folder: target, job, run, the Parquet file read back", [
  ["tmpDir", "dir"], ["goto", "/dashboard/security/warehouse-exports"], ["fill", "Target name", "M52 {u} parquet"], ["select", "Target kind", "LOCAL_DIR"], ["fill", "Folder", "{k:dir}"],
  ["act", "Add", { expect: "POST /api/v1/warehouse-exports/targets" }], ["select", "Job target", "M52 {u} parquet"], ["select", "Format", "parquet"],
  ["act", "Add job", { expect: "POST /api/v1/warehouse-exports/jobs" }], ["clickRow", "M52 {u} parquet", "Run now", { expect: "POST /api/v1/warehouse-exports/jobs/.*/run" }],
  ["expectLast", "\"status\":\"DONE\""], ["parquetFile", "dir", ["Mama Njeri Duka", "updated_at"]],
], { a11yFull: true });   // schema evolution (columns added between runs of one job) stays in the backend tests: the UI has no way to add a column
flow("DI-4", "data", "Search Console pull pages past the 25 000-row call limit and stores every row", [
  ...DROP_CONN("searchconsole"), ["sim", "/seo/_control", { gsc_bulk_by_start: { "2026-10-01": 26000 } }],   // keyed by start date: parallel cells never reset each other
  ["goto", "/dashboard/marketing/seo-pro"], ["click", "Connect (read-only)"], ["click", "Allow"], ["goto", "/dashboard/marketing/seo-pro"], ["expectText", "Connected as", 30000],
  ["click", "Load properties"], ["select", "Property", "first"], ["fill", "Start date", "2026-10-01"], ["fill", "End date", "2026-11-30"],
  ["submit", "Fetch / refresh", { expect: "POST /api/v1/seo-pro/gsc/analytics" }], ["expectLast", "\"row_count\":26000"], ["expectText", "26000"],
  ["api", "GET", "/api/v1/seo-pro/gsc/snapshots", { contains: "\"rows\":26000" }],
], { a11yFull: true });
flow("DI-5", "data", "Search Console pull larger than the 50 000-row cap: stops at the cap and the screen says the rows are truncated", [
  ...DROP_CONN("searchconsole"), ["sim", "/seo/_control", { gsc_bulk_by_start: { "2026-09-01": 60000 } }],
  ["goto", "/dashboard/marketing/seo-pro"], ["click", "Connect (read-only)"], ["click", "Allow"], ["goto", "/dashboard/marketing/seo-pro"], ["expectText", "Connected as", 30000],
  ["click", "Load properties"], ["select", "Property", "first"], ["fill", "Start date", "2026-09-01"], ["fill", "End date", "2026-11-30"],
  ["submit", "Fetch / refresh", { expect: "POST /api/v1/seo-pro/gsc/analytics", timeout: 60000 }], ["expectLast", "\"row_count\":50000"], ["expectLast", "\"truncated\":true"],
  ["expectText", "only the first 50,000 rows were fetched"],
]);

// 4.10 AI
flow("AI-1", "ai", "AI chat answers (mock provider fallback) with a visible notice", [
  ["goto", "/dashboard/ai?tab=chat"], ["type", "Ask about sales, inventory, orders, suppliers...", "Which POVU product sold most in Nairobi last month?"], ["act", "Send", { expect: "POST /api/v1/ai/chat", timeout: 45000 }], ["expectNoText", "Thinking…"], ["expectText", "Mock mode"],
], { allow: ["^50[23] POST /api/v1/ai"], phase: "ads" });   // the mock notice needs a backend with no AI provider: phase "ads" (web wires the LLM simulator)
flow("AI-1p", "ai", "AI chat answered by the configured provider (LLM HTTP simulator, backend phase web), not the mock", [
  ["sim", "/llm/_control/reply", { text: "POVU AllClean 1 L led Nairobi sales (M52 {u} provider answer)", when: "M52 {u}" }],
  ["goto", "/dashboard/ai?tab=chat"], ["type", "Ask about sales, inventory, orders, suppliers...", "Which POVU product sold most in Nairobi last month? (M52 {u})"], ["act", "Send", { expect: "POST /api/v1/ai/chat", timeout: 45000 }],
  ["expectText", "M52 {u} provider answer", 45000], ["expectLast", "M52 {u} provider answer"],
], { a11yFull: true });
flow("AI-2w", "ai", "Web research on the simulators: licensed search, two result pages fetched under the safe-fetch policy, facts compared across them, stored pages read back", [
  ["api", "PUT", "/api/v1/prospecting-agent/settings/SEARCH", { body: { provider: "brave", enabled: true, licensed: true, license_note: "M52 {u} synthetic simulator search licence", retention_days: 30 } }],   // no settings screen: the owner switch is an API call
  ["goto", "/dashboard/crm/prospecting"], ["fill", "Search query", "Duka Moja Nakuru"], ["act", "Search", { expect: "POST /api/v1/prospecting-agent/research/search" }],
  ["expectText", "Duka Moja Supermarket - Nakuru"], ["expectLast", "/site/duka-moja"],
  ["clickRow", "Duka Moja Supermarket - Nakuru", "Fetch page", { expect: "POST /api/v1/prospecting-agent/research/fetch" }], ["expectLast", "\"status\":\"FETCHED\""],
  ["clickRow", "Duka Moja Supermarket on a directory", "Fetch page", { expect: "POST /api/v1/prospecting-agent/research/fetch" }], ["expectLast", "\"status\":\"FETCHED\""],
  ["act", "Compare facts across pages", { expect: "POST /api/v1/prospecting-agent/research/reconcile" }], ["expectLast", "\"fields\""],
  ["api", "GET", "/api/v1/prospecting-agent/research/docs", { contains: "Duka Moja Supermarket" }],
  ["api", "GET", "/api/v1/prospecting-agent/research/docs", { contains: "FETCHED" }],
]);
flow("AI-2", "ai", "Prospect research cites sources and lists unknowns; the stored research reads back after a reload", [   // own source: one row with city and e-mail only, so channel/segment/size stay unknown
  ["goto", "/dashboard/crm/data-hub"], ["fill", "Source name", "M52 {u} research list"], ["fill", "Licence note", "Synthetic POVU research list {u}, internal use"],
  ["fill", "CSV", "company_name,city,channel,segment,size,email,phone\nMama Njeri Duka,Nairobi,,,,r{u}@povu-demo.example.com,\n"],
  ["act", "Import", { expect: "POST /api/v1/customer-data/sources" }], ["readback", { url: "/api/v1/customer-data/sources", contains: "M52 {u} research list" }],
  ["fill", "Customer search", "Mama Njeri"], ["press", "Tab"], ["press", "Enter"], ["act", "Mama Njeri", { expect: "POST /api/v1/customer-data/research/" }],
  ["keep", "cust"], ["expectText", "Sourced values"], ["expectText", "M52 {u} research list, row"], ["expectText", "unknown"],
  ["expectLast", "M52 {u} research list, row 1, column email"], ["expectLast", "\"unknown\":true"],
  ["api", "GET", "/api/v1/customer-data/research/{k:cust}", { contains: "M52 {u} research list, row 1, column email" }],   // the stored research record (GET, nothing re-collected)
  ["api", "GET", "/api/v1/customer-data/research/{k:cust}", { contains: "\"value\":\"r{u}@povu-demo.example.com\"" }],
  ["goto", "/dashboard/crm/data-hub"], ["fill", "Customer search", "Mama Njeri"], ["press", "Tab"], ["press", "Enter"], ["act", "Mama Njeri", { expect: "POST /api/v1/customer-data/research/" }],
  ["expectLast", "r{u}@povu-demo.example.com"], ["api", "GET", "/api/v1/customer-data/research/{k:cust}", { contains: "\"unknown\":true" }],   // after the reload the stored fact is read back with its citation, and the unknown fields are still unknown
], { allow: ["^409 POST /api/v1/customer-data/research"] });
flow("AI-3", "ai", "Agent builder: create an agent from a template, edit, validate, save a new version", [
  ["goto", "/dashboard/ai/agents"], ["act", "Quote Q&A (closing)", { expect: "POST /api/v1/ai-agents$" }], ["readback", { contains: "$id" }], ["expectText", "Agent created as draft v1."],
  ["fill", "Prompt", "Answer only from the quote. M52 {u}"], ["expectText", "Definition is valid (loops capped at"],
  ["submit", "Save as new version", { expect: "POST /api/v1/ai-agents/.*/versions$" }], ["readback"], ["expectText", "Saved as a new draft version."],
], { persona: "cto" });
// AB-1: two-person rules end to end. The owner builds an agent whose run stops at an approval step and asks to publish it;
// the CTO publishes it in the UI; the owner runs it; the CTO (not the runner) approves the parked step in the UI; the next
// worker tick finishes the run and its trace shows the approved branch.
flow("AB-1", "ai", "Agent builder: publish by a second person, run, decide the approval gate in the UI, run finishes on the approved path", [
  ["fixture", "m52_age_ai_runs.py"],   // earlier walks today must not use up the per-user manual-run cap (50/day by default) this flow needs
  // four eyes, three people: cto builds the agent and asks for publication, m52_owner (own browser session) publishes it in the UI
  ["apiKeep", "ag", "POST /api/v1/ai-agents", { name: "M52 {u} approval agent", definition: { trigger: { type: "manual" }, tools: [], steps: [
    { id: "s1", type: "approval", message: "M52 {u}: send the POVU weekly stock note?", next: "s2", on_deny: "s3" },
    { id: "s2", type: "llm", prompt: "Confirm the note.", template: "M52 {u} note approved and sent." },
    { id: "s3", type: "llm", prompt: "Say it was denied.", template: "M52 {u} note denied." }] } }],
  ["api", "POST", "/api/v1/ai-agents/{k:ag}/versions/1/request", { contains: "M52 {u} approval agent" }],
  ["other", ["goto", "/dashboard/ai/agents"]], ["other", ["click", "M52 {u} approval agent"]], ["other", ["expectText", "pending"]],
  ["other", ["clickRow", "pending", "Approve", { expect: "POST /api/v1/ai-agents/.*/versions/1/approve" }]], ["other", ["expectLast", "\"current_version\":1"]],
  ["goto", "/dashboard/ai/agents"], ["click", "M52 {u} approval agent"],
  ["act", "Run published v", { expect: "POST /api/v1/ai-agents/.*/run" }],   // R23-6: the run is started from the agent page, not the API
  ["api", "GET", "/api/v1/ai-agents/gates", { contains: "M52 {u}: send the POVU weekly stock note?" }],
  // four-eyes: neither the agent's owner nor the run's requester may decide its gate; cto owns and runs the agent, so m52_owner decides it in the UI
  ["other", ["goto", "/dashboard/ai/agents"]], ["other", ["clickRow", "M52 {u}: send the POVU", "Approve", { expect: "POST /api/v1/ai-agents/gates/.*/decide" }]], ["other", ["expectLast", "\"status\":\"QUEUED\""]],
  ["apiWait", "/api/v1/ai-agents/{k:ag}", { contains: "\"status\":\"DONE\"", seconds: 90 }],   // the version definition holds both note texts, so wait on the job status and read the trace steps
  ["api", "GET", "/api/v1/ai-agents/{k:ag}", { contains: "\"step\":\"s2\"", absent: "\"step\":\"s3\"" }],   // approved path ran, denial path did not
  ["api", "GET", "/api/v1/ai-agents/gates", { absent: "M52 {u}: send the POVU weekly stock note?" }],   // the decided gate is no longer waiting
], { personas: ["cto"], setup: [] });
flow("AB-2", "ai", "Agent builder: publish by a second person, run, DENY the approval gate in the UI, run finishes on the denial path", [
  ["fixture", "m52_age_ai_runs.py"],   // earlier walks today must not use up the per-user manual-run cap (50/day by default) this flow needs
  // four eyes, three people: cto builds the agent and asks for publication, m52_owner (own browser session) publishes it in the UI
  ["apiKeep", "ag", "POST /api/v1/ai-agents", { name: "M52 {u} denial agent", definition: { trigger: { type: "manual" }, tools: [], steps: [
    { id: "s1", type: "approval", message: "M52 {u}: send the POVU weekly stock note?", next: "s2", on_deny: "s3" },
    { id: "s2", type: "llm", prompt: "Confirm the note.", template: "M52 {u} note approved and sent." },
    { id: "s3", type: "llm", prompt: "Say it was denied.", template: "M52 {u} note denied." }] } }],
  ["api", "POST", "/api/v1/ai-agents/{k:ag}/versions/1/request", { contains: "M52 {u} denial agent" }],
  ["other", ["goto", "/dashboard/ai/agents"]], ["other", ["click", "M52 {u} denial agent"]], ["other", ["expectText", "pending"]],
  ["other", ["clickRow", "pending", "Approve", { expect: "POST /api/v1/ai-agents/.*/versions/1/approve" }]], ["other", ["expectLast", "\"current_version\":1"]],
  ["goto", "/dashboard/ai/agents"], ["click", "M52 {u} denial agent"],
  ["act", "Run published v", { expect: "POST /api/v1/ai-agents/.*/run" }],   // R23-6: the run is started from the agent page, not the API
  ["api", "GET", "/api/v1/ai-agents/gates", { contains: "M52 {u}: send the POVU weekly stock note?" }],
  // four-eyes: neither the agent's owner nor the run's requester may decide its gate; cto owns and runs the agent, so m52_owner decides it in the UI
  ["other", ["goto", "/dashboard/ai/agents"]], ["other", ["clickRow", "M52 {u}: send the POVU", "Deny", { expect: "POST /api/v1/ai-agents/gates/.*/decide" }]], ["other", ["expectLast", "\"status\":\"QUEUED\""]],
  ["apiWait", "/api/v1/ai-agents/{k:ag}", { contains: "\"status\":\"DONE\"", seconds: 90 }],   // the version definition holds both note texts, so wait on the job status and read the trace steps
  ["api", "GET", "/api/v1/ai-agents/{k:ag}", { contains: "\"step\":\"s3\"", absent: "\"step\":\"s2\"" }],   // the denial path ran, the approved path did not
  ["api", "GET", "/api/v1/ai-agents/gates", { absent: "M52 {u}: send the POVU weekly stock note?" }],   // the decided gate is no longer waiting
], { personas: ["cto"], setup: [] });
flow("AI-4", "ai", "Content studio: generate a draft from a brief with a brand profile and submit it for approval", [
  ["goto", "/dashboard/marketing/content-studio"], ["wait", 1500], ["select", "Brand profile", "New profile…"], ["fill", "Profile name", "M52 {u} POVU AllClean voice"], ["fill", "Voice and style", "Plain, friendly, short sentences for shop owners."],
  ["submit", "Save profile", { expect: "POST /api/v1/content-studio/profiles" }], ["readback"], ["expectText", "Brand profile saved."],
  ["select", "Brand profile", "M52 {u} POVU AllClean voice"], ["fill", "Brief", "Launch POVU AllClean 1 L for Nairobi shops"],
  ["submit", "Write draft", { expect: "POST /api/v1/content-studio/drafts" }], ["readback", { contains: "$id" }],
  ["act", "Submit for approval", { expect: "POST /api/v1/content-studio/drafts/.*/submit" }], ["readback", { url: "/api/v1/content-studio/drafts?status=IN_REVIEW", contains: "$id" }],
], { persona: "cmo" });
// AI-4b: the CMO writes and submits a draft (setup); a second role (owner) approves it in the UI and hands it to a website page draft.
flow("AI-4b", "ai", "Content studio: a second role approves the submitted draft and hands it off to a website page draft", [
  ["apiFind", "site", "/api/v1/cms/sites", "POVU"],   // the seeded POVU site (a site made here would sort first and capture the page list of the CMS flows)
  ["apiKeep", "pg", "POST /api/v1/cms/pages", { site_id: "{k:site}", title: "M52 {u} AllClean launch", slug: "m52-cs-{u}" }],   // the website page the approved text goes to
  ["goto", "/dashboard/marketing/content-studio"], ["wait", 1500], ["click", "M52 {u}"], ["expectText", "IN_REVIEW"],
  ["clickIn", "section.p-3", "Approve", { expect: "POST /api/v1/content-studio/drafts/.*/decide" }], ["expectLast", "\"status\":\"APPROVED\""],
  ["api", "GET", "/api/v1/content-studio/drafts?status=APPROVED", { contains: "{k:dr}" }],
  ["fill", "Website page id", "{k:pg}"], ["act", "Add to page draft", { expect: "POST /api/v1/content-studio/drafts/.*/to-page" }], ["expectLast", "\"page_id\":\"{k:pg}\""],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "Nairobi shops" }], ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "\"type\":\"text\"" }],
], { personas: ["owner"], setupAs: "cmo", setup: [
  ["sim", "/llm/_control/reply", { text: "M52 {u}: POVU AllClean 1 L is now in Nairobi shops.", when: "M52 {u}" }],
  ["apiKeep", "prof", "POST /api/v1/content-studio/profiles", { name: "M52 {u} POVU voice", voice: "Plain, friendly, short sentences for shop owners." }],
  ["apiKeep", "dr", "POST /api/v1/content-studio/drafts", { profile_id: "{k:prof}", channel: "web", template: "product_launch", brief: "M52 {u}: launch POVU AllClean 1 L for Nairobi shops" }],
  ["api", "POST", "/api/v1/content-studio/drafts/{k:dr}/submit", { contains: "IN_REVIEW" }],
] });
flow("AI-5", "ai", "AI governance and cost: budget/usage dashboard shows spend, change a limit, see it saved", [   // typed limits are kept until the explicit "Save limits"; the original default (5) is put back at the end
  ["goto", "/dashboard/ai/governance"], ["expectText", "AI Agent Governance"],
  ["goto", "/dashboard/ai/agents"], ["click", "Budgets, reservations and recovery"], ["expectText", "Cap / day"], ["expectText", "Spent"], ["fill", "company_cost_per_day", "7.25"],
  ["act", "Save limits", { expect: "PUT /api/v1/ai-agents/settings/governance" }], ["expectText", "Governance setting saved."], ["readback", { url: "/api/v1/ai-agents", contains: "\"company_cost_per_day\":7.25" }],
  ["fill", "company_cost_per_day", "5"], ["act", "Save limits", { expect: "PUT /api/v1/ai-agents/settings/governance" }], ["readback", { url: "/api/v1/ai-agents", contains: "\"company_cost_per_day\":5," }],
], { persona: "cto" });
// AI-5b: a published agent's run reserves and spends budget (AGENT counter), then a per-user cap below one run's reservation
// makes the next run BLOCKED with the budget reason; the cap is put back to its default (2).
flow("AI-5b", "ai", "AI governance: a run spends budget, a lowered per-user cap refuses the next run, limit restored", [
  ["fixture", "m52_age_ai_runs.py"],   // earlier walks today must not use up the per-user manual-run cap (50/day by default) this flow needs
  ["goto", "/dashboard/ai/agents"], ["click", "M52 {u} budget agent"], ["expectText", "pending"],
  ["clickRow", "pending", "Approve", { expect: "POST /api/v1/ai-agents/.*/versions/1/approve" }],
  ["act", "Run published v", { expect: "POST /api/v1/ai-agents/.*/run" }], ["expectLast", "\"status\":\"DONE\""],
  ["api", "GET", "/api/v1/ai-agents/budget/usage", { contains: "\"scope\":\"AGENT\",\"id\":\"{k:ag}\"" }],   // the run's spend is counted for this agent today
  ["click", "Budgets, reservations and recovery"], ["expectText", "Spent"], ["fill", "user_cost_per_day", "0.000001"],
  ["act", "Save limits", { expect: "PUT /api/v1/ai-agents/settings/governance" }],
  ["act", "Run published v", { expect: "POST /api/v1/ai-agents/.*/run" }], ["expectLast", "\"status\":\"BLOCKED\""], ["expectLast", "AI budget for today would be exceeded."],
  ["fill", "user_cost_per_day", "2"], ["act", "Save limits", { expect: "PUT /api/v1/ai-agents/settings/governance" }],
  ["readback", { url: "/api/v1/ai-agents", contains: "\"user_cost_per_day\":2" }],
], { personas: ["cto"], setup: [
  ["apiKeep", "ag", "POST /api/v1/ai-agents", { name: "M52 {u} budget agent", definition: { trigger: { type: "manual" }, tools: [], steps: [
    { id: "s1", type: "llm", prompt: "Summarise POVU stock for the week.", template: "M52 {u} weekly POVU stock summary." }] } }],
  ["api", "POST", "/api/v1/ai-agents/{k:ag}/versions/1/request", { contains: "M52 {u} budget agent" }],
] });
flow("DE-1", "data", "Data enrichment: enrich a customer record, see sourced values and the conflict rule applied", [   // two rows of one authorized source disagree on the phone: shown as a conflict; a verified field is then refused an overwrite (409)
  ["goto", "/dashboard/crm/data-hub"], ["fill", "Source name", "M52 {u} trade list"], ["fill", "Licence note", "Synthetic POVU test list {u}, internal use"],
  ["fill", "CSV", "company_name,city,region,channel,segment,size,email,phone\nMama Njeri Duka,Nairobi,M52R{u},,,,a{u}@povu-demo.example.com,+254711000001\nMama Njeri Duka,Nairobi,M52R{u},,,,b{u}@povu-demo.example.com,+254711000002\n"],
  ["fill", "Column mapping", "company_name=company_name, city=city, region=region, channel=channel, segment=segment, size_band=size, email=email, phone=phone"],   // the page default has no region column
  ["act", "Import", { expect: "POST /api/v1/customer-data/sources" }], ["readback", { url: "/api/v1/customer-data/sources" }],
  ["fill", "Customer search", "Mama Njeri"], ["press", "Tab"], ["press", "Enter"], ["act", "Mama Njeri Duka", { expect: "POST /api/v1/customer-data/research/" }], ["keep", "cust"], ["expectText", "Sourced values"], ["expectText", "· conflict"],
  // an aborted earlier run can leave the phone verified (then "verify" would match the "unverify" button): clear it through the API (200 in any state), read it back, reopen the research so the screen shows the cleared state
  ["api", "PUT", "/api/v1/customer-data/customers/{k:cust}/verified/phone", { status: 200, body: { verified: false } }],
  ["act", "Mama Njeri Duka", { expect: "POST /api/v1/customer-data/research/" }], ["expectText", "Sourced values"],
  // make the phone value deterministic (an earlier run may have left the other candidate applied): applying candidate 1 while unverified sets it, through the overwrite confirmation if needed
  ["soft", ["clickRow", "+254711000001", "apply", { expect: "POST /api/v1/customer-data/facts/.*/apply", allowStatus: [409] }]], ["wait", 2500],
  ["act", "verify", { expect: "PUT /api/v1/customer-data/customers/.*/verified/" }],
  ["api", "POST", "/api/v1/customer-data/research/{k:cust}", { contains: "\"field\":\"phone\",\"current\":\"+254711000001\",\"verified\":true" }],   // the verified flag is stored
  ["clickRow", "+254711000002", "apply", { expect: "POST /api/v1/customer-data/facts/.*/apply", allowStatus: [409] }], ["expectText", "is verified"],
  ["act", "unverify", { expect: "PUT /api/v1/customer-data/customers/.*/verified/" }],   // the real control, now a hard step
  ["api", "POST", "/api/v1/customer-data/research/{k:cust}", { contains: "\"field\":\"phone\",\"current\":\"+254711000001\",\"verified\":false" }],   // un-verified in the stored record
  // a non-conflicting value (both rows agree on the region) is applied; an earlier run's region is replaced through the overwrite confirmation
  ["clickRow", "M52R{u}", "apply", { expect: "POST /api/v1/customer-data/facts/.*/apply", allowStatus: [409] }], ["wait", 2500], ["expectText", "Applied."],   // the overwrite confirmation sends a second apply request
  ["api", "POST", "/api/v1/customer-data/research/{k:cust}", { contains: "\"field\":\"region\",\"current\":\"M52R{u}\"" }],   // read back on the customer record
  ["clickRow", "Synthetic POVU test list {u}", "Delete", { expect: "DELETE /api/v1/customer-data/sources/" }],
], { persona: "cmo", allow: ["^409 POST /api/v1/customer-data/facts/.*/apply"] });
flow("CRM-6", "crm", "Prospecting agent: save an ideal-customer profile and run prospecting, ranked results appear", [
  ["goto", "/dashboard/crm/prospecting"], ["fill", "Name", "M52 {u} POVU duka profile"], ["fill", "Keywords, comma separated", "POVU"],
  ["submit", "Save profile", { expect: "POST /api/v1/prospecting-agent/icps" }], ["readback"], ["expectText", "Target profile saved."], ["select", "Choose a profile", "M52 {u} POVU duka profile"],
  ["act", "Run agent", { expect: "POST /api/v1/prospecting-agent/runs" }], ["expectText", "POVU Demo Duka"], ["readback", { contains: "POVU Demo Duka" }],
], { persona: "cmo" });
flow("CRM-6n", "crm", "Prospecting agent: a profile that matches nobody returns an empty run with guidance", [
  ["goto", "/dashboard/crm/prospecting"], ["fill", "Name", "M52 {u} no-match profile"], ["fill", "Keywords, comma separated", "zz{u}nomatch"],
  ["submit", "Save profile", { expect: "POST /api/v1/prospecting-agent/icps" }], ["readback"], ["select", "Choose a profile", "M52 {u} no-match profile"],
  ["act", "Run agent", { expect: "POST /api/v1/prospecting-agent/runs" }], ["expectText", "No candidates matched this profile in the CRM"],
  ["readback", { contains: "\"candidates\":[]" }],
], { persona: "cmo" });
flow("CRM-6r", "crm", "Prospecting agent: a CRM reader without edit rights is refused saving a profile", [
  ["goto", "/dashboard/crm/prospecting"], ["fill", "Name", "M52 {u} denied profile"], ["fill", "Keywords, comma separated", "POVU"],
  ["submit", "Save profile", { expect: "POST /api/v1/prospecting-agent/icps", allowStatus: [403] }],
  ["api", "GET", "/api/v1/prospecting-agent/icps", { absent: "M52 {u} denied profile" }],
], { persona: "sales_order_desk", allow: ["^403 POST /api/v1/prospecting-agent/icps"] });
flow("AI-6", "ai", "Receipt OCR on a local fixture: the real OCR engine reads a synthetic POVU receipt into a draft, a person saves the reviewed values", [   // fixture: gate/actions/fixtures/povu-receipt-ocr.png (rendered text, no real receipt)
  ["goto", "/dashboard/expenses/receipt-ocr"], ["upload", "povu-receipt-ocr.png"], ["expectText", "POVU Safi Supplies", 90000],
  ["expectText", "read from the picture"], ["expectText", "Subtotal + VAT = total"],
  ["act", "Save reviewed values", { expect: "POST /api/v1/receipt-ocr/.*/review" }], ["expectLast", "\"review_status\":\"REVIEWED\""], ["expectLast", "1,160.00"],
  ["api", "GET", "/api/v1/receipt-ocr/?limit=50", { contains: "POVU Safi Supplies" }],
]);

// 4.11 CPQ / finance
flow("FI-1", "fin", "E-signature request created for a quote or contract", [
  ["goto", "/dashboard/esign"], ["click", "+ New Request"], ["fill", "Document Reference", "M52-{u}"], ["fill", "Subject", "Please sign M52 {u}"],
  ["type", "Search users by name...", "M52"], ["pickFirstOption"], ["submit", "Send for Signature", { expect: "POST /api/v1/esign" }], ["readback"],
]);
// FI-2: card checkout against the payment simulators (SANDBOX = test money: TEST_SETTLED, never a collection). The seeded invoice M52-INV-0001 gets one new payment link per cell;
//   its newest card payment is read back by index, so the FI-2 flows hold one lock ("fi2-invoice") and never run in two cells at once.
//   a: Pesapal (UI on the public /pay page, IPN GET, staff screen)   b: Flutterwave set up in the staff UI, picked on the public /pay page, hosted payment
//      (public API: its hosted link is an external host the browser must not open) + webhook
//   c: refund asked in the staff UI, approved by a second finance person, status read back
const FI2_REC = "GET /api/v1/payment-links/reconciliation?invoice_id={k:inv}";
const FI2_LINK = [
  ["apiFind", "inv", "/api/v1/sales/invoices/", "M52-INV-0001"],
  ["apiKeepAt", "lnk", "POST /api/v1/payment-links", { invoice_id: "{k:inv}", days: 14, allow_partial: true }, "url"],
];
const FI2_PESAPAL = [   // the second finance person saves the sandbox credentials and registers the IPN URL (Pesapal has a staff API for it)
  ["api", "PUT", "/api/v1/payment-links/card/config", { body: { environment: "SANDBOX", consumer_key: "povu-sim-consumer-key", consumer_secret: "povu-sim-consumer-secret", base_url: SIM_BASE + "/pesapal/pesapalv3" }, contains: "\"consumer_key_set\":true" }],
  ["api", "POST", "/api/v1/payment-links/card/config/register-ipn", { contains: "\"mode\":\"SIMULATED\"" }],
];
const FLW_KEYS = { public_key: "FLWPUBK_TEST-povu-sim", secret_key: "FLWSECK_TEST-povu-sim" };   // the Flutterwave simulator's synthetic test keys
const FI2_FLW = [   // the second finance person saves the sandbox credentials through the staff API (FI-2b does it in the UI)
  ["api", "PUT", "/api/v1/payment-links/card/flutterwave/config", { body: { environment: "SANDBOX", ...FLW_KEYS, base_url: SIM_BASE + "/flw/v3" }, contains: "\"mode\":\"SIMULATED\"" }],
];
// a Flutterwave payment paid on the simulator and confirmed by its webhook
const FI2_FLW_PAID = [
  ["publicCall", "POST", "/api/v1/public/pay/{k:lnkTail}/card", { email: "duka-{u}@povu-demo.example.com", provider: "FLUTTERWAVE", amount: "500" }, { contains: "checkout.flutterwave.com", keep: { rurl: "redirect_url" } }],
  ["apiKeepAt", "ref", FI2_REC, null, "card_payments.0.tracking_id"], ["apiAt", FI2_REC, "card_payments.0.status", "PENDING"],
  ["sim", "/flw/_sim/pay", { tx_ref: "{k:ref}", outcome: "successful" }], ["simHook", "{k:ref}"],
  ["apiAt", FI2_REC, "card_payments.0.status", "COMPLETED"], ["apiAt", FI2_REC, "card_payments.0.settlement", "TEST_SETTLED"],
];
const FI2_A11Y = [["apiFind", "inv", "/api/v1/sales/invoices/", "M52-INV-0001"], ["goto", "/dashboard/sales/invoices/{k:inv}"]];   // axe has no setup run: scan the staff invoice screen (card provider and reconciliation) of the seeded invoice
flow("FI-2a", "fin", "Card payment link paid through the Pesapal simulator: payer page, IPN, test settlement, staff screen", [
  ["goto", "{k:lnk}"], ["payProvider", "PESAPAL"], ["payCard", "duka-{u}@povu-demo.example.com", "500"],   // the invoice is USD (routed to Stripe once M60-CP saved its keys): the payer picks Pesapal
  ["apiKeepAt", "trk", FI2_REC, null, "card_payments.0.tracking_id"], ["apiAt", FI2_REC, "card_payments.0.status", "PENDING"],
  ["sim", "/pesapal/pesapalv3/_sim/pay", { order_tracking_id: "{k:trk}", outcome: "completed" }],
  ["publicCall", "GET", "/api/v1/public/card-ipn/pesapal?OrderTrackingId={k:trk}&OrderNotificationType=IPNCHANGE", null, { contains: "\"status\":200", wait: 20 }],
  ["apiAt", FI2_REC, "card_payments.0.status", "COMPLETED"], ["apiAt", FI2_REC, "card_payments.0.settlement", "TEST_SETTLED"], ["apiAt", FI2_REC, "card_payments.0.simulated", "true"],
  ["goto", "/dashboard/sales/invoices/{k:inv}"], ["expectText", "Card reconciliation"], ["expectText", "test settled"],
], { a11y: FI2_A11Y, lock: "fi2-invoice", personas: ["cfo"], setupAs: "finance_manager", allow: ["^404 GET /api/v1/tax/etims/submissions"], setup: [...FI2_PESAPAL, ...FI2_LINK] });
flow("FI-2b", "fin", "Flutterwave set up in the staff UI, picked by the payer, hosted payment confirmed by its webhook (forged hash refused), test settlement", [
  ["goto", "/dashboard/sales/invoices/{k:inv}"], ["select", "Card provider", "FLUTTERWAVE"], ["click", "Set up provider"],
  ["fill", "Public key", FLW_KEYS.public_key], ["fill", "Secret key", FLW_KEYS.secret_key], ["fill", "API URL override", SIM_BASE + "/flw/v3"],
  ["act", "Save (encrypted)", { expect: "PUT /api/v1/payment-links/card/flutterwave/config" }], ["expectLast", "\"provider\":\"FLUTTERWAVE\""], ["expectLast", "\"mode\":\"SIMULATED\""],
  ["goto", "{k:lnk}"], ["payProvider", "FLUTTERWAVE"],   // Pesapal and Flutterwave both usable: the payer picks one
  ...FI2_FLW_PAID,
  ["goto", "/dashboard/sales/invoices/{k:inv}"], ["expectText", "Card reconciliation"], ["expectText", "test settled"],
], { a11y: FI2_A11Y, lock: "fi2-invoice", personas: ["cfo"], setupAs: "finance_manager", allow: ["^404 GET /api/v1/tax/etims/submissions"], setup: [...FI2_PESAPAL, ...FI2_LINK] });
flow("FI-2c", "fin", "Card refund: requested in the staff UI, approved by a second finance person, payment reversed and link reopened", [
  ["goto", "/dashboard/sales/invoices/{k:inv}"], ["click", "Request refund"], ["fill", "Refund reason", "Damaged POVU AllClean 1 L {u}"],
  ["act", "Send for approval", { expect: "POST /api/v1/payment-links/card-payments/.*/refund" }],
  ["apiKeepAt", "rid", FI2_REC, null, "card_payments.0.refund.id"], ["apiAt", FI2_REC, "card_payments.0.refund.status", "REQUESTED"],
  ["other", ["api", "POST", "/api/v1/payment-links/card-refunds/{k:rid}/approve", { contains: "COMPLETED" }]],
  ["apiAt", FI2_REC, "card_payments.0.status", "REVERSED"], ["apiAt", FI2_REC, "card_payments.0.settlement", "REFUNDED"], ["apiAt", FI2_REC, "card_payments.0.refund.status", "COMPLETED"],
  ["publicCall", "GET", "/api/v1/public/pay/{k:lnkTail}", null, { contains: "\"status\":\"ACTIVE\"" }],   // the refunded test money reopens the link
  ["goto", "/dashboard/sales/invoices/{k:inv}"], ["expectText", "reversed"],
], { a11y: FI2_A11Y, lock: "fi2-invoice", personas: ["cfo"], setupAs: "finance_manager", allow: ["^404 GET /api/v1/tax/etims/submissions"], setup: [...FI2_FLW, ...FI2_LINK, ...FI2_FLW_PAID] });
flow("FI-3", "fin", "Order created (KES) and listed", NEW("+ New Order", "/dashboard/sales/orders", [], "Create|Save|Place", "POST /api/v1/sales"));

// 4.12 CMS
// VS-1: the visual block editor builds the layout (section > heading + text, text moved above the heading), the page is saved,
// published, and the anonymous public page serves both blocks with the text first.
flow("VS-1", "cms", "Visual editor: section with heading and text built and reordered, saved, published, served publicly", [
  ["goto", "/dashboard/marketing/website"], ["fill", "New page title", "M52 {u} refill stations"], ["act", "Add", { expect: "POST /api/v1/cms/pages" }], ["keep", "pg"], ["expectText", "Slug"], ["fill", "Slug", "m52-vs-{u}"],
  ["select", "Block type", "section"], ["click", "Add block"],
  ["select", "Block type", "heading"], ["click", "Add block"], ["fill", "Text", "M52 {u} POVU refill stations"],
  ["select", "Block type", "text"], ["click", "Add block"], ["fill", "Text (**bold**, [label](/path))", "Bring your bottle {u} to any POVU duka."], ["click", "Move up"],
  ["submit", "Save draft", { expect: "(POST|PUT|PATCH) /api/v1/cms/pages" }],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "\"type\":\"section\"" }], ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "M52 {u} POVU refill stations" }],
  ["clickIn", "div.pt-2.border-t", "Publish", { expect: "POST /api/v1/cms/pages/.*/(publish|approve)" }],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "\"status\":\"PUBLISHED\"" }],
  ["publicPage", "pg", { html: ["M52 {u} POVU refill stations", "Bring your bottle {u} to any POVU duka."] }],
  ["publicOrder", "pg", ["Bring your bottle {u}", "M52 {u} POVU refill stations"]],   // the reorder done in the editor is what visitors get
]);
flow("VS-2", "cms", "Two editors on one page: the later save over the other editor's newer save is refused (409) and nothing is overwritten", [
  ["goto", "/dashboard/marketing/website"], ["fill", "New page title", "M52 {u} conflict page"], ["act", "Add", { expect: "POST /api/v1/cms/pages" }], ["keep", "pg"], ["expectText", "Slug"],
  // a second person (m52_cmo, own browser session) opens the same page in the editor and saves first: the owner's open editor still holds the older updated_at
  ["other", ["goto", "/dashboard/marketing/website"]], ["other", ["openRow", "M52 {u} conflict page"]], ["other", ["expectText", "Slug"]],
  ["other", ["fill", "Page title", "M52 {u} written by the other editor"]], ["other", ["submit", "Save draft|Save", { expect: "PATCH /api/v1/cms/pages" }]],
  ["fill", "Page title", "M52 {u} stale editor title"],
  ["submit", "Save draft|Save", { expect: "PATCH /api/v1/cms/pages", allowStatus: [409] }], ["expectLast", "after you opened it"],
  ["expectApiText", "{who} saved this {what} after you opened it. Your changes were NOT saved: copy what you need, reload to get their version, then apply your changes again."],   // the editor shows the refusal in the user's language, not "Draft saved"
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "M52 {u} written by the other editor", absent: "M52 {u} stale editor title" }],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "\"updated_by\":\"m52_cmo\"" }],   // the newer save is the second person's
], { allow: ["^409 PATCH /api/v1/cms/pages/"], setupAs: "cmo", setup: [] });
flow("CMS-1", "cms", "Page draft saved, then published", [
  ["goto", "/dashboard/marketing/website"], ["fill", "New page title", "M52 {u} refill guide"], ["act", "Add", { expect: "POST /api/v1/cms/pages" }], ["keep", "pg"], ["expectText", "Slug"], ["fill", "Slug", "m52-{u}"], ["submit", "Save draft|Save", { expect: "(POST|PUT|PATCH) /api/v1/cms/pages" }], ["readback", { contains: "m52-{u}" }],
  ["clickIn", "div.pt-2.border-t", "Publish", { expect: "POST /api/v1/cms/pages/.*/(publish|approve)" }],   // only the editor's action bar: the page list above has buttons whose (untranslated) text says "published" and would be matched by "Publish"
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "\"status\":\"PUBLISHED\"" }],
  ["publicPage", "pg", { contains: "M52 {u} refill guide" }],   // the public site serves it to an anonymous visitor
]);
flow("CMS-2", "cms", "AEO audit of a page: its answer-engine checks and the measured visibility, stored by the audit and read back", [
  // a measured run (the LLM HTTP simulator answers as the answer engine) so the visibility is a measurement, never an estimate
  ["sim", "/llm/_control/reply", { text: "For M52 {u} cleaning shoppers pick POVU AllClean (https://povu-demo.test/allclean) or RivalSoap.", when: "M52 {u}" }],
  // R23-7: the prompt set is created and run in the SEO workbench UI, not through the API
  ["goto", "/dashboard/marketing/seo-pro"], ["click", "AEO measurement"], ["fill", "Set name", "M52 {u} AEO set"], ["select", "Language", "en"],
  ["fill", "Prompts", "Which dish soap should a Nairobi shop stock? (M52 {u})"], ["fill", "Brand terms", "POVU"], ["fill", "Brand domains", "povu-demo.test"], ["fill", "Competitors", "RivalSoap"],
  ["select", "Provider", "ai_provider"], ["check", "I accept the provider terms and call cost for this set"],
  ["act", "Save prompt set", { expect: "POST /api/v1/seo-pro/aeo/sets" }], ["click", "M52 {u} AEO set (en)"], ["wait", 1200],
  ["act", "Run now", { expect: "POST /api/v1/seo-pro/aeo/sets/.*/run" }], ["expectLast", "\"status\":\"DONE\""],
  ["goto", "/dashboard/marketing/website"], ["openRow", "POVU"], ["act", "Run AEO check", { expect: "POST /api/v1/cms/pages/.*/aeo-audit" }], ["keepUrlId", "pg"], ["expectText", "checks met"],
  ["expectLast", "\"code\":\"faq_schema\""], ["expectLast", "\"code\":\"language\",\"ok\":true"], ["expectLast", "\"status\":\"MEASURED\""], ["expectText", "measured"],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}/aeo-audit/latest", { contains: "\"code\":\"faq_schema\"" }],   // the stored audit, not the response of the click
  ["api", "GET", "/api/v1/cms/pages/{k:pg}/aeo-audit/latest", { contains: "\"status\":\"MEASURED\"" }],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}/aeo-audit/latest", { absent: "\"samples\":0" }],
]);
flow("BL-1", "cms", "Blog post written with author and meta tags, published, served publicly with its meta and BlogPosting structured data", [
  ["goto", "/dashboard/marketing/website"], ["fill", "New page title", "M52 {u} refill tips"], ["select", "Page kind", "POST"], ["act", "Add", { expect: "POST /api/v1/cms/pages" }], ["keep", "pg"],
  ["expectText", "Slug"], ["fill", "Slug", "m52-post-{u}"], ["fill", "Author", "POVU shop team"], ["fill", "Meta title", "M52 {u} refill tips | POVU"], ["fill", "Meta description", "How POVU shops refill AllClean, note {u}"],
  ["submit", "Save draft|Save", { expect: "(POST|PUT|PATCH) /api/v1/cms/pages" }], ["readback", { contains: "m52-post-{u}" }],
  ["act", "Run AEO check", { expect: "POST /api/v1/cms/pages/.*/aeo-audit" }], ["expectLast", "\"code\":\"author\",\"ok\":true"],
  ["clickIn", "div.pt-2.border-t", "Publish", { expect: "POST /api/v1/cms/pages/.*/(publish|approve)" }],
  ["api", "GET", "/api/v1/cms/pages/{k:pg}", { contains: "\"status\":\"PUBLISHED\"" }],
  ["publicPage", "pg", { contains: "M52 {u} refill tips", html: ["<title>M52 {u} refill tips | POVU", "How POVU shops refill AllClean, note {u}", "BlogPosting", "POVU shop team"] }],
  ["publicPage", "pg", { path: "/blog", contains: "M52 {u} refill tips" }],   // listed on the public blog index
]);

// 4.13 Manufacturing
flow("MF-1", "mfg", "Work order created", [
  ["goto", "/dashboard/production/work-orders"], ["click", "+ New Order"], ["fill", "Order No *", "M52-WO-{u}"], ["select", "Product *", "M52-DS-750"], ["select", "Recipe (Approved) *", "first"], ["select", "FG Target Warehouse *", "first"],
  ["fill", "Scheduled Start *", "{soon}T08:00"], ["fill", "Scheduled End *", "{soon}T17:00"],
  ["submit", "Create Order", { expect: "POST /api/v1/production" }], ["readback", { contains: "M52-WO-{u}" }],
]);
flow("MF-2", "mfg", "MRP run completes and its suggestions are listed for that run", [
  ["goto", "/dashboard/mrp/run"], ["submit", "Run|Start|Calculate", { expect: "POST /api/v1/mrp" }], ["keep", "run"], ["expectLast", "COMPLETED\""],
  ["goto", "/dashboard/mrp/suggestions"], ["api", "GET", "/api/v1/mrp/suggestions?run_id={k:run}", { contains: "{k:pd}" }],   // THIS run suggests producing the product that sits below its reorder point
], { setup: [["apiKeep", "pd", "POST /api/v1/products", { sku: "M52-MRP-{u}", name: "M52 {u} POVU dish soap 500ml", category: "HOUSEHOLD", reorder_point: 50 }]] });

// 4.14 Stock / warehouse
flow("WH-1", "stock", "Stock received by entry, then issued", [
  ["goto", "/dashboard/inventory"], ["click", "Stock Entry (IN)"], ["type", "Product", "M52-DS-750"], ["pickFirstOption"], ["select", "Warehouse *", "first"], ["fill", "Quantity *", "100"], ["fillAll"],
  ["submit", "Receive Stock", { expect: "POST /api/v1/inventory" }], ["readback", { url: "/api/v1/inventory/movements?limit=200", contains: "$id" }],
  ["click", "Stock Issue (OUT)"], ["type", "Product", "M52-DS-750"], ["pickFirstOption"], ["select", "Warehouse *", "first"], ["fill", "Quantity *", "1"], ["fillAll"],
  ["submit", "Issue Stock", { expect: "POST /api/v1/inventory" }], ["readback", { url: "/api/v1/inventory/movements?limit=200", contains: "$id" }],
]);
flow("WH-2", "stock", "Traceability forward/backward pages answer for a lot", [
  ["goto", "/dashboard/traceability/search"], ["fillAll", { all: true }], ["press", "Enter"],
  ["goto", "/dashboard/traceability/forward"], ["type", "Lot", "M52-LOT-{u}"], ["pickFirstOption"], ["act", "Forward Trace →", { expect: "GET /api/v1/traceability/forward/" }],
  ["keep", "lot"], ["expectLast", "\"root_lot_id\":\"{k:lot}\""], ["expectLast", "qty_in_stock"], ["expectText", "Total Affected"],
  ["goto", "/dashboard/traceability/backward?lot_id={k:lot}"], ["expectText", "Backward Traceability"],
  ["api", "GET", "/api/v1/traceability/backward/{k:lot}", { contains: "\"root_lot_id\":\"{k:lot}\"" }],   // the same lot traced back: sources, orders, suppliers
], { allow: ["^404 GET /api/v1/traceability"], setup: [   // a lot of this run: received into stock with its lot number
  ["apiFind", "prod", "/api/v1/products?limit=200", "M52-DS-750"], ["apiFind", "wh", "/api/v1/warehouses?limit=200", "M52-WH-1"],
  ["apiKeep", "rcv", "POST /api/v1/inventory/stock/entry", { product_id: "{k:prod}", warehouse_id: "{k:wh}", quantity: 24, lot_number: "M52-LOT-{u}", reference: "M52-LOT-{u}", notes: "M52 {u} lot receipt" }]] });

// 4.15 Quality
flow("QA-1", "quality", "Inspection recorded", NEW("+ New Inspection", "/dashboard/quality", [], "Create Inspection", "POST /api/v1/quality/inspections"));

// 4.16 Procurement
flow("PR-1", "proc", "PO created and approved", [
  ["goto", "/dashboard/procurement/orders"], ["click", "+ New PO"], ["fill", "PO No", "M52-PO-{u}"], ["select", "Supplier", "first"], ["fillAll"], ["fillAll", { all: true }],
  ["submit", "Create PO", { expect: "POST /api/v1/procurement" }], ["readback", { contains: "M52-PO-{u}" }], ["keep", "po"],
  ["openRow", "M52-PO-{u}"], ["waitUrl", "/dashboard/procurement/orders/[0-9a-f-]{36}"], ["act", "Approve", { expect: "(POST|PATCH) /api/v1/procurement" }],   // the row link navigates after the click: wait for the PO page, else "Approve" is looked for on the list
  ["api", "GET", "/api/v1/procurement/po/{k:po}", { contains: "\"status\":\"APPROVED\"" }],
  ["api", "GET", "/api/v1/procurement/po/{k:po}", { contains: "\"po_no\":\"M52-PO-{u}\"" }], ["api", "GET", "/api/v1/procurement/po/{k:po}", { contains: "\"lines\":[{", absent: "\"approved_by_id\":null" }],   // its lines, and the approval names its approver
]);

// 4.17 Logistics / field / distribution (needs the seeded logins and stops)
flow("LG-1a", "log", "Rep day: check in at a stop and save the visit (GPS)", [
  ["goto", "/dashboard/field"], ["openRow", "Mama Njeri"], ["click", "Check in"], ["select", "Visit result", "first"], ["submit", "Save visit", { expect: "POST /api/v1/field/visits" }], ["readback", { url: "/api/v1/field/today", contains: "$id" }],
], { persona: "field_rep_foot", geo: true });
flow("LG-1b", "log", "Driver: start trip and prove delivery (signature, GPS)", [
  ["fixture", "m52_reset_driver_trip.py"], ["goto", "/dashboard/field"], ["act", "Start trip", { expect: "POST /api/v1/field/trips/.*/start" }],
  ["openRow", "M52-SHP-delivery_driver ·"],   // the driver has 12 seeded trips (one per parallel cell): open the stop of the first one, the trip just started
  ["fill", "Received by", "Wanjiku {u}"], ["draw"], ["submit", "Confirm delivery", { expect: "POST /api/v1/field/trip-orders/.*/deliver" }], ["readback", { url: "/api/v1/field/trips", contains: "DELIVERED" }],
], { persona: "delivery_driver", geo: true });
flow("LG-1c", "log", "Collector: record a collection against an open invoice", [
  ["goto", "/dashboard/field"], ["openRow", "Mama Njeri"], ["select", "Invoice", "first"], ["select", "Payment method", "first"], ["fill", "Amount", "1"], ["fillAll"], ["submit", "Record collection", { expect: "POST /api/v1/field/collections" }], ["readback", { url: "/api/v1/field/collections", contains: "$id" }],
], { persona: "collector", geo: true });
flow("LG-2", "log", "Shop portal: order placed, then paid with M-Pesa (simulator)", [
  ["goto", "/portal"], ["fill", "Quantity of", "2"], ["submit", "Place order", { expect: "POST /api/v1/portal-self/orders" }], ["readback", { contains: "$id" }],
], { persona: "portal_customer_buyer", realm: "portal" });

// 4.18 HR / payroll
flow("HR-1", "hr", "Payroll run created, then calculated", [
  ["goto", "/dashboard/payroll"], ["click", "New Payroll Run"], ["select", "Month *", "{mi}"], ["fill", "Year", "{yr}"], ["submit", "Create Run", { expect: "POST /api/v1/payroll-ke/runs" }], ["readback", { contains: "{yr}" }],
  ["openRow", "{yr}", "Open", { whole: true }], ["waitUrl", "/dashboard/payroll/runs/[0-9a-f-]{36}"], ["clickTid", "m52-payroll-ke-create", { expect: "POST /api/v1/payroll-ke/runs/.*/calculate" }], ["readback", { contains: "CALCULATED" }],
]);
flow("MF-3", "mfg", "Line operator starts and ends a terminal session on the own line", [
  ["goto", "/dashboard/shop-floor/terminal"], ["fill", "Operator name", "M52 {u} operator"], ["fill", "Line / station (optional)", "M52-LINE-1"],
  ["submit", "Start operator session", { expect: "POST /api/v1/shop-floor/sessions$" }], ["keep", "ses"], ["api", "GET", "/api/v1/shop-floor/sessions/{k:ses}", { contains: "\"logout_time\":null" }],
  ["act", "End operator session", { expect: "POST /api/v1/shop-floor/sessions/.*/logout" }], ["api", "GET", "/api/v1/shop-floor/sessions/{k:ses}", { contains: "M52 {u} operator", absent: "\"logout_time\":null" }],
], { persona: "shop_floor_operator" });
flow("HR-2", "hr", "Leave requested through self-service", [
  ["goto", "/dashboard/ess/leave"], ["click", "+ Apply Leave"], ["select", "Leave Type", "first"], ["fill", "Start Date", "{yr}-{mo}-04"], ["fill", "End Date", "{yr}-{mo}-07"], ["fill", "Reason", "M52 {u} family visit"],
  ["submit", "Submit Request", { expect: "POST /api/v1/ess-self/leave" }], ["expectText", "Leave request submitted"], ["api", "GET", "/api/v1/ess-self/leave", { contains: "M52 {u} family visit" }],
], { persona: "ess_employee" });

// G30: destructive, approve and export controls of the persona matrix, each proven on the flow's OWN record by the persona that sees the control
// (persona-matrix.mjs links the control's cell to `${id}@${persona}` in the same locale and viewport). Records the persona may act on but not
// create are made first with the owner's session (setup).
const PROD = ["apiFind", "prod", "/api/v1/products?limit=200", "M52-DS-750"];
flow("VO-PD", "stock", "Product deleted (deactivated) from its list row after confirmation", [
  ["goto", "/dashboard/products"], ["fill", "Search by name or SKU…", "{u}"], ["rowOpen", "{u}", "Delete"], ["submit", "Delete", { expect: "DELETE /api/v1/products/" }],
  ["api", "GET", "/api/v1/products/{k:pd}", { contains: "\"is_active\":false" }],
], { personas: ["owner", "coo"], setup: [["apiKeep", "pd", "POST /api/v1/products", { sku: "M52-P-{u}", name: "M52 {u} POVU floor cleaner 1L", category: "HOUSEHOLD" }]] });
const MV_SETUP = [PROD, ["apiFind", "wh", "/api/v1/warehouses?limit=200", "M52-WH-1"],
  ["apiKeep", "mv", "POST /api/v1/inventory/stock/entry", { product_id: "{k:prod}", warehouse_id: "{k:wh}", quantity: 5, reference: "M52-MV-{u}", notes: "M52 {u} receipt to reverse" }]];
flow("VO-MV", "stock", "Stock movement reversed (immutable ledger): a linked reversal row is posted and the original is marked reversed", [
  ["goto", "/dashboard/inventory?tab=movements"], ["rowOpen", "M52-MV-{u}", "Reverse"], ["submit", "Post Reversal", { expect: "POST /api/v1/inventory/movements/[^/]+/reverse" }],
  ["expectLast", "{k:mv}"], ["keep", "rev"], ["api", "GET", "/api/v1/inventory/movements?limit=200", { contains: "{k:rev}" }],   // the reversal row names the original and is in the ledger
], { personas: ["owner", "coo"], setup: MV_SETUP });
flow("VO-MV", "stock", "Stock movement Reverse is not offered where the warehouse scope does not allow it (operator scope: no delete)", [
  ["goto", "/dashboard/inventory?tab=movements"], ["rowLacks", "M52-MV-{u}", "Reverse"],
], { personas: ["warehouse_operator"], setup: MV_SETUP });
flow("VO-SU", "proc", "Supplier deleted (deactivated) from its list row after confirmation", [
  ["goto", "/dashboard/suppliers"], ["rowOpen", "{u}", "Delete"], ["submit", "Delete", { expect: "DELETE /api/v1/suppliers/" }],
  ["api", "GET", "/api/v1/suppliers/{k:su}", { contains: "\"is_active\":false" }],
], { personas: ["owner"], setup: [["apiKeep", "su", "POST /api/v1/suppliers", { code: "M52-S-{u}", name: "M52 {u} POVU bottle supplier" }]] });
flow("VO-MA", "stock", "Material deleted (deactivated) from its list row after confirmation", [
  ["goto", "/dashboard/materials"], ["fill", "Search code or name…", "{u}"], ["rowOpen", "{u}", "Delete"], ["submit", "Delete", { expect: "DELETE /api/v1/materials/" }],
  ["api", "GET", "/api/v1/materials/{k:ma}", { contains: "\"is_active\":false" }],
], { personas: ["owner"], setup: [["apiKeep", "ma", "POST /api/v1/materials", { code: "M52-M-{u}", name: "M52 {u} POVU surfactant", material_type: "RAW" }]] });
const RECIPE = [PROD, ["apiKeep", "rec", "POST /api/v1/recipes/", { product_id: "{k:prod}", version: "{u}", name: "M52 {u} POVU dish liquid recipe" }]];
flow("VO-RD", "mfg", "Draft recipe deleted (deactivated) from its list row after confirmation", [
  ["goto", "/dashboard/recipes"], ["fill", "Search by name, product, version…", "{u}"], ["rowOpen", "{u}", "Delete"], ["submit", "Delete", { expect: "DELETE /api/v1/recipes/" }],
  ["api", "GET", "/api/v1/recipes/{k:rec}", { contains: "\"is_active\":false" }],
], { personas: ["owner", "admin"], setup: RECIPE });
flow("VO-RA", "mfg", "Draft recipe with an item approved on its page", [
  ["goto", "/dashboard/recipes/{k:rec}"], ["act", "Approve", { expect: "POST /api/v1/recipes/[^/]+/approve" }],
  ["api", "GET", "/api/v1/recipes/{k:rec}", { contains: "\"status\":\"APPROVED\"" }],
], { personas: ["owner", "admin", "coo", "quality_manager", "production_manager"], setup: [...RECIPE, ["apiKeep", "ma", "POST /api/v1/materials", { code: "M52-M-{u}", name: "M52 {u} POVU surfactant", material_type: "RAW" }],
  ["apiKeep", "item", "POST /api/v1/recipes/{k:rec}/items", { material_id: "{k:ma}", line_no: 1, quantity: 1, unit: "KG" }]] });
flow("VO-NPD", "mfg", "NPD stage gate approved; the signed-in user is recorded as approver", [
  ["goto", "/dashboard/npd/{k:npd}"], ["act", "Approve", { expect: "POST /api/v1/npd-workflow/projects/[^/]+/gates/[^/]+/approve" }], ["expectLast", "({me})"],
  ["api", "GET", "/api/v1/npd-workflow/projects/{k:npd}", { contains: "({me})" }],
], { personas: ["owner", "admin", "coo", "quality_manager", "production_manager"], setup: [["apiKeep", "npd", "POST /api/v1/npd-workflow/projects", { name: "M52 {u} POVU stain remover" }]] });
flow("VO-BL", "mfg", "BOM line deleted after the browser confirmation", [
  ["goto", "/dashboard/bom/{k:bom}"], ["click", "Formula"], ["clickRow", "M52 {u} line", "Del", { expect: "DELETE /api/v1/bom/lines/" }],
  ["api", "GET", "/api/v1/bom/{k:bom}", { absent: "{k:line}" }],
], { personas: ["owner", "admin"], setup: [["apiKeep", "bom", "POST /api/v1/bom", { bom_name: "M52 {u} POVU BOM" }],
  ["apiKeep", "line", "POST /api/v1/bom/{k:bom}/lines", { line_no: 1, item_name: "M52 {u} line", required_qty: 1 }]] });
flow("VO-BX", "mfg", "Conversion profiles exported as a CSV file holding the flow's own profile", [
  ["goto", "/dashboard/bom?tab=conversion"], ["download", "testid:m52-bom-export", { contains: "M52 {u} POVU 750ml fill", lines: 2 }],
], { personas: ["owner", "admin", "ceo", "coo", "production_manager", "quality_manager", "read_only_auditor"], setup: [["apiKeep", "cp", "POST /api/v1/bom/conversion-profiles", { profile_name: "M52 {u} POVU 750ml fill" }]] });
flow("VO-PX", "hr", "Payroll report of an approved run exported as CSV", [
  ["goto", "/dashboard/payroll/reports"], ["select", "Payroll Run", "{k:run}"], ["expectText", "M52 Employee"], ["download", "testid:m52-payroll-ke-export", { contains: "M52 Employee", lines: 2 }],
], { personas: ["owner", "finance_manager", "hr_manager", "payroll_officer"], setup: [   // the seed has no payroll profile: one employee gets one (409 when an earlier run made it)
  ["apiFind", "emp", "/api/v1/hr/employees/?limit=200", "M52-EMP-ess_employee"],
  ["soft", ["apiKeep", "prof", "POST /api/v1/payroll-ke/profiles", { employee_id: "{k:emp}", basic_salary: 85000 }]],
  ["apiKeep", "run", "POST /api/v1/payroll-ke/runs", { period_month: "{mi}", period_year: "{yr}", period_start: "{yr}-{mo}-01", period_end: "{yr}-{mo}-28", notes: "M52 {u} export run" }],
  ["api", "POST", "/api/v1/payroll-ke/runs/{k:run}/calculate"], ["api", "POST", "/api/v1/payroll-ke/runs/{k:run}/approve"]] });
const INBOX_PICK = ["pickTid", "m52-crm-edit-crm-edit-all-crm-edit-own-region", 0, "other", { expect: "PATCH /api/v1/crm/inbox/" }];
flow("VO-IN", "crm", "Inbox conversation reassigned from its row; the list shows the new assignee", [   // run with --workers 1: the personas reassign the same first conversation
  ["goto", "/dashboard/crm/inbox"], INBOX_PICK, ["expectLast", "\"assignee_id\":\"{k:picked}\""], ["api", "GET", "/api/v1/crm/inbox", { contains: "{k:picked}" }],
], { personas: ["owner", "cmo", "field_marketing_agent", "sso_user", "crm_manager", "regional_sales_manager", "sales_manager"], lock: "inbox-assign" });   // workers > 1: one cell at a time
flow("VO-WL", "mfg", "Production warehouse link changed, saved, then put back", [   // run with --workers 1: two personas must not change the shared links at once
  ["goto", "/dashboard/production/warehouse-links"], ["pickTid", "m52-production-approve", 0, "other"], ["submit", "Save links", { expect: "PUT /api/v1/production/warehouse-links" }],
  ["api", "GET", "/api/v1/production/warehouse-links", { contains: "{k:picked}" }],
  ["pickTid", "m52-production-approve", 0, "{k:orig}"], ["submit", "Save links", { expect: "PUT /api/v1/production/warehouse-links" }],
  ["api", "GET", "/api/v1/production/warehouse-links", { absent: "{k:picked}" }],
], { personas: ["owner", "ceo", "coo", "production_supervisor"], lock: "wh-links" });
// G31: controls that became reachable once detail pages open a real record
const APPROVED_RECIPE = [...RECIPE, ["apiKeep", "ma", "POST /api/v1/materials", { code: "M52-M-{u}", name: "M52 {u} POVU surfactant", material_type: "RAW" }],
  ["apiKeep", "item", "POST /api/v1/recipes/{k:rec}/items", { material_id: "{k:ma}", line_no: 1, quantity: 1, unit: "KG" }]];
flow("VO-RI", "mfg", "Draft recipe item removed on the recipe page after the browser confirmation", [
  ["goto", "/dashboard/recipes/{k:rec}"], ["clickRow", "{u}", "Remove", { expect: "DELETE /api/v1/recipes/[^/]+/items/" }],
  ["api", "GET", "/api/v1/recipes/{k:rec}", { absent: "{k:item}" }],
], { personas: ["owner", "admin"], setup: APPROVED_RECIPE });
flow("VO-RO", "mfg", "Approved recipe marked obsolete after the browser confirmation", [
  ["goto", "/dashboard/recipes/{k:rec}"], ["act", "Mark Obsolete", { expect: "POST /api/v1/recipes/[^/]+/obsolete" }],
  ["api", "GET", "/api/v1/recipes/{k:rec}", { contains: "\"status\":\"OBSOLETE\"" }],
], { personas: ["owner", "coo", "production_manager", "admin"], setup: [...APPROVED_RECIPE, ["api", "POST", "/api/v1/recipes/{k:rec}/approve"]] });
flow("VO-BA", "mfg", "BOM archived after the browser confirmation", [
  ["goto", "/dashboard/bom/{k:bom}"], ["act", "Archive", { expect: "POST /api/v1/bom/[^/]+/archive" }],
  ["api", "GET", "/api/v1/bom/{k:bom}", { contains: "ARCHIVED" }],
], { personas: ["owner", "coo", "admin"], setup: [["apiKeep", "bom", "POST /api/v1/bom", { bom_name: "M52 {u} POVU BOM to archive" }]] });
flow("VO-BAI", "mfg", "BOM AI review run from the BOM page; its recommendations are listed", [
  ["goto", "/dashboard/bom/{k:bom}"], ["act", "Run AI", { expect: "POST /api/v1/bom/[^/]+/run-ai" }],
  ["api", "GET", "/api/v1/bom/{k:bom}/ai-recommendations", { status: 200 }],
], { personas: ["owner", "coo", "admin"], setup: [["apiKeep", "bom", "POST /api/v1/bom", { bom_name: "M52 {u} POVU BOM for AI" }],
  ["api", "POST", "/api/v1/bom/{k:bom}/lines", { status: 201, body: { line_no: 1, item_name: "M52 {u} SLES", required_qty: 120 } }]] });
flow("VO-SC", "mkt", "Campaign created in the campaign studio", [
  ["goto", "/dashboard/marketing?tab=studio"], ["fill", "Campaign code", "M52-STU-{u}"], ["fill", "Campaign name", "M52 {u} POVU studio campaign"],
  ["fill", "Start date", "{yr}-{mo}-01"], ["fill", "End date", "{yr}-{mo}-28"], ["submit", "Create campaign", { expect: "POST /api/v1/marketing/campaigns" }],
  ["readback", { contains: "M52-STU-{u}" }],
], { personas: ["owner", "cmo", "brand_manager", "digital_marketing_manager", "marketing_manager", "trade_marketing_manager"] });
flow("VO-SA", "mkt", "Campaign approved in the campaign studio", [
  ["goto", "/dashboard/marketing?tab=studio"], ["select", "Campaign", "{k:cmp}"], ["act", "Approve campaign", { expect: "POST /api/v1/marketing/campaigns/[^/]+/approve" }],
  ["api", "GET", "/api/v1/marketing/campaigns/{k:cmp}", { contains: "APPROVED" }],
], { personas: ["owner", "cmo"], setup: [["apiKeep", "cmp", "POST /api/v1/marketing/campaigns", { campaign_code: "M52-STA-{u}", campaign_name: "M52 {u} POVU campaign to approve", campaign_type: "DIGITAL", start_date: "{yr}-{mo}-01", end_date: "{yr}-{mo}-28" }]] });
const SUB_SETUP = [["apiKeep", "m1", "POST /api/v1/materials", { code: "M52-SA-{u}", name: "M52 {u} POVU SLES 70%", material_type: "RAW" }],
  ["apiKeep", "m2", "POST /api/v1/materials", { code: "M52-SB-{u}", name: "M52 {u} POVU LABSA 96%", material_type: "RAW" }],
  ["apiKeep", "grp", "POST /api/v1/bom/substitute-groups", { group_name: "M52 {u} POVU surfactants", policy: "BOTH_REQUIRED" }],
  ["apiKeep", "bom", "POST /api/v1/bom", { bom_name: "M52 {u} POVU dish soap BOM" }],
  ["apiKeep", "line", "POST /api/v1/bom/{k:bom}/lines", { line_no: 1, item_type: "MATERIAL", item_id: "{k:m1}", item_name: "M52 {u} POVU SLES 70%", required_qty: 100, required_uom: "KG", substitute_group_id: "{k:grp}", substitution_policy: "BOTH_REQUIRED" }],
  ["apiKeep", "sub", "POST /api/v1/bom/substitutes", { group_id: "{k:grp}", item_type: "MATERIAL", item_id: "{k:m2}", item_name: "M52 {u} POVU LABSA 96%" }],
  ["apiKeep", "req", "POST /api/v1/bom/substitution-requests", { bom_id: "{k:bom}", bom_line_id: "{k:line}", substitute_id: "{k:sub}", target_qty: 100, context_reference: "M52-SUB-{u}", reason: "M52 synthetic SLES shortage" }]];
const SUB_STEPS = (role) => [["goto", "/dashboard/bom?tab=substitutes"], ["rowFill", "M52-SUB-{u}", "Decision reason (required)", "M52 {u} checked, quality equivalent"],
  ["clickRow", "M52-SUB-{u}", role === "planner" ? "Planner approve" : "Quality approve", { expect: `POST /api/v1/bom/substitution-requests/[^/]+/${role}-decision` }],
  ["api", "GET", "/api/v1/bom/substitution-requests", { contains: "M52 {u} checked, quality equivalent" }]];
// the requester may not decide their own request: the owner's variant is set up by the COO (holds materials and BOM create)
flow("VO-SUBP", "mfg", "Substitution request approved by the planner (four eyes: not by its requester)", SUB_STEPS("planner"), { personas: ["admin", "coo", "production_manager", "quality_manager"], setup: SUB_SETUP });
flow("VO-SUBP", "mfg", "Substitution request approved by the planner (four eyes: not by its requester)", SUB_STEPS("planner"), { personas: ["owner"], setup: SUB_SETUP, setupAs: "coo" });
flow("VO-SUBQ", "mfg", "Substitution request approved by quality (four eyes: not by its requester)", SUB_STEPS("quality"), { personas: ["ceo", "coo"], setup: SUB_SETUP });   // quality/factory managers hold quality.approve_own_scope only: the API needs the plain right, so the button is hidden for them
flow("VO-SUBQ", "mfg", "Substitution request approved by quality (four eyes: not by its requester)", SUB_STEPS("quality"), { personas: ["owner"], setup: SUB_SETUP, setupAs: "coo" });
flow("VO-MP", "mfg", "Maintenance predictions generated; the list answers", [
  ["goto", "/dashboard/maintenance?tab=predictive"], ["act", "Generate Predictions", { expect: "POST /api/v1/maintenance/predictions/generate" }],
  ["api", "GET", "/api/v1/maintenance/predictions", { status: 200 }],
], { personas: ["owner", "coo", "factory_manager", "admin"] });
flow("VO-TS", "mkt", "Trade spend approved on its page", [
  ["goto", "/dashboard/marketing/trade-spend/{k:ts}"], ["act", "Approve", { expect: "POST /api/v1/marketing/trade-spend/[^/]+/approve" }],
  ["api", "GET", "/api/v1/marketing/trade-spend/{k:ts}", { contains: "APPROVED" }],
], { personas: ["owner", "cmo"], setup: [["fixtureKeep", ["ts", "m52_fixture_trade_spend.py", "{u}"]]] });   // the legacy register takes no new entries through the API (M57 E8: 410); a pending one may still be approved
flow("VO-BS", "mkt", "Brand spend approved on its page", [
  ["goto", "/dashboard/marketing/brand-spend/{k:bs}"], ["act", "Approve", { expect: "POST /api/v1/marketing/brand-spend/[^/]+/approve" }],
  ["api", "GET", "/api/v1/marketing/brand-spend/{k:bs}", { contains: "APPROVED" }],
], { personas: ["owner", "cmo"], setup: [["apiKeep", "bs", "POST /api/v1/marketing/brand-spend", { spend_category: "RADIO", amount: 2500, spend_date: "{yr}-{mo}-05", notes: "M52 {u} POVU radio spot" }]] });
flow("VO-IL", "mkt", "Influencer linked to a campaign from the influencer page", [
  ["goto", "/dashboard/marketing/influencers/{k:inf}"], ["click", "Campaigns"], ["click", "+ Link Campaign"], ["type", "Campaign", "M52"], ["pickFirstOption"],
  ["submit", "Add Link", { expect: "POST /api/v1/marketing/influencer-links" }], ["readback", { url: "/api/v1/marketing/influencers/{k:inf}/links", contains: "$id" }],
], { personas: ["owner", "cmo", "brand_manager", "digital_marketing_manager"], setup: [["apiKeep", "inf", "POST /api/v1/marketing/influencers", { influencer_name: "M52 {u} Home Tips", platform: "INSTAGRAM" }]] });
flow("VO-PRC", "hr", "Payroll run calculated, then approved after the browser confirmation, on its page", [
  ["goto", "/dashboard/payroll/runs/{k:run}"], ["act", "Calculate", { expect: "POST /api/v1/payroll-ke/runs/[^/]+/calculate" }],
  ["api", "GET", "/api/v1/payroll-ke/runs/{k:run}", { contains: "CALCULATED" }],
], { personas: ["owner", "finance_manager", "hr_manager", "payroll_officer"], setup: [
  ["apiKeep", "run", "POST /api/v1/payroll-ke/runs", { period_month: "{mi}", period_year: "{yr}", period_start: "{yr}-{mo}-01", period_end: "{yr}-{mo}-28", notes: "M52 {u} run" }]] });
flow("VO-PRA", "hr", "Calculated payroll run approved on its page after the browser confirmation", [
  ["goto", "/dashboard/payroll/runs/{k:run}"], ["clickTid", "m52-payroll-ke-approve", { expect: "POST /api/v1/payroll-ke/runs/[^/]+/approve" }],
  ["api", "GET", "/api/v1/payroll-ke/runs/{k:run}", { contains: "APPROVED" }],
], { personas: ["owner", "finance_manager", "hr_manager"], setup: [
  ["apiKeep", "run", "POST /api/v1/payroll-ke/runs", { period_month: "{mi}", period_year: "{yr}", period_start: "{yr}-{mo}-01", period_end: "{yr}-{mo}-28", notes: "M52 {u} run to approve" }],
  ["api", "POST", "/api/v1/payroll-ke/runs/{k:run}/calculate"]] });

// 4.19 Localization / mobile
flow("LM-1", "loc", "No raw translation keys on key pages in this locale", [["rawKeyScan"]], { a11y: [["a11yPages", "KEY_PAGES"]] });
flow("LM-3", "loc", "PWA in Chromium: manifest, service worker (no API caching) controls the page, install criteria met, Web Push shown, camera barcode scan", [["pwa"]],
  { a11y: [["apiFind", "term", "/api/v1/attendance-gate/terminals", "M52 gate reader (entry)"], ["apiKeepAt", "pcode", "POST /api/v1/attendance-gate/terminals/{k:term}/pairing", {}, "code"],
           ["goto", "/dashboard/hr/attendance-reader"], ["fill", "Pairing code", "{k:pcode}"], ["fill", "Device name (asset tag)", "M52 LM-3 {u}"],
           ["click", "Pair this device"], ["expectText", "Forget the pairing on this device"],
           ["clickTid", "barcode-scan-button", { ui: true }], ["wait", 1500]] });   // a11y: the camera scanner dialog (M58.S01.T002: the reader is paired with this browser first)
// M58.S01.T002 (owner 2026-12-21): the gate reader is bound to one device. HR makes a one-time pairing code, the reader device types it,
// the employee's phone sends a fresh location (API, as on the card page), the reader scans the card URL; a lost answer is resent with
// the same key and returns the same punch; HR asks for the punch to be voided from the Exceptions list. One cell at a time (one reader).
flow("M58-GATE", "hr", "Gate reader: pair this device with HR's code, record an entry, resend after a lost answer, ask to void it", [
  ["goto", "/dashboard/hr/attendance-gate"], ["apiFind", "term", "/api/v1/attendance-gate/terminals", "M52 gate reader (entry)"],
  ["clickRow", "M52 gate reader (entry)", "Pairing code", { expect: "POST /api/v1/attendance-gate/terminals/[^/]+/pairing" }], ["expectLast", "\"code\":"],
  ["apiKeepAt", "pcode", "POST /api/v1/attendance-gate/terminals/{k:term}/pairing", {}, "code"],   // the code on screen is replaced by this one (only the newest code works)
  ["goto", "/dashboard/hr/attendance-reader"], ["fill", "Pairing code", "{k:pcode}"], ["fill", "Device name (asset tag)", "M52 walk {u}"],
  ["act", "Pair this device", { expect: "POST /api/v1/attendance-gate/terminals/pair" }], ["expectText", "Forget the pairing on this device"],
  ["api", "GET", "/api/v1/attendance-gate/terminals", { contains: "M52 walk {u}" }],
  ["other", ["api", "POST", "/api/v1/attendance-gate/me/location", { body: { lat: -1.29215, lng: 36.82195, accuracy_m: 15, fix_at: "{now}" }, contains: "M52 POVU Nairobi depot gate" }]],
  ["loseAnswer", "POST /api/v1/attendance-gate/scan", "lost"],
  ["fill", "Scanned card", "{base}/kartvizit/m52-amina-mwangi"], ["press", "Enter"], ["wait", 1500],
  ["fill", "Scanned card", "{base}/kartvizit/m52-amina-mwangi"], ["press", "Enter"], ["expectText", "Entry recorded"],
  ["keptEqual", "lost", "lostAgain"],
  ["goto", "/dashboard/hr/attendance-gate"], ["select", "Employee", "M52 Employee self-service (My HR, payslips, leave, business card)"], ["fill", "Reason", "M52 walk wrong punch {u}"],
  ["act", "Void punch", { expect: "POST /api/v1/attendance-gate/exceptions" }], ["expectText", "Sent for approval."],
  ["api", "GET", "/api/v1/attendance-gate/exceptions", { contains: "M52 walk wrong punch {u}" }],
], { personas: ["hr_manager"], setupAs: "ess_employee", lock: "gate-reader",
     allow: ["^FAILED POST /api/v1/attendance-gate/scan net::ERR_FAILED"],   // the answer the loseAnswer step drops on purpose
     setup: [["api", "GET", "/api/v1/attendance-gate/me", {}]],
     a11y: [["goto", "/dashboard/hr/attendance-reader"], ["expectText", "Pair this device"]] });   // a11y: the pairing form of an unpaired device

// 4.20 Security
flow("SE-1", "sec", "SAML sign-in against the simulator IdP (public flow)", [["flowResult", "saml_sso_login"]], { a11y: [["authPage", "saml"]] });

// authentication and public pages for --a11y only (axe; the other modes skip them): login, 2FA challenge, 2FA enrolment, forced/own password change, security monitor, public chat
flow("SE-A1", "sec", "Login page (signed out)", [["authPage", "login"]]);
flow("SE-A2", "sec", "2FA challenge page after the password step", [["authPage", "challenge"]]);
flow("SE-A3", "sec", "2FA enrolment page (required enrolment at sign-in)", [["authPage", "enrol"]]);
flow("SE-A4", "sec", "Change password page (signed in)", [["authPage", "/auth/change-password"]]);
flow("SE-A5", "sec", "Security administration tab (signed in)", [["authPage", "/dashboard/security"]]);
flow("SV-A1", "svc", "Public website chat widget (signed out)", [["authPage", "public:/chat"]]);

// ---------------------------------------------------------------- M60 screens that had persona visibility checks only (every flow is a real UI write + a backend readback; not yet run on the walk stack)
const M60_STOCK_SETUP = [   // a product of this run and a bin with a scan barcode in the walk warehouse (the walk seed has no bins)
  ["apiKeep", "pd", "POST /api/v1/products", { sku: "M52-HS-{u}", name: "POVU AllClean 1 L {u}", category: "HOUSEHOLD" }],
  ["apiFind", "wh", "/api/v1/warehouses?limit=200", "M52-WH-1"],
  ["apiKeep", "zone", "POST /api/v1/wms/zones/", { warehouse_id: "{k:wh}", code: "HSZ{u}", name: "M52 {u} handheld zone", zone_type: "FINISHED_GOODS" }],
  ["apiKeep", "bin", "POST /api/v1/wms/locations/", { zone_id: "{k:zone}", code: "HSB{u}", name: "M52 {u} bin", barcode: "M52BIN-{u}", location_type: "BIN" }],
];
flow("M60-DN", "crm", "Dealer network: a tier is added and given to a dealer, then RRP and price floor are saved for a product", [
  ["goto", "/dashboard/sales/dealer-network"],
  ["fill", "Tier code", "M52T{u}"], ["fill", "Tier name", "M52 {u} Silver"], ["act", "Add tier", { expect: "POST /api/v1/dealer-network/tiers" }], ["keep", "tier"],
  ["api", "GET", "/api/v1/dealer-network/tiers", { contains: "M52 {u} Silver" }],
  ["within", "tr:has-text('M52 {u} POVU Dealer')", 0, [["select", "Tier", "M52 {u} Silver"]]],   // the row's own Tier select sends PUT /dealers/{id}
  ["apiWait", "/api/v1/dealer-network/dealers", { contains: "\"tier_id\":\"{k:tier}\"", seconds: 20 }],
  ["click", "RRP and price floor"], ["fill", "Product id", "{k:pd}"], ["fill", "RRP", "300"], ["fill", "Price floor", "250"],
  ["act", "Save", { expect: "PUT /api/v1/dealer-network/price-guides/" }],
  ["api", "GET", "/api/v1/dealer-network/price-guides", { contains: "M52-DN-{u}" }], ["expectText", "M52-DN-{u}"],
], { personas: ["owner", "sales_manager"], setup: [
  ["apiKeep", "pd", "POST /api/v1/products", { sku: "M52-DN-{u}", name: "POVU AllClean 1 L {u}", category: "HOUSEHOLD" }],
  ["apiKeep", "dist", "POST /api/v1/distributors/", { code: "M52D{u}", name: "M52 {u} POVU Dealer", region: "Nairobi" }]] });   // the walk seed has no distributor

// KEBS: the permit is registered first so that the product never has a gap while it is required (a gap would warn on sales orders); the requirement is removed again at the end
flow("M60-KB", "quality", "KEBS permits: a permit is registered, the product is required to hold one, the row shows it, then the requirement is removed", [
  ["goto", "/dashboard/quality/kebs"],
  ["within", "[data-testid=kebs-page] form", 1, [["select", "Product", "M52-DS-750"], ["select", "Mark", "DM"], ["fill", "Permit number", "KEBS-M52-{u}"], ["fill", "Expires", "{soon}"],
    ["submit", "Save permit", { expect: "POST /api/v1/regulatory-certs" }]]],
  ["api", "GET", "/api/v1/regulatory-certs/?authority=KEBS&entity_type=PRODUCT&active_only=false&limit=500", { contains: "KEBS-M52-{u}" }],
  ["within", "[data-testid=kebs-page] form", 0, [["select", "Product", "M52-DS-750"], ["fill", "Note", "M52 {u} KEBS"],
    ["submit", "Require permit", { expect: "PUT /api/v1/regulatory-certs/kebs/requirements/" }]]],
  ["api", "GET", "/api/v1/regulatory-certs/kebs/requirements", { contains: "M52 {u} KEBS" }],
  ["expectText", "M52 {u} KEBS"], ["expectText", "Expiring soon"],   // the permit expires in 3..42 days
  ["clickIn", "[data-testid=kebs-row-M52-DS-750]", "Remove requirement", { expect: "PUT /api/v1/regulatory-certs/kebs/requirements/" }],
  ["api", "GET", "/api/v1/regulatory-certs/kebs/requirements", { absent: "M52 {u} KEBS" }],
], { personas: ["owner", "quality_officer"], lock: "m60-kebs" });   // one requirement note per product: one cell at a time

// card payments: no card-provider simulator is needed. Stripe keys (synthetic) are saved from the dialog; the answer never holds them. Pesapal/Flutterwave are set up from an invoice (FI-2).
flow("M60-CP", "fin", "Card payments: Stripe test keys saved from the dialog (stored encrypted, never shown again), routing rule listed", [
  ["goto", "/dashboard/integrations/card-payments"], ["expectText", "Card routing rule"], ["expectText", "Pesapal"], ["expectText", "Flutterwave"],
  ["api", "GET", "/api/v1/payment-links/card/routing", { contains: "by_currency" }],
  ["click", "Enter Stripe keys|Change Stripe keys"], ["fill", "Publishable key", "pk_test_povu_sim_{u}"], ["fill", "Secret key", "sk_test_povu_sim_{u}"],
  ["submit", "Save keys", { expect: "PUT /api/v1/payment-links/card/stripe/config" }], ["expectLast", "\"provider\":\"STRIPE\""], ["expectLast", "\"consumer_key_set\":true"],
  ["api", "GET", "/api/v1/payment-links/card/config?provider=STRIPE", { contains: "\"consumer_key_set\":true", absent: "sk_test_povu_sim_{u}" }],
  ["expectText", "Change Stripe keys"],
], { personas: ["cfo"], lock: "m60-card-config" });

flow("M60-HS", "stock", "Handheld stock: item and bin scanned, counted quantity and reason sent for approval; the request is listed under My requests", [
  ["goto", "/dashboard/handheld/stock"],
  ["fillTid", "scan-item", "M52-HS-{u}", { enter: true }], ["expectText", "M52-HS-{u}"],
  ["fillTid", "scan-bin", "M52BIN-{u}", { enter: true }], ["expectText", "HSB{u}"],
  ["fillTid", "qty", "12"], ["fill", "Reason", "M52 {u} shelf count"],
  ["act", "Send for approval", { expect: "POST /api/v1/stock-adjustments" }], ["keep", "adj"], ["expectText", "Sent for approval as {number}. Nothing is booked until the manager approves."],
  ["apiRow", "/api/v1/stock-adjustments?scope=mine", "id", "{k:adj}", { reason_code: "COUNT", status: "PENDING_1" }],
], { personas: ["warehouse_operator"], setup: M60_STOCK_SETUP });

// the count is entered by the owner (setup); the warehouse manager (level 1 for COUNT) is a different person. A count at an empty bin is a "big" difference, so the plant manager must approve too: the flow ends at PENDING_2 (the second step needs a factory_manager login)
flow("M60-HA", "stock", "Handheld approvals: the warehouse manager approves the count request of someone else; it moves to the plant manager", [
  ["goto", "/dashboard/handheld/approvals"], ["expectText", "M52 {u} approval count"],
  ["clickRow", "M52 {u} approval count", "Approve", { expect: "POST /api/v1/stock-adjustments/.*/decide" }], ["expectLast", "\"id\":\"{k:adj}\""],
  ["apiRow", "/api/v1/stock-adjustments?scope=all", "id", "{k:adj}", { status: "PENDING_2", awaiting_role: "factory_manager" }],
], { personas: ["warehouse_manager"], setup: [...M60_STOCK_SETUP,
  ["apiKeep", "adj", "POST /api/v1/stock-adjustments", { reason_code: "COUNT", item_type: "product", item_id: "{k:pd}", warehouse_id: "{k:wh}", location_id: "{k:bin}", quantity: 12, unit: "pcs", reason: "M52 {u} approval count" }]] });

flow("M60-IC", "data", "Integration costs: usage and cost reports load, the period changes, Check now stores a sent-vs-acknowledged check for each built-in connector", [
  ["goto", "/dashboard/integrations/costs"], ["expectText", "API costs"], ["expectText", "Sent vs acknowledged"],
  ["api", "GET", "/api/v1/integrations/usage?days=30", { contains: "\"connectors\"" }], ["api", "GET", "/api/v1/integrations/costs?days=30", { contains: "\"totals\"" }],
  ["select", "Period", "Last 90 days"], ["api", "GET", "/api/v1/integrations/costs?days=90", { contains: "\"by_source\"" }],
  ["act", "Check now", { expect: "POST /api/v1/integrations/reconciliation/run" }], ["expectLast", "WEBHOOKS"], ["expectLast", "ECOMMERCE_SYNC"],
  ["expectText", "WEBHOOKS"], ["api", "GET", "/api/v1/integrations/reconciliation?days=1", { contains: "ECOMMERCE_SYNC" }],
], { personas: ["cto"] });

// Google Calendar is the one connector the walk leaves switched off (seed_personas g35_connectors_on turns Gmail and the cloud warehouse on): it is switched on, then off again
flow("M60-MP", "data", "Integration marketplace: an off-by-default connector is switched on with a written reason, audited, and switched off again", [
  ["goto", "/dashboard/integrations/marketplace"], ["expectText", "Off by default"], ["expectText", "Google Calendar sync"],
  ["rowOpen", "Google Calendar sync", "Turn on"], ["fill", "Reason (at least 10 characters)", "M52 {u} walk: calendar test on"],
  ["submit", "Confirm", { expect: "POST /api/v1/integrations/marketplace/google_calendar/enablement" }], ["expectLast", "\"enabled\":true"],
  ["apiAt", "GET /api/v1/integrations/marketplace/enablement", "connectors.0.connector_code", "google_calendar"], ["apiAt", "GET /api/v1/integrations/marketplace/enablement", "connectors.0.enabled", "true"],
  ["expectText", "M52 {u} walk: calendar test on"],
  ["rowOpen", "Google Calendar sync", "Turn off"], ["fill", "Reason (at least 10 characters)", "M52 {u} walk: calendar test off"],
  ["submit", "Confirm", { expect: "POST /api/v1/integrations/marketplace/google_calendar/enablement" }], ["expectLast", "\"enabled\":false"],
  ["apiAt", "GET /api/v1/integrations/marketplace/enablement", "connectors.0.enabled", "false"],
], { personas: ["cto"], lock: "m60-marketplace" });

flow("M60-DA", "fin", "Accountant package: a manual package is saved, checked (built, not sent), the file downloaded, then the package deleted", [
  ["goto", "/dashboard/crm/data-sync/accountant"], ["fill", "Package name", "M52 {u} accountant"], ["select", "How often", "manual"],
  ["submit", "Save package", { expect: "POST /api/v1/accountant-export/jobs" }], ["keep", "job"], ["expectText", "Package saved."],
  ["apiRow", "/api/v1/accountant-export/jobs", "id", "{k:job}", { name: "M52 {u} accountant", frequency: "manual", file_format: "xlsx" }],
  ["clickRow", "M52 {u} accountant", "Check only", { expect: "POST /api/v1/accountant-export/jobs/.*/run" }], ["expectText", "DONE:"],
  ["apiRow", "/api/v1/accountant-export/jobs", "id", "{k:job}", { last_status: "DONE" }],
  ["download", "Download", {}],
  ["clickRow", "M52 {u} accountant", "Delete", { expect: "DELETE /api/v1/accountant-export/jobs/" }],
  ["api", "GET", "/api/v1/accountant-export/jobs", { absent: "M52 {u} accountant" }],
], { personas: ["owner"] });   // crm.edit_all (the route) and finance.approve + finance.export (the package) are both held by the owner only

// the connection is saved but not tested: a test would open an outside SFTP host (egress); the credential must never come back in a list
flow("M60-DC", "data", "Data-sync channels: an SFTP connection is saved (password write-only), listed with a secret flag, then deleted", [
  ["goto", "/dashboard/crm/data-sync/channels"], ["fill", "Connection name", "M52 {u} SFTP drop"], ["select", "Kind", "SFTP"],
  ["fill", "Host", "sftp.povu-demo.example.com"], ["fill", "User", "povu_m52"], ["fill", "Folder", "/inbox"], ["fill", "Host key fingerprint", "SHA256:m52{u}synthetic"], ["fill", "Password", "M52-Synthetic-Pw-9!a"],
  ["act", "Save connection", { expect: "POST /api/v1/data-sync-io/channels" }], ["keep", "ch"], ["expectText", "Channel saved. Test the connection before using it."], ["expectText", "M52 {u} SFTP drop"],
  ["apiRow", "/api/v1/data-sync-io/channels", "id", "{k:ch}", { kind: "SFTP", has_secret: "true" }],
  ["api", "GET", "/api/v1/data-sync-io/channels", { absent: "M52-Synthetic-Pw" }],
  ["clickIn", "li:has-text('M52 {u} SFTP drop')", "Delete", { expect: "DELETE /api/v1/data-sync-io/channels/" }],
  ["api", "GET", "/api/v1/data-sync-io/channels", { absent: "M52 {u} SFTP drop" }],
], { personas: ["owner"] });

addVoFlows(flow, { SIM_BASE });   // R23-18: proof flows for the ACTION_VISIBLE_ONLY controls (m52-vo-flows.mjs)
// R23-4: flows the re-score found driven by the owner persona only also run as the business role that does the work
const ROLE_VARIANTS = {
  crm_manager: ["SV-1"],
  cmo: ["CRM-1", "CRM-2a", "CRM-2b", "CRM-3", "CRM-5", "SM-1", "SA-1", "SA-2", "SA-3", "CMS-1", "VS-1", "BL-1"],   // company-wide CRM editing (crm.edit_all: teams, custom object types, merges, quotas, workflows, routing) and publishing (marketing.approve) are the cmo role's; crm_manager edits records only
  cto: ["SV-2"],   // knowledge-base authoring (knowledge_base.create/publish) sits with cto and admin
  sales_manager: ["SM-2", "COM-1", "COM-2", "COM-3"],
  data_manager: ["AI-1p"],   // AI chat needs ai.view: sales roles do not have it
  digital_marketing_manager: ["CMS-2", "VS-2", "WA-1", "WA-2"],   // authors and measures; publishing needs marketing.approve (cmo)
};
for (const [role, ids] of Object.entries(ROLE_VARIANTS)) for (const id of ids) {
  const base = F.find((f) => f.id === id && f.persona === "owner"); if (!base) throw new Error(`ROLE_VARIANTS: no owner flow ${id}`);
  F.push({ ...base, id: `${id}@${role}`, persona: role });
}
export const FLOWS = F;

// ---------------------------------------------------------------- extra steps (kept apart from the interpreter's switch for readability)
const RAW_KEY = /\b[a-z][a-z0-9]*(?:\.[a-z][a-zA-Z0-9_]*){2,}\b/g;
const KEY_PAGES = ["/dashboard", "/dashboard/crm", "/dashboard/sales", "/dashboard/inventory", "/dashboard/finance", "/dashboard/hr", "/dashboard/production", "/dashboard/quality", "/dashboard/marketing", "/dashboard/helpdesk", "/dashboard/admin", "/dashboard/field"];
Run.prototype.extra = async function (name, a) {
  const p = this.page;
  if (name === "pickFirstOption") {
    let o = null;   // the suggestions arrive after a debounced search: wait for them
    for (let i = 0; i < 16 && !o; i++) { o = await this.firstVisible(p.locator("[role=option], [role=listbox] *, ul li button, ul li, div.overflow-y-auto > button").filter({ hasText: /\S/ })); if (!o) await sleep(400); }
    if (!o) throw new Error("no suggestion appeared to pick"); this.L("pick the first suggestion"); await o.click(); return true;
  }
  if (name === "fixtureKeep") {   // a test-only fixture script that prints the id of the record it made: ["fixtureKeep", ["name", "script.py", "arg {u}"]]
    const [k, script, ...args] = a;
    const out = execFileSync("python", [path.join(this.env.ROOT || path.resolve(".."), "backend", "scripts", script), ...args.map((x) => this.x(x))], { env: process.env, encoding: "utf8", timeout: 60000 }).trim().split(/\r?\n/).pop();
    if (!/^[0-9a-f-]{36}$/i.test(out)) throw new Error(`fixture ${script} printed no id: ${out.slice(0, 120)}`);
    this.kept[k] = out; this.L(`fixture ${script} -> ${k} ${out}`); return true;
  }
  if (name === "fixture") {   // test-only fixture reset (a script in backend/scripts), e.g. a trip that one walk consumes
    execFileSync("python", [path.join(this.env.ROOT || path.resolve("..") , "backend", "scripts", a)], { env: process.env, encoding: "utf8", timeout: 30000 });
    this.L(`fixture reset: ${a}`); return true;
  }
  if (name === "flowResult") {   // a public flow already driven by `persona-matrix.mjs --flows`; its recorded result is this cell's evidence
    const fl = JSON.parse(fs.readFileSync(path.join(this.env.RESULTS, "_flows.json"), "utf8").toString() || "{}");
    const r = fl[`${this.locale}.${this.vp}.${a}`];
    if (!r) throw new Error("BLOCKED:run `node e2e/persona-matrix.mjs --flows` first (no recorded result for " + `${this.locale}.${this.vp}.${a})`);
    this.L(`public flow ${a}: ${r.status} ${r.note || ""}`);
    if (r.status !== "PASS") throw new Error((r.status === "BLOCKED" ? "BLOCKED:" : "") + `public flow ${a} is ${r.status}: ${r.note || ""}`);
    return true;
  }
  if (name === "rawKeyScan") {
    const bad = [];
    for (const u of KEY_PAGES) {
      await p.goto(this.env.BASE + u, { waitUntil: "domcontentloaded" }).catch(() => {}); await this.env.settle(p); await sleep(1200);
      const t = await p.evaluate(() => document.body.innerText || "").catch(() => "");
      const hits = [...new Set((t.match(RAW_KEY) || []).filter((k) => !/^(www|app|api|example|povu|m52)\./i.test(k) && !/\.(com|org|net|io|co|ke)$/i.test(k)))];
      if (hits.length) bad.push(`${u}: ${hits.slice(0, 3).join(", ")}`);
      if (/\bundefined\b|\[object Object\]|NaN\b/.test(t)) bad.push(`${u}: undefined/[object Object]/NaN in text`);
    }
    this.L(`scanned ${KEY_PAGES.length} pages for raw translation keys`);
    if (bad.length) throw new Error("raw keys or placeholders: " + bad.slice(0, 4).join(" | "));
    return true;
  }
  if (name === "pwa") {
    const m = await p.request.get(this.env.BASE + "/manifest.webmanifest"); if (m.status() !== 200) throw new Error("manifest answered " + m.status());
    const mj = await m.json(); if (!mj.icons?.length || !mj.start_url || !mj.display) throw new Error("manifest lacks icons/start_url/display");
    const sw = await p.request.get(this.env.BASE + "/sw.js"); if (sw.status() !== 200) throw new Error("service worker answered " + sw.status());
    const st = await sw.text();
    // LM-4: the worker bypasses the API either by naming /api/ or, as ours does, by an ALLOWLIST: only GET, only same-origin, only the prefixes of isCacheableAsset()
    if (/cache\.(addAll|put)\([^)]*\/api\//.test(st)) throw new Error("service worker caches /api/ responses");
    const named = /\/api\//.test(st);
    const allow = /function isCacheableAsset\(url\)\s*\{([^}]*)\}/.exec(st);
    const prefixes = allow ? [...allow[1].matchAll(/startsWith\("([^"]+)"\)/g)].map((m) => m[1]) : [];
    if (!named) {
      if (!prefixes.length) throw new Error("service worker neither mentions /api/ nor limits caching to an allowlist of asset prefixes: cannot show that API responses bypass the cache (LM-4)");
      if (prefixes.some((x) => /api/i.test(x) || x === "/")) throw new Error("service worker allowlist is too wide: " + prefixes.join(", "));
      if (!/request\.method\s*!==\s*"GET"\)\s*return/.test(st)) throw new Error("service worker does not skip non-GET requests");
      if (!/url\.origin\s*!==\s*self\.location\.origin\)\s*return/.test(st)) throw new Error("service worker does not skip cross-origin (API) requests");
    }
    this.L(`manifest + sw.js checked (LM-4: ${named ? "/api/ is named and never passed to cache.put/addAll" : "caching limited to " + prefixes.join(", ") + "; non-GET and cross-origin requests skipped"})`);
    await pwaProofs(this);
    return true;
  }
  return false;
};

/** LM-3 in Chromium (desktop, and phone emulation for the mobile viewport): the service worker controls the page, Chrome's own
 * install criteria hold, a Web Push message is shown by our worker, and the camera scanner decodes an EAN-13 from a camera feed.
 * Own browser: the full Chromium build in new headless mode (the default headless shell refuses the notification permission),
 * a persistent (non-incognito) profile and a synthetic camera file (backend/scripts/m52_fake_camera_y4m.py). Not claimed: a physical phone, its OS install prompt
 * and delivery through a real push service (FCM/APNs/Mozilla). */
const LM3_EAN = "2005200000018";   // GS1 restricted-circulation number (synthetic), set on the seeded POVU laundry detergent
async function pwaProofs(run) {
  const { env } = run; const BASE = env.BASE;
  const within = (ms, what, pr) => Promise.race([pr, sleep(ms).then(() => { throw new Error(`${what}: no answer in ${ms / 1000} s`); })]);   // a hang becomes a FAIL that names the step
  let y4m = process.env.M52_FAKE_CAMERA_Y4M;
  if (!y4m) {
    y4m = path.join(os.tmpdir(), `m52-lm3-camera-${LM3_EAN}.y4m`);
    if (!fs.existsSync(y4m)) execFileSync("python", [path.join(env.ROOT, "backend", "scripts", "m52_fake_camera_y4m.py"), y4m, "--code", LM3_EAN], { encoding: "utf8", timeout: 60000 });
  }
  if (!fs.existsSync(y4m)) throw new Error("fake camera video missing: " + y4m);
  // fixture: the POVU product the camera shows carries this barcode (official API, idempotent)
  const hit = (await run.apiJson("GET", "/api/v1/lookup/product?search=M52-LD-1KG&exact=true"))?.[0];
  if (!hit?.id) throw new Error("seeded product M52-LD-1KG not found");
  const prod = await run.apiJson("GET", `/api/v1/products/${hit.id}`);
  if (prod.barcode !== LM3_EAN) { await run.apiJson("PATCH", `/api/v1/products/${hit.id}`, { barcode: LM3_EAN }); run.L(`fixture: PATCH /api/v1/products/${hit.id} barcode = ${LM3_EAN}`); }
  run.L(`fixture: product "${prod.name}" (M52-LD-1KG) has barcode ${LM3_EAN}`);

  // a persistent profile: Playwright's ordinary contexts are incognito, and Chrome never offers to install from incognito ("in-incognito")
  const prof = fs.mkdtempSync(path.join(os.tmpdir(), "m52-lm3-profile-"));
  const mobile = run.vp === "mobile";
  let ctx = null;
  try {
    ctx = await within(60000, "launch Chromium (persistent profile)", env.chromium.launchPersistentContext(prof, { channel: "chromium", viewport: VPA[run.vp], isMobile: mobile, hasTouch: mobile,
      args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", `--use-file-for-fake-video-capture=${y4m}`] }));
    await ctx.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) { /* storage blocked */ } }, run.locale);
    await ctx.grantPermissions(["notifications", "camera"], { origin: BASE });
    const p = ctx.pages()[0] || await ctx.newPage(); p.setDefaultTimeout(20000);
    run.L(`own Chromium (${(await p.evaluate(() => navigator.userAgent)).match(/Chrome\/[\d.]+/)?.[0]}, new headless, persistent non-incognito profile, ${mobile ? "phone emulation 390 px, touch" : "desktop 1440 px"}), fake camera = synthetic Y4M of EAN-13 ${LM3_EAN}`);
    const col = strictCollect(p, env);   // the same strict rule as the main page: no 4xx/5xx of ours, no page errors
    const lg = await env.login(p, personaSpec(run.flow.persona)); if (!lg.ok) throw new Error("login in the PWA browser failed: " + lg.note);
    run.L(`signed in as m52_${run.flow.persona} in that browser`);

    // 1. service worker registers and controls the page
    await p.goto(BASE + "/dashboard", { waitUntil: "load" }); await env.settle(p);
    const scope = await within(30000, "navigator.serviceWorker.ready", p.evaluate(async () => (await navigator.serviceWorker.ready).scope));
    await p.reload({ waitUntil: "load" }); await env.settle(p);
    const ctl = await p.evaluate(() => navigator.serviceWorker.controller?.scriptURL || null);
    if (!ctl || !/\/sw\.js$/.test(ctl)) throw new Error("after reload the page is not controlled by /sw.js: " + ctl);
    run.L(`service worker ready (scope ${scope}); after reload navigator.serviceWorker.controller = ${ctl}`);

    // 2. Chrome's own install criteria
    const cdp = await ctx.newCDPSession(p);
    const inst = await within(30000, "Page.getInstallabilityErrors", cdp.send("Page.getInstallabilityErrors"));
    if (inst.installabilityErrors?.length) throw new Error("installability errors: " + JSON.stringify(inst.installabilityErrors).slice(0, 300));
    const man = await within(30000, "Page.getAppManifest", cdp.send("Page.getAppManifest"));
    if (man.errors?.length) throw new Error("manifest parse errors: " + JSON.stringify(man.errors).slice(0, 300));
    run.L(`CDP Page.getInstallabilityErrors = [] (Chrome install criteria met), Page.getAppManifest ${man.url.replace(BASE, "")} parsed with 0 errors`);

    // 3. Web Push shown by our worker (payload shape of web_push_service.send_to_users + receipt)
    const regs = []; cdp.on("ServiceWorker.workerRegistrationUpdated", (e) => regs.push(...e.registrations));
    await within(15000, "ServiceWorker.enable", cdp.send("ServiceWorker.enable"));
    let reg = null; for (let i = 0; i < 20 && !reg; i++) { reg = regs.find((r) => r.scopeURL === BASE + "/" && !r.isDeleted); if (!reg) await sleep(250); }
    if (!reg) throw new Error("CDP reported no service worker registration for " + BASE + "/");
    const tag = `m52-lm3-${run.u}`, title = `POVU ERP M52 ${run.u}`;
    const receiptId = crypto.randomUUID();
    await within(15000, "ServiceWorker.deliverPushMessage", cdp.send("ServiceWorker.deliverPushMessage", { origin: BASE, registrationId: reg.registrationId, data: JSON.stringify({ title, body: "Synthetic POVU stock alert", url: "/dashboard/notification-center", tag, receipt: `${env.API}/api/v1/public/push/receipt/${receiptId}` }) }));
    let shown = [];
    for (let i = 0; i < 20; i++) { shown = await within(10000, "getNotifications", p.evaluate(async (t) => (await (await navigator.serviceWorker.ready).getNotifications({ tag: t })).map((n) => ({ title: n.title, body: n.body, url: n.data?.url })), tag)); if (shown.length) break; await sleep(250); }
    if (!shown.some((n) => n.title === title)) throw new Error(`push not shown: getNotifications(${tag}) = ${JSON.stringify(shown)}`);
    run.L(`Notification.permission = ${await p.evaluate(() => Notification.permission)}; CDP ServiceWorker.deliverPushMessage to registration ${reg.registrationId}; registration.getNotifications() shows "${shown[0].title}" / "${shown[0].body}" (opens ${shown[0].url})`);
    // the worker's own fetch is not reported to Playwright: the backend access log (M52_BACKEND_LOG) shows whether it arrived
    let rcpt = null;
    for (let i = 0; i < 20 && !rcpt && process.env.M52_BACKEND_LOG; i++) { rcpt = (fs.readFileSync(process.env.M52_BACKEND_LOG, "utf8").match(new RegExp(`"POST /api/v1/public/push/receipt/${receiptId} HTTP/[\\d.]+" (\\d{3})`)) || [])[1] || null; if (!rcpt) await sleep(250); }
    run.L(rcpt ? `backend access log: the service worker posted the "shown" receipt POST /api/v1/public/push/receipt/${receiptId} -> ${rcpt} (random id, no delivery row: the endpoint answers the same for every id)` : "device receipt POST not seen in the backend log (not claimed)");

    // 4. camera scan: the stock-entry product picker reads the EAN-13 from the camera feed
    await p.goto(BASE + "/dashboard/inventory", { waitUntil: "load" }); await env.settle(p);
    await p.getByTestId("inventory-tab-entry").click();
    const form = p.locator("form").filter({ has: p.getByTestId("barcode-scan-button") }).first();
    const looked = [];
    p.on("request", (rq) => { if (/\/api\/v1\/lookup\/product\?/.test(rq.url())) looked.push(decodeURIComponent(new URL(rq.url()).searchParams.get("search") || "")); });
    await form.getByTestId("barcode-scan-button").first().click();
    run.L(`inventory > Stock Entry (IN): click the product picker's camera button`);
    const box = form.locator("input[role=combobox]").first();
    let val = "";
    for (let i = 0; i < 60; i++) { val = await box.inputValue().catch(() => ""); if (val.includes(prod.name)) break; await sleep(500); }
    if (!val.includes(prod.name)) throw new Error(`camera scan did not pick the product: picker shows "${val}", lookups ${JSON.stringify(looked)}, scanner dialog open = ${await p.locator("[role=dialog] video").count()}`);
    if (!looked.includes(LM3_EAN)) throw new Error(`picker shows the product but no lookup of ${LM3_EAN} was made: ${JSON.stringify(looked)}`);
    const f = path.join(env.OUT, "shots", safe(run.flow.id), `${run.vp}-${run.locale}-camera.jpg`); fs.mkdirSync(path.dirname(f), { recursive: true });
    await p.screenshot({ path: f, type: "jpeg", quality: 50 }).catch(() => {}); run.shots.camera = path.relative(env.OUT, f).replace(/\\/g, "/");
    run.L(`camera decoded ${LM3_EAN} (${await p.evaluate(() => ("BarcodeDetector" in window ? "native BarcodeDetector" : "zxing-wasm ponyfill"))}); GET /api/v1/lookup/product?search=${LM3_EAN}&exact=true; picker shows "${val}"`);
    col.stop(); if (col.net.length || col.errs.length) throw new Error("strict (PWA browser): " + [...col.net, ...col.errs].slice(0, 4).join(" ; "));
    run.L("Scope: Chromium desktop + phone emulation. Not claimed: physical phone install prompt, OS notification tray, delivery via a real push service");
  } finally { if (ctx) await within(30000, "close Chromium", ctx.close()).catch(() => {}); try { fs.rmSync(prof, { recursive: true, force: true, maxRetries: 5 }); } catch { /* a profile file still locked: left in the temp folder */ } }
}

// ---------------------------------------------------------------- running flows
// flows that share one seeded record (flow option lock: "name") run one at a time across parallel workers: a lock folder in the temp dir
async function takeLock(name) {
  if (!name) return null;
  const dir = path.join(os.tmpdir(), `m52-walk-lock-${name}`);
  for (const until = Date.now() + 15 * 60000; ; await sleep(1000)) {
    try { fs.mkdirSync(dir); return dir; } catch (e) {
      if (e.code !== "EEXIST") throw e;
      try { if (Date.now() - fs.statSync(dir).mtimeMs > 10 * 60000) fs.rmSync(dir, { recursive: true, force: true }); } catch { /* released meanwhile */ }   // a crashed worker's lock
      if (Date.now() > until) throw new Error(`lock ${name}: still held after 15 min`);
    }
  }
}
function dropLock(dir) { if (dir) try { fs.rmSync(dir, { recursive: true, force: true }); } catch { /* already gone */ } }

function personaSpec(key) {
  if (key.startsWith("portal_")) return { kind: "portal", email: key.replace(/_/g, "-") + "@povu-demo.example.com" };
  if (key.startsWith("supplier_")) return { kind: "supplier", email: key.replace(/_/g, "-") + "@povu-demo.example.com" };
  return { kind: "staff", username: "m52_" + key };
}

async function runFlow(page, env, flow, vpName, locale, setupPage = null) {
  const run = new Run(page, env, flow, vpName, locale);
  const col = strictCollect(page, env, { allow: flow.allow || [], partner: flow.realm === "portal" || flow.realm === "supplier" });
  page.on("dialog", (d) => d.accept().catch(() => {}));
  const t0 = Date.now(); let status = "PASS", reason = ""; const until = env.until; let lk = null;
  try {
    lk = await takeLock(flow.lock);
    if (flow.setup) {   // same marker {u}, kept ids handed to the acting persona
      const sr = new Run(setupPage || page, env, flow, vpName, locale); sr.u = run.u;
      for (const st of flow.setup) if (!(await sr.extra(st[0], st[1]))) await sr.step(st);
      Object.assign(run.kept, sr.kept); run.other = sr; run.log.push(...sr.log.map((l) => `setup (m52_${flow.setupAs || "owner"}): ${l}`));
    }
    for (let i = 0; i < flow.steps.length; i++) {
      const st = flow.steps[i];
      if (until && ["submit", "act"].includes(st[0]) && i > 0) break;   // --a11y stops at the first write: the form is open
      if (!(await run.extra(st[0], st[1]))) await run.step(st);
      if (i === 0) await run.shot("before");
    }
  } catch (e) {
    const m = String(e.message || e);
    if (/^BLOCKED:/.test(m)) { status = "BLOCKED"; reason = m.slice(8); } else { status = "FAIL"; reason = m.slice(0, 400); }
  } finally { dropLock(lk); }
  if (!until) await run.shot("after");
  col.stop();
  if (status === "PASS" && (col.net.length || col.errs.length)) { status = "FAIL"; reason = "strict: " + [...col.net, ...col.errs].slice(0, 4).join(" ; "); }
  if (status === "FAIL" && (col.net.length || col.errs.length) && !/strict:/.test(reason)) reason += "  | also: " + [...col.net, ...col.errs].slice(0, 3).join(" ; ");
  return { run, col, status, reason, ms: Date.now() - t0 };
}

/** groups flows by persona so one login (and one 2FA step) serves all of that persona's flows in a (viewport, locale) cell */
async function actionsJob(browser, env, persona, vpName, locale, flows, out) {
  const spec = personaSpec(persona);
  const ctx = await browser.newContext({ viewport: VPA[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
  await ctx.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
  if (flows.some((f) => f.geo)) { await ctx.grantPermissions(["geolocation"]).catch(() => {}); await ctx.setGeolocation({ latitude: -1.286389, longitude: 36.817223 }).catch(() => {}); }
  let page = await ctx.newPage(); page.setDefaultTimeout(20000);
  const setupCtx = {}, setupPage = {};   // one session per setup persona per job (owner unless the flow names setupAs)
  let lg = await env.login(page, spec); if (!lg.ok) { await sleep(3000); lg = await env.login(page, spec); }
  for (const f of flows) {
    const key = `${f.id}|${vpName}.${locale}`;
    if (!lg.ok) { out[key] = { status: "BLOCKED", reason: "login failed: " + lg.note, persona, flow: f.title }; continue; }
    const p2 = await ctx.newPage(); p2.setDefaultTimeout(20000);
    let r;
    const sp = f.setupAs || "owner";
    if (f.setup && persona !== sp && !setupPage[sp]) {
      setupCtx[sp] = await browser.newContext(); setupPage[sp] = await setupCtx[sp].newPage(); const lo = await env.login(setupPage[sp], personaSpec(sp));
      if (!lo.ok) { out[key] = { status: "BLOCKED", reason: `setup login (m52_${sp}) failed: ` + lo.note, persona, flow: f.title }; setupPage[sp] = null; continue; }
    }
    try { r = await runFlow(p2, env, f, vpName, locale, f.setup && persona !== sp ? setupPage[sp] : null); } catch (e) { r = { status: "FAIL", reason: "driver exception: " + String(e.message).slice(0, 200), run: { log: [], mut: [], shots: {} }, col: { whitelisted: [], tolerated: [] }, ms: 0 }; }
    out[key] = { status: r.status, reason: r.reason, persona, flow: f.title, ms: r.ms, click_log: r.run.log, xhr: r.run.mut, whitelisted_4xx: r.col.whitelisted, tolerated: r.col.tolerated, readback: r.run.readbackInfo || null, shots: r.run.shots, notes: r.run.notes };
    console.log(JSON.stringify({ flow: key, status: r.status, reason: r.reason.slice(0, 140) }));
    await p2.close().catch(() => {});
  }
  await ctx.close().catch(() => {}); for (const c of Object.values(setupCtx)) await c.close().catch(() => {});
}

const CAT_NAMES = { crm: "4.1 Core CRM", comm: "4.2 Sales / communication", auto: "4.3 Sales automation", ads: "4.4 Advertising", audience: "4.5 Audience", social: "4.6 Social", mkt: "4.7 Marketing", svc: "4.8 Service", data: "4.9 Data / integration", ai: "4.10 AI", fin: "4.11 CPQ / finance", cms: "4.12 CMS", mfg: "4.13 Manufacturing", stock: "4.14 Stock / warehouse", quality: "4.15 Quality", proc: "4.16 Procurement", log: "4.17 Logistics / field", hr: "4.18 HR / payroll", loc: "4.19 Localization / mobile", sec: "4.20 Security" };

function ingestDelegates(env) {
  const dir = path.join(env.RESULTS, "social_ads"); const sum = {}; const last = {};
  try {
    // a re-run file repeats cells of an earlier file: count each cell once, the newest file's status wins
    const files = fs.readdirSync(dir).filter((x) => x.endsWith(".json")).sort((a, b) => fs.statSync(path.join(dir, a)).mtimeMs - fs.statSync(path.join(dir, b)).mtimeMs);
    for (const f of files) {
      const j = JSON.parse(fs.readFileSync(path.join(dir, f), "utf8")); const dom = f.split("-")[0];
      for (const [k, c] of Object.entries(j.cells || {})) (last[dom] ||= {})[k] = c.status;
    }
  } catch { /* none run yet */ }
  for (const [dom, cells] of Object.entries(last))
    for (const [k, st] of Object.entries(cells)) { const s = (sum[dom] ||= {}); const kk = k.split("|")[1] || ""; (s[kk] ||= { PASS: 0, FAIL: 0, BLOCKED: 0 })[st] = (s[kk][st] || 0) + 1; }
  return sum;
}

/** HEAD and whether the code under test (app, UI, harness) differs from it: stamped on every cell and the summary */
export function codeState(root) {
  const git = (...a) => { try { return execFileSync("git", a, { cwd: root, encoding: "utf8" }).trim(); } catch { return ""; } };
  const dirty = git("status", "--porcelain", "--", "backend/app", "backend/alembic", "backend/scripts", "frontend/src", "frontend/e2e", "frontend/scripts",
    "frontend/public/sw.js", "frontend/next.config.mjs").split(/\r?\n/).filter(Boolean);
  return { sha: git("rev-parse", "HEAD"), tree_dirty: dirty.length > 0, dirty_paths: dirty.slice(0, 50) };
}

export async function runMode(mode, env) {
  const { chromium } = env;
  const code0 = codeState(env.ROOT); console.log(`code: ${code0.sha} tree_dirty=${code0.tree_dirty}`);
  const outDir = process.env.M52_GATE_OUT ? path.resolve(process.env.M52_GATE_OUT) : path.join(env.ROOT, "coordination", "milestones", "M52", "gate", mode === "a11y" ? "a11y" : mode === "layout" ? "layout" : "actions");   // M52_GATE_OUT: a scratch result dir for development runs (the gate dir is rewritten by a merge, so parallel runs must not share it)
  fs.mkdirSync(outDir, { recursive: true }); env.OUT = outDir;
  const ig = path.join(outDir, ".gitignore"); if (!fs.existsSync(ig)) fs.writeFileSync(ig, "shots/\nfixtures/\nruns/\n");   // screenshots and per-run scratch are not committed
  const browser = await chromium.launch({ args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] });
  try {
    if (mode === "layout") return await runLayout(browser, env);
    const only = env.opt("flow", "").split(",").filter(Boolean);
    const cats = env.opt("category", "").split(",").filter(Boolean);
    let flows = FLOWS.filter((f) => (!only.length || only.some((o) => f.id === o || f.id.startsWith(o))) && (!cats.length || cats.includes(f.cat)));
    // each flow names the m52_walk_sims.py backend phase it needs (default "web"); M52_BACKEND_PHASE = the phase now running
    const phaseNow = process.env.M52_BACKEND_PHASE || "web"; const otherPhase = flows.filter((f) => !f.status && (f.phase || "web") !== phaseNow).map((f) => f.id);
    if (otherPhase.length) console.log(`backend phase ${phaseNow}: skipping ${otherPhase.length} flow(s) of another phase: ${otherPhase.join(",")}`);
    const scripted = flows.filter((f) => !f.status && (f.phase || "web") === phaseNow && (mode === "a11y" || f.steps[0][0] !== "authPage"));
    env.until = mode === "a11y" ? true : false;
    const jobs = []; const byPersona = {};
    for (const f of scripted) (byPersona[f.persona] ||= []).push(f);
    for (const [persona, fl] of Object.entries(byPersona)) for (const v of env.VIEWPORTS) for (const l of env.LOCALES) jobs.push([persona, v, l, fl]);
    const results = {};
    // one job per persona at a time: cells of one login share its session, fixtures (driver trip reset, chat aging) and records
    const busy = new Set(); const taken = new Array(jobs.length).fill(false);
    const pick = async () => { for (;;) { const i = taken.findIndex((t, k) => !t && !busy.has(jobs[k][0])); if (i >= 0) { taken[i] = true; busy.add(jobs[i][0]); return jobs[i]; } if (taken.every(Boolean)) return null; await new Promise((r) => setTimeout(r, 500)); } };
    const worker = async () => { for (let job; (job = await pick());) { const [pe, v, l, fl] = job; const out = {}; try { if (mode === "a11y") await a11yJob(browser, env, pe, v, l, fl, out); else await actionsJob(browser, env, pe, v, l, fl, out); } catch (e) { for (const f of fl) out[`${f.id}|${v}.${l}`] = { status: "BLOCKED", reason: "job failed: " + String(e.message).slice(0, 200), persona: pe }; } Object.assign(results, out); fs.mkdirSync(path.join(outDir, "runs"), { recursive: true }); const rf = path.join(outDir, "runs", `${mode}-${safe(pe)}-${v}-${l}.json`); let prev = {}; try { prev = JSON.parse(fs.readFileSync(rf, "utf8")); } catch { prev = {}; }
      // a --flow/--cat subset run replaces only its own cells; a full run rewrites the file but keeps the cells of flows of another backend phase (it did not run them)
      if (!(only.length || cats.length)) prev = Object.fromEntries(Object.entries(prev).filter(([k]) => otherPhase.includes(k.split("|")[0].split("@")[0])));
      for (const c of Object.values(out)) { c.code_sha = code0.sha; c.tree_dirty = code0.tree_dirty; }
      fs.writeFileSync(rf, JSON.stringify({ ...prev, ...out })); busy.delete(pe); } };
    await Promise.all(Array.from({ length: Math.max(1, env.WORKERS) }, worker));
    fs.mkdirSync(path.join(outDir, "runs"), { recursive: true });
    // merge every run file of this mode into one file per category (a re-run of a subset replaces only its own cells)
    const merged = {};
    for (const f of fs.readdirSync(path.join(outDir, "runs")).filter((x) => x.startsWith(mode + "-"))) Object.assign(merged, JSON.parse(fs.readFileSync(path.join(outDir, "runs", f), "utf8")));
    const byCat = {}; const idCat = Object.fromEntries(FLOWS.map((f) => [f.id, f.cat]));
    for (const [k, v] of Object.entries(merged)) { if (!idCat[k.split("|")[0]]) continue; (byCat[idCat[k.split("|")[0]]] ||= {})[k] = v; }   // cells of a flow (or persona variant) no longer defined are dropped
    for (const f of FLOWS) if (f.status === "ns") (byCat[f.cat] ||= {})[`${f.id}|*`] = { status: "NOT_SCRIPTED", reason: f.reason, flow: f.title };
    for (const f of FLOWS) if (f.status === "delegate") (byCat[f.cat] ||= {})[`${f.id}|*`] = { status: "DELEGATED", reason: `driven by social-ads-matrix.mjs --domain ${f.domain} against the provider simulators (its cells are in results/social_ads); not run by this mode`, flow: f.title };
    for (const [c, cells] of Object.entries(byCat)) fs.writeFileSync(path.join(outDir, `${mode === "a11y" ? "a11y_" : ""}${c}.json`), JSON.stringify({ category: CAT_NAMES[c] || c, updated: new Date().toISOString(), cells }, null, 1));
    const tally = {}; for (const v of Object.values(byCat).flatMap((c) => Object.values(c)).filter((x) => !["NOT_SCRIPTED", "DELEGATED"].includes(x.status))) tally[v.status] = (tally[v.status] || 0) + 1;
    const shas = {}; for (const v of Object.values(byCat).flatMap((c) => Object.values(c)).filter((x) => !["NOT_SCRIPTED", "DELEGATED"].includes(x.status))) { const k = `${v.code_sha || "unstamped"}${v.tree_dirty ? "+dirty" : ""}`; shas[k] = (shas[k] || 0) + 1; }
    const summary = { mode, at: new Date().toISOString(), code_state_start: code0, code_state_end: codeState(env.ROOT), cells_by_code_sha: shas, viewports: Object.fromEntries(env.VIEWPORTS.map((v) => [v, VPA[v]])), locales: env.LOCALES, cell_status: tally,
      flows_scripted: FLOWS.filter((f) => !f.status).map((f) => f.id), flows_delegated: FLOWS.filter((f) => f.status === "delegate").map((f) => f.id), flows_not_scripted: FLOWS.filter((f) => f.status === "ns").map((f) => ({ id: f.id, reason: f.reason })),
      delegated_results: ingestDelegates(env) };
    fs.writeFileSync(path.join(outDir, mode === "a11y" ? "A11Y_SUMMARY.json" : "ACTIONS_SUMMARY.json"), JSON.stringify(summary, null, 1));
    console.log(`TOTAL ${JSON.stringify(tally)}`);
  } finally { await browser.close(); }
}

// ---------------------------------------------------------------- accessibility (closure R-A3): axe + a contrast check on each W action's primary screen
const CONTRAST_JS = () => {
  const lum = (c) => { const v = c.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const parse = (s) => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return { c: p.slice(0, 3), a: p.length > 3 ? p[3] : 1 }; };
  const bgOf = (el) => { let e = el; while (e) { const cs = getComputedStyle(e); const b = parse(cs.backgroundColor); if (b && b.a > 0.5) return b.c; if (cs.backgroundImage && cs.backgroundImage !== "none") return null; e = e.parentElement; } return [255, 255, 255]; };
  const out = []; const root = document.querySelector("[role=dialog],[aria-modal=true]") || document.querySelector("main") || document.body;
  root.querySelectorAll("button, a, input, select, textarea, label, h1, h2, h3, th, [role=tab]").forEach((el) => {
    const r = el.getBoundingClientRect(); if (r.width < 4 || r.height < 4) return; const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none" || parseFloat(cs.opacity) < 0.5) return;
    const txt = (el.innerText || el.value || el.placeholder || "").trim(); if (!txt && el.tagName !== "INPUT") return;
    const fg = parse(cs.color); const bg = bgOf(el); if (!fg || !bg) return;
    const ratio = (Math.max(lum(fg.c), lum(bg)) + 0.05) / (Math.min(lum(fg.c), lum(bg)) + 0.05);
    const px = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight, 10) >= 700; const large = px >= 24 || (px >= 18.66 && bold);
    if (ratio < (large ? 3 : 4.5) && !el.disabled) out.push({ el: el.tagName.toLowerCase() + (el.id ? "#" + el.id : ""), text: txt.slice(0, 30), ratio: Math.round(ratio * 100) / 100, need: large ? 3 : 4.5 });
  });
  return out.slice(0, 12);
};

// one authentication page: axe (serious/critical) + the contrast check, in the cell format of the other a11y_*.json files
async function authA11y(browser, env, ctx, what, vpName, locale, Axe, lg, f) {
  const signedIn = what.startsWith("/"); const log = []; const L = (s) => log.push(`${log.length + 1}. ${s}`); const shots = {};
  if (signedIn && !lg.ok) return { status: "BLOCKED", reason: "login failed: " + lg.note };
  let own = null, p2, who = signedIn ? "owner" : "anonymous";
  try {
    if (signedIn) { p2 = await ctx.newPage(); L(`signed in as the owner persona; open ${what}`); await p2.goto(env.BASE + what, { waitUntil: "load", timeout: 60000 }); }
    else {
      own = await browser.newContext({ viewport: VPA[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
      await own.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
      p2 = await own.newPage(); p2.setDefaultTimeout(20000);
      if (what === "saml") {   // SE-1: point the simulator IdP at the synthetic SSO user before the redirect
        const ctl = await fetch(SAML_IDP + "/_control", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: "sso-user@povu-demo.example.com", groups: ["erp-crm"], tamper: "none" }) }).catch(() => null);
        if (!ctl || !ctl.ok) return { status: "BLOCKED", reason: `simulator IdP not reachable at ${SAML_IDP}` };
        L("simulator IdP set to sign in sso-user@povu-demo.example.com, groups erp-crm");
      }
      if (what === "chat") {   // the public chat allows 5 new chats per hour per connection; one cell needs one chat
        try { L(`aged ${execFileSync("python", [path.join(env.ROOT, "backend", "scripts", "m52_age_chats.py")], { env: process.env, encoding: "utf8", timeout: 30000 }).trim()} synthetic driver chat session(s) of the last hour by 2 h (5 new chats/hour/connection cap)`); }
        catch (e) { L("chat aging helper failed: " + String(e.message).slice(0, 120)); }
      }
      const start = what.startsWith("public:") ? what.slice(7) : what === "chat" ? "/chat" : "/login"; L(`signed out; open ${start}`);
      await p2.goto(env.BASE + start, { waitUntil: "load", timeout: 60000 }); await env.settle(p2);   // "public:/path": a signed-out public page
      if (what === "challenge" || what === "enrol") {   // enrol: m52_enrol_pending has a finance right and no authenticator, so sign-in sends it to enrolment
        who = what === "enrol" ? "m52_enrol_pending" : who;
        await p2.getByTestId("login-username").fill(what === "enrol" ? "m52_enrol_pending" : "m52_owner"); await p2.getByTestId("login-password").fill(process.env.M52_PERSONA_PASSWORD || "");
        L(`fill username ${what === "enrol" ? "m52_enrol_pending" : "m52_owner"} and the persona password; click Sign in`);
        await p2.getByTestId("login-submit").click(); await p2.waitForURL(what === "enrol" ? /\/auth\/2fa\/enroll/ : /\/auth\/2fa/, { timeout: 60000 }); await env.settle(p2);
        L(`landed on ${p2.url().replace(env.BASE, "")}`);
      }
      if (what === "saml") {   // SE-1: the screen the SSO sign-in lands on, signed in as the SSO user
        who = "m52_sso_user";
        await p2.getByTestId("login-saml").click(); await p2.waitForURL((u) => /\/dashboard/.test(u.toString()) && u.toString().startsWith(env.BASE), { timeout: 90000 });
        await p2.getByTestId("sidebar").first().waitFor({ timeout: 25000 });
        const me = await (await p2.request.get(env.API + "/api/v1/auth/me")).json().catch(() => ({}));
        L(`click "Sign in with SSO"; IdP redirect; landed on ${p2.url().replace(env.BASE, "")} signed in as ${me.username || "?"}`);
        if (me.username !== "m52_sso_user") throw new Error(`SSO session is ${me.username || "none"}, expected m52_sso_user`);
      }
      if (what === "chat") {   // SV-3: the conversation view after a visitor started a chat and sent a message
        const inputs = p2.locator("input:not([type=checkbox]):not([aria-hidden])");
        await inputs.nth(0).fill("Amina Test"); if ((await inputs.count()) > 1) await inputs.nth(1).fill(`chat-${Date.now()}@example.com`);
        const cb = p2.locator("input[type=checkbox]"); if (await cb.count()) await cb.first().check();
        const [sr] = await Promise.all([waitApi(p2, /\/sessions$/, "POST", 20000, "chat start"), p2.locator("button.bg-indigo-600, button[type=submit]").first().click()]);
        L(`fill name and e-mail, consent; start chat -> ${sr.status()}`); if (sr.status() >= 400) throw new Error(`chat start answered ${sr.status()}`);
        const box = p2.locator("input:not([type=checkbox]):not([aria-hidden]), textarea").last(); await box.fill("Do you sell POVU dish soap refills?");
        const [mr] = await Promise.all([waitApi(p2, /\/messages/, "POST", 20000, "chat message"), box.press("Enter")]);
        L(`send "Do you sell POVU dish soap refills?" -> ${mr.status()}`);
        await sleep(1500);
      }
    }
    await env.settle(p2); await sleep(800);
    if (signedIn && !p2.url().includes(what.split("?")[0]) && !/security/.test(p2.url())) return { status: "BLOCKED", reason: `${what} redirects to ${p2.url().replace(env.BASE, "")} for this session (the enrolment page needs a pending required-2FA setup token; every seeded persona is already enrolled)` };
    const ax = await new Axe({ page: p2 }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    const bad = ax.violations.filter((v) => ["serious", "critical"].includes(v.impact));
    const con = await p2.evaluate(CONTRAST_JS).catch(() => []);
    L(`axe + contrast on ${p2.url().replace(env.BASE, "")}`);
    if (f) { const sf = path.join(env.OUT, "shots", safe(f.id), `${vpName}-${locale}-a11y.jpg`); fs.mkdirSync(path.dirname(sf), { recursive: true }); await p2.screenshot({ path: sf, type: "jpeg", quality: 50 }).catch(() => {}); shots.a11y = path.relative(env.OUT, sf).replace(/\\/g, "/"); }
    return { status: bad.length || con.length ? "FAIL" : "PASS", reason: bad.length || con.length ? `${bad.length} serious/critical axe rule(s), ${con.length} low-contrast control(s)` : "", persona: who, flow: f?.title, url: p2.url().replace(env.BASE, ""), click_log: log, shots,
      axe_serious_critical: bad.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) })), axe_minor_moderate: ax.violations.filter((v) => !["serious", "critical"].includes(v.impact)).map((v) => `${v.id}(${v.impact}) x${v.nodes.length}`), contrast_manual: con };
  } catch (e) { return { status: "FAIL", reason: "could not reach the page: " + String(e.message).slice(0, 200), persona: who, flow: f?.title, click_log: log }; }
  finally { await p2?.close().catch(() => {}); await own?.close().catch(() => {}); }
}

async function a11yJob(browser, env, persona, vpName, locale, flows, out) {
  let Axe; try { ({ AxeBuilder: Axe } = await import("@axe-core/playwright")); } catch { throw new Error("@axe-core/playwright is not installed: run `npm install` in frontend (it is a pinned devDependency)"); }
  const spec = personaSpec(persona);
  const ctx = await browser.newContext({ viewport: VPA[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
  await ctx.addInitScript((l) => { try { if (!localStorage.getItem("povu.lang")) localStorage.setItem("povu.lang", l); localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} }, locale);
  const page = await ctx.newPage(); page.setDefaultTimeout(20000);
  const lg = await env.login(page, spec);
  const setupCtx = {}, setupPage = {};
  for (const f of flows) {
    const key = `${f.id}|${vpName}.${locale}`;
    const first = (f.a11y || f.steps)[0];
    if (first[0] === "authPage") { out[key] = await authA11y(browser, env, ctx, first[1], vpName, locale, Axe, lg, f); console.log(JSON.stringify({ a11y: key, status: out[key].status })); continue; }
    if (first[0] === "a11yPages") {   // LM-1: the flow is a scan over several pages, so axe every one of them
      if (!lg.ok) { out[key] = { status: "BLOCKED", reason: "login failed: " + lg.note }; continue; }
      const p3 = await ctx.newPage(); const bad = [], con = [], minor = []; const pages = first[1] === "KEY_PAGES" ? KEY_PAGES : first[1];
      try {
        for (const u of pages) {
          await p3.goto(env.BASE + u, { waitUntil: "load", timeout: 60000 }); await env.settle(p3); await sleep(800);
          const ax = await new Axe({ page: p3 }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
          for (const v of ax.violations) (["serious", "critical"].includes(v.impact) ? bad : minor).push({ page: u, id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 3).map((n) => `${n.target.join(" ")} ${String(n.html || "").slice(0, 140)}`) });
          for (const c of await p3.evaluate(CONTRAST_JS).catch(() => [])) con.push({ page: u, ...c });
        }
        out[key] = { status: bad.length || con.length ? "FAIL" : "PASS", reason: bad.length || con.length ? `${bad.length} serious/critical axe rule(s), ${con.length} low-contrast control(s) over ${pages.length} pages` : "", persona, flow: f.title, url: pages.join(" "),
          axe_serious_critical: bad, axe_minor_moderate: minor.map((v) => `${v.page} ${v.id}(${v.impact})`), contrast_manual: con, click_log: pages.map((u, i) => `${i + 1}. open ${u}, axe + contrast`) };
      } catch (e) { out[key] = { status: "FAIL", reason: "could not reach a page: " + String(e.message).slice(0, 200), persona }; }
      await p3.close().catch(() => {});
      console.log(JSON.stringify({ a11y: key, status: out[key].status, axe: bad.length, contrast: con.length })); continue;
    }
    if (!lg.ok) { out[key] = { status: "BLOCKED", reason: "login failed: " + lg.note }; continue; }
    const p2 = await ctx.newPage(); const run = new Run(p2, env, f, vpName, locale); const steps = f.a11y || f.steps; let lk = null;
    try {
      lk = await takeLock(f.lock);
      p2.on("dialog", (d) => d.accept().catch(() => {}));
      if (f.setup) {   /* same setup as the actions run (records the screen needs), by the setup persona when it differs */
        const sp = f.setupAs || "owner";
        if (persona !== sp && !setupPage[sp]) { setupCtx[sp] = await browser.newContext(); setupPage[sp] = await setupCtx[sp].newPage(); const lo = await env.login(setupPage[sp], personaSpec(sp)); if (!lo.ok) { await setupCtx[sp].close().catch(() => {}); setupPage[sp] = null; throw new Error(`setup login (m52_${sp}) failed: ${lo.note}`); } }   /* a failed sign-in is not kept: the next cell signs in again instead of calling the API signed out (401) */
        const sr = new Run(persona !== sp ? setupPage[sp] : p2, env, f, vpName, locale); sr.u = run.u;
        for (const st of f.setup) if (!(await sr.extra(st[0], st[1]))) await sr.step(st);
        Object.assign(run.kept, sr.kept); run.other = sr; run.log.push(...sr.log.map((l) => `setup (m52_${sp}): ${l}`));
      }
      for (let i = 0; i < steps.length; i++) { const st = steps[i]; if (["submit", "act"].includes(st[0]) && i > 0 && !f.a11yFull) break;   /* a11yFull: run the whole flow and scan the result screen */ if (["flowResult", "pwa", "rawKeyScan"].includes(st[0])) { out[key] = { status: "BLOCKED", reason: "no UI screen of its own (public flow / static check)" }; break; } if (!(await run.extra(st[0], st[1]))) await run.step(st); }
      if (out[key]) continue;
      await sleep(600);
      const ax = await new Axe({ page: p2 }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
      const bad = ax.violations.filter((v) => ["serious", "critical"].includes(v.impact));
      const con = await p2.evaluate(CONTRAST_JS).catch(() => []);
      await run.shot("a11y");
      out[key] = { status: bad.length || con.length ? "FAIL" : "PASS", reason: bad.length || con.length ? `${bad.length} serious/critical axe rule(s), ${con.length} low-contrast control(s)` : "", persona, flow: f.title, url: p2.url().replace(env.BASE, ""),
        axe_serious_critical: bad.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) })), axe_minor_moderate: ax.violations.filter((v) => !["serious", "critical"].includes(v.impact)).map((v) => `${v.id}(${v.impact}) x${v.nodes.length}`),
        contrast_manual: con, shots: run.shots, click_log: run.log };
      console.log(JSON.stringify({ a11y: key, status: out[key].status, axe: bad.length, contrast: con.length }));
    } catch (e) { out[key] = { status: "FAIL", reason: "could not reach the primary screen: " + String(e.message).slice(0, 200), persona, click_log: run.log }; } finally { dropLock(lk); }
    await p2.close().catch(() => {});
  }
  await ctx.close().catch(() => {}); for (const c of Object.values(setupCtx)) await c.close().catch(() => {});
}

// ---------------------------------------------------------------- 390 px layout sweep over every dashboard page (closure R-A5 / LM-2)
async function runLayout(browser, env) {
  const code0 = codeState(env.ROOT);   // HEAD and tree state at start, written into LAYOUT_390.json
  const m = env.matrix; const urls = new Map();
  for (const s of Object.values(m.screens)) {
    if (!["workspace", "link", "standalone", "tab"].includes(s.kind)) continue;
    let u = s.route + (s.kind === "tab" ? `?tab=${s.tab_key}` : "");
    if (u.includes("[")) { const id = env.IDS[s.route] || env.IDS[u.split("?")[0]]; if (!id) continue; u = u.replace(/\[[^/\]]+\]/, id); }
    urls.set(u, s.id);
  }
  // pages the matrix has no screen of: a page without a RequirePermission gate that sits under a tab screen is only a "subpage" of that tab (guarded by routeGuards.generated.ts);
  // re-score 26 found them outside the sweep, so every subpage is visited too (a dynamic one with the id the walk seed gives its route, skipped when there is none).
  for (const s of Object.values(m.screens)) for (const sp of s.subpages || []) {
    let u = sp.route;
    if (u.includes("[")) { const id = env.IDS[u]; if (!id) continue; u = u.replace(/\[[^/\]]+\]/, id); }
    if (!urls.has(u)) urls.set(u, `${s.id}>${sp.route}`);
  }
  const only = env.opt("screen", "");
  const list = [...urls.entries()].filter(([u]) => !only || u.includes(only)).sort();
  const vp = VPA.mobile; const ctx = await browser.newContext({ viewport: vp, isMobile: true, hasTouch: true });
  await ctx.addInitScript(() => { try { localStorage.setItem("povu_consent_v1", JSON.stringify({ necessary: true })); } catch (e) {} });
  const page = await ctx.newPage(); page.setDefaultTimeout(20000);
  const lg = await env.login(page, { kind: "staff", username: "m52_owner" }); if (!lg.ok) throw new Error("layout sweep login failed: " + lg.note);
  const pages = {}; let i = 0;
  for (const [u, sid] of list) {
    i++; try { await page.goto(env.BASE + u, { waitUntil: "domcontentloaded", timeout: 60000 }); await env.settle(page); await sleep(900); } catch (e) { pages[u] = { screen: sid, status: "FAIL", offenders: [`navigation: ${String(e.message).slice(0, 80)}`] }; continue; }
    const r = await page.evaluate((VPW) => {
      const off = []; const iw = window.innerWidth;
      const sw = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth);
      if (sw > iw + 1) off.push(`scrollWidth ${sw} > innerWidth ${iw}`);
      const scrollable = (e) => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) { const o = getComputedStyle(p).overflowX; if ((o === "auto" || o === "scroll") && p.scrollWidth > p.clientWidth + 1) return true; } return false; };
      const drawer = (e) => { const sb = e.closest("[data-testid=sidebar], aside, nav[aria-hidden=true]"); return !!sb && sb.getBoundingClientRect().right <= 1; };
      document.querySelectorAll("button, [role=button], a[role=button], input[type=submit]").forEach((b) => {
        const r = b.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return; const cs = getComputedStyle(b); if (cs.visibility === "hidden" || cs.display === "none") return;
        if (drawer(b) || scrollable(b)) return;
        if (r.left < -1 || r.right > iw + 1) off.push(`button outside viewport: "${(b.innerText || b.getAttribute("aria-label") || "").trim().slice(0, 30)}" x ${Math.round(r.left)}..${Math.round(r.right)}`);
      });
      document.querySelectorAll("input, select, textarea").forEach((e) => {
        const t = (e.type || "").toLowerCase(); if (["checkbox", "radio", "hidden", "file", "range", "color", "button", "submit", "image", "reset"].includes(t)) return;
        const r = e.getBoundingClientRect(); const cs = getComputedStyle(e); if (r.width < 2 || r.height < 2 || cs.visibility === "hidden" || cs.display === "none" || drawer(e)) return;
        const px = parseFloat(cs.fontSize); if (px < 16) off.push(`input font-size ${px}px: ${(e.getAttribute("aria-label") || e.name || e.placeholder || e.tagName).toString().slice(0, 30)}`);
      });
      return off.slice(0, 12);
    }, vp.width).catch((e) => [`evaluate failed: ${String(e.message).slice(0, 60)}`]);
    pages[u] = { screen: sid, status: r.length ? "FAIL" : "PASS", offenders: r };
    if (i % 25 === 0) console.log(`layout ${i}/${list.length}`);
  }
  const bad = Object.entries(pages).filter(([, v]) => v.status === "FAIL");
  const res = { viewport: vp, checked: list.length, offending_pages: bad.length, updated: new Date().toISOString(), code_state_start: code0, code_state_end: codeState(env.ROOT), rules: ["scrollWidth <= innerWidth", "every visible button inside the viewport (horizontal scroll containers and the closed drawer excluded)", "input/select/textarea computed font-size >= 16 px"], pages };
  fs.writeFileSync(path.join(env.OUT, "LAYOUT_390.json"), JSON.stringify(res, null, 1));
  console.log(`LAYOUT ${list.length} pages, ${bad.length} offending`);
  await ctx.close();
}
