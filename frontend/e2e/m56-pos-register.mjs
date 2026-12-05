// M56.S02.T001 POS register click-through on a temp ERP + next dev (synthetic POVU data). Env: WEB, SECRETS (json file with the
// cookie name and one session value, never printed), BARCODE, WH (warehouse code), SHOTS (screenshot dir). Exit 1 on a failed check.
// Covers: open a register on a stock warehouse, wedge-scanner barcode + Enter, unknown code, shortcut help, hold / resume,
// line discount, cash + card split tender, and a partial return from the sales tab.
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const { WEB, SECRETS, BARCODE, WH, SHOTS } = process.env;
const sec = JSON.parse(fs.readFileSync(SECRETS, "utf8"));
const results = [];
const check = (name, ok, extra = "") => { results.push({ name, ok: !!ok }); console.log(`${ok ? "PASS" : "FAIL"} ${name}${extra ? " " + extra : ""}`); };

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
await ctx.addCookies([{ name: sec.cookie, value: sec.manager, url: WEB, httpOnly: true }]);
const page = await ctx.newPage();
page.on("console", (m) => { if (m.type() === "error") console.log(`console error: ${m.text().slice(0, 300)}`); });
const scan = page.getByPlaceholder("Scan a barcode or search by name or SKU…");
const cart = page.getByRole("heading", { name: /^Cart \(/ });
try {
  await page.goto(`${WEB}/dashboard/pos`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Open Register" }).click({ timeout: 120000 });
  const wh = page.locator("select").filter({ has: page.locator("option", { hasText: WH }) });
  await wh.selectOption({ label: (await wh.locator("option", { hasText: WH }).textContent()).trim() });
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await page.getByText("REGISTER-1 — OPEN").waitFor({ timeout: 30000 });
  check("register opens on a stock warehouse", true);

  await scan.fill(BARCODE);
  await scan.press("Enter");
  await page.getByText("POVU Safi dish soap 500 ml").last().waitFor({ timeout: 15000 });
  await scan.fill(BARCODE);
  await scan.press("Enter");
  await page.locator("span.w-8", { hasText: "2" }).waitFor({ timeout: 15000 });
  check("a wedge-scanned barcode + Enter adds the product (twice = qty 2)", (await cart.textContent()).includes("1"));
  await scan.fill("0000000000");
  await scan.press("Enter");
  check("an unknown code shows an error",
    await page.getByText("No product matches this barcode").waitFor({ timeout: 15000 }).then(() => true, () => false));
  await page.screenshot({ path: path.join(SHOTS, "m56_pos_scanned.png") });

  await page.keyboard.press("F1");
  check("F1 opens the shortcut help", await page.getByRole("heading", { name: "Keyboard shortcuts" }).isVisible());
  await page.screenshot({ path: path.join(SHOTS, "m56_pos_shortcuts.png") });
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Hold", exact: true }).click();
  await page.getByText("Cart is empty. Tap products to add.").waitFor({ timeout: 15000 });
  await page.getByRole("button", { name: "Held carts" }).click();
  await page.getByRole("button", { name: "Resume" }).first().click();
  await page.getByText("POVU Safi dish soap 500 ml").last().waitFor({ timeout: 15000 });
  check("hold empties the cart and resume brings it back", (await page.locator("span.w-8").first().textContent()) === "2");

  await page.getByLabel("Disc %").first().fill("5");
  check("a 5 % line discount shows in the totals", await page.getByText("Discount", { exact: true }).isVisible());

  await page.getByRole("button", { name: "Pay Now" }).click();
  const amounts = page.getByLabel("Amount", { exact: true });
  await amounts.first().fill("100");
  await page.getByRole("button", { name: "+ Split payment" }).click();
  await page.getByLabel("Tender").nth(1).selectOption("CARD");
  await page.getByPlaceholder("Card slip reference").fill("POVU-SLIP-001");
  await page.screenshot({ path: path.join(SHOTS, "m56_pos_split_tender.png") });
  await page.getByRole("button", { name: "Complete Sale" }).click();
  const done = page.getByText(/^Sale \S+ complete$/);
  await done.waitFor({ timeout: 30000 });
  const saleNo = (await done.textContent()).split(" ")[1];
  check("cash 100 + card remainder completes the sale", !!saleNo, saleNo);

  await page.goto(`${WEB}/dashboard/pos/sales`, { waitUntil: "domcontentloaded" });
  await page.getByRole("row", { name: new RegExp(saleNo) }).getByRole("button", { name: "View" }).click({ timeout: 60000 });
  check("the sale shows SPLIT", await page.getByText("SPLIT").first().isVisible());
  await page.getByLabel("Return qty").first().fill("1");
  await page.screenshot({ path: path.join(SHOTS, "m56_pos_return.png") });
  const returns = page.getByText("RETURN", { exact: true });
  const before = await returns.count();
  await page.getByRole("button", { name: "Return", exact: true }).click();
  await page.getByRole("heading", { name: saleNo }).waitFor({ state: "detached", timeout: 30000 });
  await page.waitForFunction((n) => [...document.querySelectorAll("span")].filter((e) => e.textContent === "RETURN").length > n, before,
    { timeout: 30000 });
  check("a partial return adds a RETURN sale to the list", (await returns.count()) === before + 1);
  await page.getByRole("row", { name: new RegExp(saleNo) }).getByRole("button", { name: "View" }).click();
  check("the returned line shows the remaining quantity to return", (await page.getByLabel("Return qty").first().getAttribute("max")) === "1");
  await page.getByRole("button", { name: "Close" }).click();
  await page.screenshot({ path: path.join(SHOTS, "m56_pos_returned.png") });
} catch (e) {
  check("no exception", false, String(e.message || e).slice(0, 300));
  if (process.env.FAILSHOT) await page.screenshot({ path: process.env.FAILSHOT }).catch(() => {});
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok).length;
console.log(`${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
