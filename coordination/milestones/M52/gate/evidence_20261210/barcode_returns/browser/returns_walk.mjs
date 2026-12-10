// Sales-return scan walk on a phone viewport (390x844): production build (NEXT_DIST_DIR=.next-returns) on :3256 whose
// API origin is the backend with this change on :8266, on its own disposable database seeded by walk_seed.py.
// Keyboard-wedge scans are typed into the scan field + Enter, the GS1 separator sent as Ctrl+] (as a configured
// handheld does). Usage: node returns_walk.mjs <frontend dir> <password file>
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(join(process.argv[2], "package.json"))("playwright");
const PW = readFileSync(process.argv[3], "utf8").trim();
const C = JSON.parse(readFileSync(join(here, "codes.json"), "utf8"));
const BASE = "http://localhost:3256";
const results = [];
const step = (name, ok, note) => { results.push({ name, ok, note }); console.log(ok ? "PASS" : "FAIL", name, "-", note); };
const shot = (page, name) => page.screenshot({ path: join(here, `${name}.png`), fullPage: false });
async function wedge(page, input, parts) {
  await input.click();
  for (const p of parts) { if (p === "GS") await page.keyboard.press("Control+BracketRight"); else await page.keyboard.type(p, { delay: 5 }); }
  await page.keyboard.press("Enter");
}
const gs1 = (lot) => ["]C101" + C.gtin14 + "10" + lot, "GS", "17" + C.exp];

const browser = await chromium.launch();
try {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true, locale: "en-GB" });
  const page = await ctx.newPage();
  const posted = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/api/v1/returns/")) posted.push(r.postData()); });
  await page.goto(`${BASE}/login`, { waitUntil: "load" });
  await page.waitForTimeout(2500);
  await page.getByTestId("login-username").fill("rt_clerk");
  await page.getByTestId("login-password").fill(PW);
  await page.getByTestId("login-submit").click();
  await page.waitForURL(/\/dashboard/, { timeout: 60000 });

  await page.goto(`${BASE}/dashboard/sales/returns`, { waitUntil: "load" });
  await page.getByRole("button", { name: "+ New Return" }).click();
  await page.getByLabel("Return No *").fill("RET-RT-0001");
  const so = page.getByRole("combobox", { name: "Original sales order" });
  await so.click();
  await so.fill("SO-RT");
  await page.getByRole("option", { name: /SO-RT-0001/ }).click();
  await page.waitForTimeout(1500);
  const cust = await page.locator("select").filter({ has: page.locator("option", { hasText: "POVU Duka Nakuru" }) }).first().evaluate(
    (el) => el.options[el.selectedIndex]?.text ?? "");
  step("order chosen: its customer is set", cust === "POVU Duka Nakuru", `customer=${cust}`);

  const scan = page.locator("#return-scan");
  const msg = page.getByTestId("return-scan-message");
  const expect = async (name, re, file) => {
    await page.waitForTimeout(300);
    await msg.filter({ hasText: re }).waitFor({ timeout: 20000 }).catch(() => {});
    const t = (await msg.textContent().catch(() => "")) ?? "";
    if (file) await shot(page, file);
    step(name, re.test(t), t.trim());
  };

  await wedge(page, scan, gs1(C.lot_c));
  await expect("GS1 label of a lot not shipped on the order is refused", /Lot GEL-2612-C of POVU AllClean gel 1 L was not shipped on order SO-RT-0001/, "01_lot_not_shipped_refused");
  await wedge(page, scan, [C.safi_barcode]);
  await expect("EAN-13 of a product not sold on the order is refused", /POVU Safi dish soap 500 ml was not sold on order SO-RT-0001/, "02_product_not_sold_refused");
  await wedge(page, scan, gs1(C.lot_a));
  await expect("GS1-128 case label (GS via Ctrl+]) adds lot A", /Added: POVU AllClean gel 1 L GEL-2612-A × 1/);
  await wedge(page, scan, gs1(C.lot_a));
  await expect("second scan of the same label adds to the line", /Added: POVU AllClean gel 1 L GEL-2612-A × 1/, "03_gs1_scans_added");
  await wedge(page, scan, ["00" + C.sscc]);
  await expect("SSCC pallet holding more than may be returned is refused",
    /Only 8 more of POVU AllClean gel 1 L can be returned on order SO-RT-0001 \(sold 10, already returned 0, on this return 2\)/, "04_pallet_over_cap_refused");

  await page.getByTestId("return-hand-product").selectOption({ label: "POVU AllClean gel 1 L (left 10)" });
  await page.getByTestId("return-hand-lot").selectOption({ label: "GEL-2612-B (left 4)" });
  await page.getByTestId("return-hand-qty").fill("5");
  await page.getByTestId("return-hand-add").click();
  await expect("hand entry above the lot cap is refused",
    /Only 4 more of lot GEL-2612-B \(POVU AllClean gel 1 L\) can be returned on order SO-RT-0001 \(shipped 4, already returned 0, on this return 0\)/, "05_hand_over_lot_cap_refused");
  await page.getByTestId("return-hand-qty").fill("2");
  await page.getByTestId("return-hand-add").click();
  await expect("hand entry within the cap is added", /Added: POVU AllClean gel 1 L GEL-2612-B × 2/);
  const lines = await page.getByTestId("return-lines").locator("li").allTextContents();
  await page.getByTestId("return-lines").scrollIntoViewIfNeeded();
  await shot(page, "06_lines_ready");
  step("two lines: lot A × 2 (scanned), lot B × 2 (by hand)", lines.length === 2 && /GEL-2612-A.*2 PCS/.test(lines[0]) && /GEL-2612-B.*2 PCS/.test(lines[1]), lines.join(" | "));

  await page.getByRole("button", { name: "Create Return" }).click();
  await page.getByText("RET-RT-0001").waitFor({ timeout: 20000 });
  const body = JSON.parse(posted.at(-1) ?? "{}");
  step("posted lines carry product, lot and quantity (no client price)",
    body.lines?.length === 2 && body.lines.every((l) => l.product_id && l.lot_id && l.quantity === 2 && l.unit_price === undefined),
    JSON.stringify(body.lines?.map((l) => ({ lot: l.lot_id?.slice(0, 8), qty: l.quantity, condition: l.condition }))));
  const card = await page.getByText("RET-RT-0001").locator("xpath=ancestor::div[contains(@class,'rounded-xl')][1]").textContent();
  step("return saved with 2 lines", /2 lines/.test(card ?? ""), (card ?? "").trim());
  await page.getByText("RET-RT-0001").click();
  await page.getByRole("button", { name: "Submit for approval" }).waitFor({ timeout: 20000 });
  const detail = (await page.locator(".glass-modal").textContent().catch(() => "")) ?? "";
  await shot(page, "07_return_detail");
  step("detail shows the lots", /GEL-2612-A/.test(detail) && /GEL-2612-B/.test(detail), detail.replace(/\s+/g, " ").slice(0, 200));
  await page.getByRole("button", { name: "Submit for approval" }).click();
  await page.getByText("SUBMITTED").first().waitFor({ timeout: 20000 });
  step("submitted for approval", true, "status SUBMITTED");

  // a second return on the same order: the server's cap counts the first one (sold 10, already returned 4)
  await page.getByRole("button", { name: "+ New Return" }).click();
  await page.getByLabel("Return No *").fill("RET-RT-0002");
  await so.click();
  await so.fill("SO-RT");
  await page.getByRole("option", { name: /SO-RT-0001/ }).click();
  await page.waitForTimeout(1500);
  await page.getByTestId("return-hand-product").selectOption({ label: "POVU AllClean gel 1 L (left 6)" });
  const lotOpts = await page.getByTestId("return-hand-lot").locator("option").allTextContents();
  await shot(page, "08_second_return_remaining");
  step("second return sees what is left (lot A 4, lot B 2)", lotOpts.includes("GEL-2612-A (left 4)") && lotOpts.includes("GEL-2612-B (left 2)"), lotOpts.join(" | "));
  await ctx.close();
} catch (e) {
  step("walk aborted", false, String(e).slice(0, 400));
} finally {
  await browser.close();
  writeFileSync(join(here, "walk_results.json"), JSON.stringify(results, null, 1));
  process.exit(results.every((r) => r.ok) ? 0 : 1);
}
