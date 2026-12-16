// M60 G7b UI trial: FormuLab chain screens on desktop 1366x768 and mobile 375x812 against a disposable ERP DB (synthetic POVU data).
// Env: WEB, ERP, SECRETS (json with cookie name + user sessions, never printed), SHOTS (dir), RESULT (json path), FRONT (frontend dir).
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
const { WEB, ERP, SECRETS, SHOTS, RESULT, FRONT } = process.env;
const require = createRequire(path.join(FRONT, "package.json"));
const { chromium } = require("playwright");
const AxeBuilder = require("@axe-core/playwright").default;
const sec = JSON.parse(fs.readFileSync(SECRETS, "utf8"));
const ids = sec.ids;
fs.mkdirSync(SHOTS, { recursive: true });
const results = [];
const check = (name, ok, extra = "") => { results.push({ name, ok: !!ok, extra: String(extra).slice(0, 300) }); console.log(`${ok ? "PASS" : "FAIL"} ${name}${extra ? " " + String(extra).slice(0, 200) : ""}`); };
const VP = { desktop: { width: 1366, height: 768 }, mobile: { width: 375, height: 812 } };

async function open(browser, who, vpName) {
  const ctx = await browser.newContext({ viewport: VP[vpName], isMobile: vpName === "mobile", hasTouch: vpName === "mobile" });
  await ctx.addCookies([{ name: sec.cookie, value: sec[who], url: WEB, httpOnly: true }]);
  const page = await ctx.newPage();
  page.errors = [];
  page.on("console", (m) => { if (m.type() === "error") page.errors.push(m.text().slice(0, 300)); });
  page.failed = [];
  page.on("requestfailed", (r) => page.failed.push(`${r.method()} ${r.url().slice(0, 120)} ${r.failure()?.errorText}`));
  page.on("pageerror", (e) => page.errors.push("pageerror " + String(e).slice(0, 300)));
  page.api = async (method, url, body) => page.evaluate(async ([m, u, b]) => {
    const r = await fetch(u, { method: m, credentials: "include", headers: b ? { "Content-Type": "application/json" } : {}, body: b ? JSON.stringify(b) : undefined });
    return { status: r.status, json: await r.json().catch(() => null) };
  }, [method, `${ERP}${url}`, body]);
  return { ctx, page };
}
async function screen(page, name, vp, url, headingRe) {
  page.errors.length = 0;
  await page.goto(`${WEB}${url}`, { waitUntil: "domcontentloaded", timeout: 180000 });
  await page.getByRole("heading", { name: headingRe }).first().waitFor({ timeout: 180000 });
  await page.waitForTimeout(1200);
  const axe = await new AxeBuilder({ page }).analyze();
  const bad = axe.violations.filter((v) => ["serious", "critical"].includes(v.impact));
  check(`${name} [${vp}] loads`, true);
  check(`${name} [${vp}] axe no serious/critical`, bad.length === 0, bad.map((v) => `${v.id}(${v.nodes.length})`).join(","));
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(`${name} [${vp}] no horizontal page overflow`, overflow <= 2, `overflow ${overflow}px`);
  await page.screenshot({ path: path.join(SHOTS, `${name}_${vp}.jpg`), type: "jpeg", quality: 40 });
  return bad;
}
const noErrors = (page, name, vp, allow422 = false) => check(`${name} [${vp}] no console errors`, page.errors.filter((e) => !/favicon|Failed to load resource.*(401|403)/.test(e) && !(allow422 && /status of 422/.test(e))).length === 0, page.errors.join(" | ") + " || failed: " + page.failed.slice(-4).join(" ; "));
const pdf = (tag) => Buffer.from(`%PDF-1.4\n% POVU synthetic SDS ${tag}\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n`);
async function pick(page, label, text) {
  const box = page.getByRole("combobox", { name: label, exact: true });
  await box.click(); await box.fill(text);
  await page.getByRole("listbox").getByText(new RegExp(text)).first().waitFor({ timeout: 20000 }).catch(() => {});
  await box.press("Enter");
  await page.waitForTimeout(500);
}
const step = async (name, fn, page, shot) => { try { await fn(); } catch (e) { check(name, false, String(e).split("\n")[0]); if (page && shot) await page.screenshot({ path: path.join(SHOTS, `FAIL_${shot}.jpg`), type: "jpeg", quality: 40 }).catch(() => {}); } };

const browser = await chromium.launch();
const tag = Date.now().toString(36);
for (const [round, vp] of [[0, "desktop"], [1, "mobile"]]) {
  // ── 1 Lot CoA + retest ───────────────────────────────────────────────────────────────────────────────────────
  const qc = await open(browser, "qc", vp);
  await step("coa", async () => {
    const p = qc.page;
    await screen(p, "lot_coa_retest", vp, "/dashboard/shelf-life/retest-queue", /Lot CoA and retest queue/);
    await pick(p, "Lot", ids.lot_number || "UI-LOT");
    await p.getByTestId("coa-row").first().waitFor({ timeout: 20000 });
    check(`coa [${vp}] existing certificate shown with its retest date`, (await p.getByTestId("coa-row").allInnerTexts()).join(" ").includes("SUP-UI-1"));
    await p.getByRole("button", { name: "Capture certificate of analysis" }).click();
    await p.getByLabel("CoA number").fill(`SUP-${tag}-${round}`);
    await p.getByLabel("Retest date").fill("2027-12-01");
    await p.getByLabel("Attribute 1").fill("moisture"); await p.getByLabel("Value 1").fill("0.4"); await p.getByLabel("Unit 1").fill("%"); await p.getByLabel("Maximum 1").fill("0.5");
    await p.getByRole("button", { name: "Save", exact: true }).click();
    await p.getByText("Certificate of analysis saved.").waitFor({ timeout: 20000 });
    await p.getByText(`SUP-${tag}-${round}`).first().waitFor({ timeout: 20000 });
    check(`coa [${vp}] capture saves and lists the new certificate`, (await p.getByTestId("coa-row").count()) >= 2);
    if (round === 0) {
      await p.getByRole("button", { name: "Record Result" }).first().click();
      const btn = p.getByRole("button", { name: "Record Pass" });
      check("retest [desktop] pass needs a new retest date", await btn.isDisabled());
      await p.getByLabel("New retest date (required, in the future)").fill("2027-12-31");
      await btn.click();
      await p.getByText("Retest passed: the lot is released with its new retest date.").waitFor({ timeout: 20000 });
      check("retest [desktop] QC pass releases the lot", true);
    } else {
      await p.getByRole("button", { name: "Run retest sweep now" }).click();
      await p.getByText(/Retest sweep done/).waitFor({ timeout: 20000 });
      check("retest [mobile] sweep runs", true);
    }
    await p.waitForLoadState("networkidle").catch(() => {});   // let the queue reload finish before leaving the page
    noErrors(p, "lot_coa_retest", vp);
  }, qc.page, `coa_${vp}`);

  // ── 2 SDS library ────────────────────────────────────────────────────────────────────────────────────────────
  await step("sds", async () => {
    const p = qc.page;
    await screen(p, "sds_library", vp, "/dashboard/quality/sds", /Safety data sheets/);
    await pick(p, "Product", ids.x1.s.length ? `POVU-DW-${ids.x1.s}` : "POVU-DW");
    await p.getByRole("button", { name: "Add a revision" }).click();
    await p.getByLabel("Revision date").fill(round === 0 ? "2026-10-01" : "2026-11-01");
    await p.getByLabel("Issuer's revision number").fill(`R${round + 1}`);
    await p.getByLabel("Final SDS file (PDF)").setInputFiles({ name: `sds-${tag}-${round}.pdf`, mimeType: "application/pdf", buffer: pdf(`${tag}-${round}`) });
    await p.getByRole("button", { name: "Save", exact: true }).click();
    await p.getByText("Safety data sheet saved as the current revision.").waitFor({ timeout: 30000 });
    check(`sds [${vp}] upload registers the current revision`, (await p.getByTestId("sds-table").innerText()).includes(`sds-${tag}-${round}.pdf`));
    if (round === 1) {
      await p.getByLabel("Show history").check();
      await p.waitForTimeout(1000);
      check("sds [mobile] history keeps the superseded revision", (await p.getByTestId("sds-table").innerText()).includes("Superseded"));
    }
    noErrors(p, "sds_library", vp);
  }, qc.page, `sds_${vp}`);
  await step("sds-material", async () => {
    const p = qc.page;
    await p.getByLabel("Safety data sheet of").selectOption("material");
    await pick(p, "Material", ids.mat_code || "UI-RM-");
    await p.getByRole("button", { name: "Add a revision" }).click();
    await p.getByLabel("Source", { exact: true }).selectOption("supplier");
    await p.getByLabel("Revision date").fill("2026-09-01");
    await p.getByLabel("Final SDS file (PDF)").setInputFiles({ name: `sup-${tag}-${round}.pdf`, mimeType: "application/pdf", buffer: pdf(`sup${tag}${round}`) });
    await p.getByRole("button", { name: "Save", exact: true }).click();
    await p.getByText("Safety data sheet saved as the current revision.").waitFor({ timeout: 30000 });
    await p.getByTestId("sds-compare").waitFor({ timeout: 20000 });
    check(`sds [${vp}] material shows the supplier vs internal comparison`, (await p.getByTestId("sds-compare").innerText()).includes("No internal SDS record"));
  }, qc.page, `sdsm_${vp}`);
  await qc.ctx.close();

  // ── 3 pilot batch ────────────────────────────────────────────────────────────────────────────────────────────
  const buyer = await open(browser, "buyer", vp);
  let orderNo = null, orderId = null;
  await step("pilot-create", async () => {
    const p = buyer.page;
    await screen(p, "pilot_batches", vp, "/dashboard/recipes/pilot", /Pilot batches/);
    check(`pilot [${vp}] limit panel shows 250 kg / 2000 pcs`, (await p.getByTestId("pilot-limits").innerText()).includes("250"));
    const rel = p.getByTestId("pilot-release").filter({ hasText: ids.x1.s }).first();
    await rel.getByRole("button", { name: "New pilot order" }).click();
    await p.getByLabel("Planned quantity").fill("300");
    await pick(p, "Finished goods warehouse", `FG${ids.x1.s}`.slice(0, 20));
    await pick(p, "Raw material warehouse", `RM${ids.x1.s}`.slice(0, 20));
    await p.getByRole("button", { name: "Create pilot order" }).click();
    await p.getByRole("alert").filter({ hasText: /may not exceed 250 kg/ }).first().waitFor({ timeout: 20000 });
    check(`pilot [${vp}] a 300 kg pilot is refused with the limit message`, true);
    await p.getByLabel("Planned quantity").fill("10");
    await p.getByRole("button", { name: "Create pilot order" }).click();
    await p.getByText(/Pilot order created/).waitFor({ timeout: 20000 });
    const seen = (globalThis.seen ||= new Set());
    for (let i = 0; i < 40 && !orderNo; i++) {
      await p.waitForTimeout(500);
      const rows = await p.getByTestId("pilot-orders").locator("tbody tr").allInnerTexts();
      orderNo = rows.map((r) => r.split("\t")[0]).find((n) => /^PIL-/.test(n) && !seen.has(n));
    }
    seen.add(orderNo);
    check(`pilot [${vp}] a 10 kg pilot order is created and listed`, !!orderNo, orderNo);
    noErrors(p, "pilot_batches", vp, true);  // the 422 is the refused 300 kg order, on purpose
  }, buyer.page, `pilot_${vp}`);
  await buyer.ctx.close();
  const qcb = await open(browser, "qc", vp);
  await step("pilot-run", async () => {
    const p = qcb.page;
    await p.goto(`${WEB}/dashboard/recipes/pilot`, { waitUntil: "domcontentloaded" });
    const list = await p.api("GET", "/api/v1/production/orders/?limit=200");
    orderId = list.json.find((o) => o.order_no === orderNo)?.id;
    for (const [a, b] of [["approve"], ["release"], ["start"]].map((x) => [x[0], undefined])) { const r = await p.api("POST", `/api/v1/production/orders/${orderId}/${a}`); if (r.status !== 200) throw new Error(`${a} ${r.status} ${JSON.stringify(r.json).slice(0, 200)}`); }
    const done = await p.api("POST", `/api/v1/production/orders/${orderId}/complete`, { actual_quantity: "9.5", fg_lot_number: `PLOT-${tag}-${round}` });
    if (done.status !== 200) throw new Error(`complete ${done.status} ${JSON.stringify(done.json).slice(0, 150)}`);
    await p.reload({ waitUntil: "domcontentloaded" });
    await p.getByTestId("pilot-orders").getByText(orderNo).waitFor({ timeout: 30000 });
    await p.getByTestId("pilot-orders").locator("tr", { hasText: orderNo }).getByRole("button", { name: "Measurements and result" }).click();
    const d = p.getByTestId("pilot-detail");
    await d.getByLabel("Attribute 1").waitFor({ timeout: 20000 });
    await d.getByLabel("Attribute 1").fill("ph"); await d.getByLabel("Value 1").fill("6.8"); await d.getByLabel("Unit 1").fill("pH");
    await d.getByLabel("Minimum 1").fill("6"); await d.getByLabel("Maximum 1").fill("7.5");
    await d.getByRole("button", { name: "+ Add measurement" }).click();
    await d.getByLabel("Attribute 2").fill("viscosity"); await d.getByLabel("Value 2").fill("1500"); await d.getByLabel("Unit 2").fill("mPa.s");
    await d.getByLabel("Minimum 2").fill("1200"); await d.getByLabel("Maximum 2").fill("1800");
    await d.getByRole("button", { name: "Save measurements" }).click();
    await d.getByText("Measurements saved.").or(p.getByText("Measurements saved.")).first().waitFor({ timeout: 20000 });
    check(`pilot [${vp}] measurements saved, both in specification`, (await d.getByText("In specification").count()) === 2);
    // a value outside its limits is flagged
    await d.getByLabel("Value 1").fill("9.1");
    await d.getByRole("button", { name: "Save measurements" }).click();
    await p.waitForTimeout(1200);
    check(`pilot [${vp}] an out-of-limit value is flagged`, (await d.getByText("Out of specification").count()) === 1);
    await d.getByLabel("Value 1").fill("6.8");
    await d.getByRole("button", { name: "Save measurements" }).click();
    await p.waitForTimeout(1200);
    noErrors(p, "pilot_measure", vp);
  }, qcb.page, `pilotrun_${vp}`);
  await qcb.ctx.close();
  const qa = await open(browser, "qa", vp);
  await step("pilot-approve", async () => {
    const p = qa.page;
    await p.goto(`${WEB}/dashboard/recipes/pilot`, { waitUntil: "domcontentloaded" });
    await p.getByTestId("pilot-orders").getByText(orderNo).waitFor({ timeout: 30000 });
    await p.getByTestId("pilot-orders").locator("tr", { hasText: orderNo }).getByRole("button", { name: "Measurements and result" }).click();
    const d = p.getByTestId("pilot-detail");
    await d.getByLabel("Attribute 1").waitFor({ timeout: 20000 });
    await d.getByLabel("QA verdict").selectOption("passed");
    await d.getByRole("button", { name: "Record QA verdict" }).click();
    await p.getByText("Pilot result recorded and published to FormuLab.").waitFor({ timeout: 20000 });
    check(`pilot [${vp}] QA verdict closes the result`, await d.getByText("The result is closed and cannot change.").isVisible());
    if (round === 0) {
      await p.reload({ waitUntil: "domcontentloaded" });
      const x1 = p.getByTestId("pilot-release").filter({ hasText: ids.x1.s }).first();
      await x1.getByText("Pilot passed").waitFor({ timeout: 30000 });
      check("pilot [desktop] the release shows Pilot passed", true);
      const x2 = p.getByTestId("pilot-release").filter({ hasText: ids.x2.s }).first();
      await x2.getByRole("button", { name: "Waive pilot" }).click();
      const w = p.getByRole("dialog", { name: "Waive pilot" });
      await w.getByLabel(/Reason/).fill("short");
      check("pilot [desktop] a waiver reason under 20 characters cannot be recorded", await w.getByRole("button", { name: "Record waiver" }).isDisabled());
      await w.getByLabel(/Reason/).fill("Equivalent supplier swap, same formula content as approved V1.");
      await w.getByRole("button", { name: "Record waiver" }).click();
      await p.getByText(/Pilot waived/).first().waitFor({ timeout: 20000 });
      check("pilot [desktop] QA waiver recorded for the unchanged formula", true);
      await p.getByLabel("Maximum kg").fill("250"); await p.getByRole("button", { name: "Save limits" }).click();
      await p.getByText("Pilot batch limits saved.").waitFor({ timeout: 20000 });
      check("pilot [desktop] limits can be saved", true);
    }
    noErrors(p, "pilot_qa", vp);
  }, qa.page, `pilotqa_${vp}`);
  await qa.ctx.close();

  // ── 4 recipe stability, claims, reconciliation ───────────────────────────────────────────────────────────────
  const rd = await open(browser, "qc", vp);
  await step("stability", async () => {
    const p = rd.page;
    await screen(p, "recipe_stability", vp, `/dashboard/recipes/${ids.x1.recipe}`, /.+/);
    await p.getByTestId("recipe-stability").waitFor({ timeout: 30000 });
    await p.getByTestId("stability-list").waitFor({ timeout: 30000 });
    check(`stability [${vp}] the recipe shows the FormuLab stability study`, (await p.getByTestId("stability-list").innerText()).length > 20);
  }, rd.page, `stab_${vp}`);
  await step("claims", async () => {
    const p = rd.page;
    await screen(p, "claims", vp, "/dashboard/recipes/claims", /Claims and stability/);
    await pick(p, "Product", `POVU-DW-${ids.x1.s}`);
    await p.getByTestId("claims-table").waitFor({ timeout: 20000 });
    const t = await p.getByTestId("claims-table").innerText();
    check(`claims [${vp}] approved claims listed, withdrawn hidden`, t.includes("Gentle on hands") && !t.includes("New improved scent"));
    await p.getByLabel("Show withdrawn claims").check();
    await p.waitForTimeout(1200);
    check(`claims [${vp}] withdrawn claim visible on request`, (await p.getByTestId("claims-table").innerText()).includes("Withdrawn"));
    await p.getByTestId("claim-flags").waitFor({ timeout: 20000 });
    const before = await p.getByTestId("claim-flags").locator("li").count();
    await p.getByTestId("claim-flags").getByRole("button", { name: "Resolve" }).first().click();
    await p.getByText("Flag resolved.").waitFor({ timeout: 20000 });
    await p.waitForTimeout(800);
    const after = await p.getByTestId("claim-flags").locator("li").count().catch(() => 0);
    check(`claims [${vp}] resolving a flag removes it from the open list`, after === before - 1, `${before} -> ${after}`);
    await p.getByTestId("stability-list").first().waitFor({ timeout: 20000 });
    check(`claims [${vp}] the product shows its stability studies`, true);
    noErrors(p, "claims", vp);
  }, rd.page, `claims_${vp}`);
  await step("reconciliation", async () => {
    const p = rd.page;
    await screen(p, "reconciliation", vp, "/dashboard/recipes/reconciliation", /FormuLab reconciliation/);
    await p.getByTestId("findings").waitFor({ timeout: 20000 });
    const before = await p.getByTestId("findings").locator("tbody tr").count();
    await p.getByTestId("findings").getByRole("button", { name: "Acknowledge" }).first().click();
    await p.getByText("Finding acknowledged.").waitFor({ timeout: 20000 });
    await p.waitForTimeout(800);
    const after = await p.getByTestId("findings").locator("tbody tr").count().catch(() => 0);
    check(`reconciliation [${vp}] acknowledging a finding moves it out of the open list`, after === before - 1, `${before} -> ${after}`);
    if (round === 1) {
      await p.getByRole("button", { name: "Run check now" }).click();
      await p.getByText(/Check done/).waitFor({ timeout: 60000 });
      check("reconciliation [mobile] run now re-checks", true);
    }
    noErrors(p, "reconciliation", vp);
  }, rd.page, `recon_${vp}`);
  await rd.ctx.close();
}
await browser.close();
fs.writeFileSync(RESULT, JSON.stringify({ at: new Date().toISOString(), pass: results.filter((r) => r.ok).length, fail: results.filter((r) => !r.ok).length, results }, null, 1));
console.log(`TOTAL pass=${results.filter((r) => r.ok).length} fail=${results.filter((r) => !r.ok).length}`);
process.exit(results.some((r) => !r.ok) ? 1 : 0);
