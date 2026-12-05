// M56.S01.T002 designer click-through on a temp ERP + next dev (synthetic POVU data). Env: WEB, ERP, SECRETS (json file with the
// cookie name and two session values, never printed), INVOICE (record id), SHOTS (screenshot dir). Exit 1 on any failed check.
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const { WEB, ERP, SECRETS, INVOICE, SHOTS } = process.env;
const sec = JSON.parse(fs.readFileSync(SECRETS, "utf8"));
const results = [];
const check = (name, ok, extra = "") => { results.push({ name, ok: !!ok }); console.log(`${ok ? "PASS" : "FAIL"} ${name}${extra ? " " + extra : ""}`); };
const B = `${ERP}/api/v1/document-templates`;
const NAME = `POVU invoice moved ${Date.now()}`;

async function as(browser, who) {
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
  await ctx.addCookies([{ name: sec.cookie, value: sec[who], url: WEB, httpOnly: true }]);
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error") console.log(`console error (${who}): ${m.text().slice(0, 300)}`); });
  page.api = async (url, init = {}) => page.evaluate(async ([u, i]) => {
    const r = await fetch(u, { credentials: "include", ...i });
    return { status: r.status, json: r.headers.get("content-type")?.includes("json") ? await r.json() : null };
  }, [url, init]);
  return { ctx, page };
}

const browser = await chromium.launch();
let current = null;
try {
  // 1. drafter opens the designer, the pdfme canvas loads with the built-in invoice
  const { ctx: c1, page } = await as(browser, "drafter");
  current = page;
  await page.goto(`${WEB}/dashboard/documents/templates`, { waitUntil: "domcontentloaded" });
  const field = page.locator('[data-testid="pdfme-designer"] .selectable').nth(1);   // company_address
  await field.waitFor({ timeout: 120000 });
  check("designer opens with the built-in layout", (await page.locator('[data-testid="pdfme-designer"] .selectable').count()) > 5);
  await page.screenshot({ path: path.join(SHOTS, "m56_designer_open.png") });

  // 2. drag a field 40 px right / 30 px down
  await page.waitForTimeout(1500);   // let the designer finish its first layout pass
  const before = await field.boundingBox();
  const drag = async () => {   // pdfme (moveable): the first drag selects the field, the next one moves the selection
    const cx = before.x + before.width / 2, cy = before.y + before.height / 2;
    await page.mouse.move(cx, cy);
    await page.mouse.down();
    await page.waitForTimeout(100);
    for (let i = 1; i <= 20; i++) { await page.mouse.move(cx + i * 2, cy + i * 1.5); await page.waitForTimeout(16); }
    await page.mouse.up();
    await page.waitForTimeout(500);
  };
  await drag();
  if ((await field.boundingBox()).x === before.x) await drag();
  const after = await field.boundingBox();
  check("a field is dragged on the canvas", Math.abs(after.x - before.x) > 20 && Math.abs(after.y - before.y) > 15,
    `(${Math.round(before.x)},${Math.round(before.y)}) -> (${Math.round(after.x)},${Math.round(after.y)})`);

  // 3. preview with sample data (PDF iframe)
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await page.locator('iframe[title="PDF preview"]').waitFor({ timeout: 60000 });
  check("preview renders a PDF", true);

  // 4. save the draft; the saved template keeps the moved position
  await page.getByLabel("Template name").fill(NAME);
  await page.getByRole("button", { name: "Save draft" }).click();
  await page.getByRole("status").filter({ hasText: /Draft v\d+ saved/ }).waitFor({ timeout: 30000 });
  const list = (await page.api(B)).json;
  const draft = list.find((t) => t.name === NAME);
  check("draft saved", draft && draft.status === "DRAFT");
  const saved = (await page.api(`${B}/${draft.id}`)).json.template_json;
  const builtin = (await page.api(`${B}/builtin/SALES_INVOICE`)).json.template_json;
  const moved = saved.schemas[0].filter((s) => { const b = builtin.schemas[0].find((x) => x.name === s.name);
    return b && (Math.abs(b.position.x - s.position.x) > 3 || Math.abs(b.position.y - s.position.y) > 3); });
  check("the saved draft carries the moved field", moved.length === 1, moved.map((s) => s.name).join(","));
  const own = await page.api(`${B}/${draft.id}/approve`, { method: "POST" });
  check("the drafter cannot approve their own draft", own.status === 409);
  await c1.close();

  // 5. second user approves in the UI, then renders a real invoice with it
  const { ctx: c2, page: p2 } = await as(browser, "approver");
  current = p2;
  await p2.goto(`${WEB}/dashboard/documents/templates`, { waitUntil: "domcontentloaded" });
  await p2.locator('[data-testid="pdfme-designer"] .selectable').first().waitFor({ timeout: 120000 });
  const row = p2.locator("li", { hasText: NAME });
  await row.getByRole("button", { name: "Approve" }).click();
  await p2.getByRole("status").filter({ hasText: "Approved" }).waitFor({ timeout: 30000 });
  check("second user approves in the UI", (await p2.api(`${B}/${draft.id}`)).json.status === "APPROVED");
  await p2.getByLabel("Record ID").fill(INVOICE);
  const resp = p2.waitForResponse((r) => r.url().includes(`/render/SALES_INVOICE/${INVOICE}`));
  await p2.getByRole("button", { name: "Render PDF" }).click();
  const r = await resp;
  await p2.locator('iframe[title="PDF preview"]').waitFor({ timeout: 60000 });
  check("a real invoice renders with the approved template", r.status() === 200 && r.headers()["content-type"] === "application/pdf");
  await p2.screenshot({ path: path.join(SHOTS, "m56_designer_rendered.png") });
  await c2.close();
} catch (e) {
  check("no exception", false, String(e.message || e).slice(0, 300));
  if (current && process.env.FAILSHOT) await current.screenshot({ path: process.env.FAILSHOT }).catch(() => {});
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok).length;
console.log(`${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
