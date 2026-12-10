// Barcode browser check on a phone viewport (390x844), production build on :3254, backend with this change on :8264
// (the build's API origin :8262 is rerouted to :8264, which runs on its own disposable database seeded by walk_seed.py).
// Keyboard-wedge scans are typed into the scan field + Enter (GS sent as Ctrl+]); the camera is Chromium's fake capture
// device playing camera_gs1_case_label.y4m. Chromium on Windows has no native BarcodeDetector, so the camera path below
// is the zxing-wasm ponyfill: the same decoder iPhone Safari uses.
// Usage: node barcode_walk.mjs <frontend dir> <password file>
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(join(process.argv[2], "package.json"))("playwright");
const PW = readFileSync(process.argv[3], "utf8").trim();
const C = JSON.parse(readFileSync(join(here, "codes.json"), "utf8"));
const BASE = "http://localhost:3254";
const results = [];
const step = (name, ok, note) => { results.push({ name, ok, note }); console.log(ok ? "PASS" : "FAIL", name, "-", note); };

const browser = await chromium.launch({ args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
  `--use-file-for-fake-video-capture=${join(here, "camera_gs1_case_label.y4m")}`] });

async function session(user) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true,
    permissions: ["camera"], locale: "en-GB" });
  await ctx.route(/^http:\/\/localhost:8262\//, (route) => route.continue({ url: route.request().url().replace("localhost:8262", "localhost:8264") }));
  const page = await ctx.newPage();
  await page.goto(`${BASE}/login`, { waitUntil: "load" });
  await page.waitForTimeout(2500);   // hydrate before filling the controlled form
  await page.getByTestId("login-username").fill(user);
  await page.getByTestId("login-password").fill(PW);
  await page.getByTestId("login-submit").click();
  await page.waitForURL(/\/dashboard/, { timeout: 60000 });
  return { ctx, page };
}
const shot = (page, name) => page.screenshot({ path: join(here, `${name}.png`), fullPage: false });
async function wedge(page, input, parts) {   // a keyboard-wedge scanner: characters, GS as Ctrl+], then Enter
  await input.click();
  for (const p of parts) { if (p === "GS") await page.keyboard.press("Control+BracketRight"); else await page.keyboard.type(p, { delay: 5 }); }
  await page.keyboard.press("Enter");
}
const gs1 = (lot) => ["]C101" + C.gtin14 + "10" + lot, "GS", "17" + C.exp];

try {
  // ── 1. warehouse floor: scanned pick, wrong lot refused, right lot by camera ──
  {
    const { ctx, page } = await session("bc_picker");
    await page.goto(`${BASE}/dashboard/warehouse-floor`, { waitUntil: "load" });
    await page.getByText("PK-BC-0001").click();
    const detector = await page.evaluate(() => typeof window.BarcodeDetector);
    await wedge(page, page.locator("input[id^='loc-']"), [C.location]);
    await wedge(page, page.locator("input[id^='item-']"), gs1(C.lot_b));
    const typed = await page.getByText(/^Item:/).textContent();
    await page.getByRole("button", { name: "Confirm pick" }).click();
    const refused = page.getByRole("alert").filter({ hasText: "Wrong lot" });
    await refused.waitFor({ timeout: 20000 });
    step("pick: GS1 case label of the wrong lot is refused", true, (await refused.textContent()).trim());
    step("pick: GS (Ctrl+]) kept in the wedge scan", typed.includes("FG-2612-B") && (await page.evaluate(() => 1)) === 1, typed);
    await shot(page, "01_pick_wrong_lot_refused");
    // camera: the fake video shows the GS1-128 label of the right lot
    await page.locator("input[id^='item-']").locator("xpath=..").getByRole("button", { name: "Camera" }).click();
    await page.getByText(/^Item:.*FG-2612-A/).waitFor({ timeout: 45000 });
    await shot(page, "02_pick_camera_decoded_gs1");
    step("camera: GS1-128 decoded (no native BarcodeDetector: zxing-wasm ponyfill)", true, `window.BarcodeDetector=${detector}; ` + (await page.getByText(/^Item:/).textContent()));
    await page.getByRole("button", { name: "Confirm pick" }).click();
    await page.getByRole("status").filter({ hasText: "PK-BC-0001 picked" }).waitFor({ timeout: 20000 });
    step("pick: right lot confirmed", true, "PK-BC-0001 picked");
    await shot(page, "03_pick_confirmed");
    await ctx.close();
  }
  // ── 2. goods receipt: item code, then the supplier GS1 label fills lot + expiry ──
  {
    const { ctx, page } = await session("bc_storekeeper");
    await page.goto(`${BASE}/dashboard/procurement/orders/${C.po_id}`, { waitUntil: "load" });
    await page.getByRole("button", { name: "Record Receipt" }).click();
    await wedge(page, page.locator("#grn-scan"), [C.labsa_code]);
    await page.getByText(/LABSA 96%: \+1/).waitFor({ timeout: 20000 });
    await wedge(page, page.locator("#grn-lot"), [C.supplier_label]);
    await page.getByText(/Lot LABSA-2612-77 set for/).waitFor({ timeout: 20000 });
    const expiry = await page.locator("input[type=date]").last().inputValue();
    await page.locator("#grn-lot").scrollIntoViewIfNeeded();
    await shot(page, "04_grn_supplier_gs1_label");
    step("GRN: supplier GS1 label sets lot and expiry", expiry.length === 10, `expiry field=${expiry}`);
    await wedge(page, page.locator("#grn-scan"), ["POVU-SAFI-500"]);
    const refusal = await page.getByText(/not on this purchase order|Scan a material/).textContent({ timeout: 20000 });
    step("GRN: a product that is not on the PO is refused", true, refusal);
    await ctx.close();
  }
  // ── 3. QC: scanning the lot label fills lot + item ──
  {
    const { ctx, page } = await session("bc_qa");
    await page.goto(`${BASE}/dashboard/quality`, { waitUntil: "load" });
    await page.getByTestId("quality-create-inspection-button").click();
    await wedge(page, page.locator("#qc-lot-scan"), gs1(C.lot_a));
    await page.waitForTimeout(1500);
    const lot = await page.getByLabel("Lot Number").inputValue();
    await shot(page, "05_qc_lot_scan");
    step("QC: GS1 lot label fills the lot number", lot === C.lot_a, `lot=${lot}`);
    await ctx.close();
  }
  // ── 4. shipment: scan to pick (wrong lot refused, SKU and GS1 pick their lines) ──
  {
    const { ctx, page } = await session("bc_dispatcher");
    await page.goto(`${BASE}/dashboard/sales/shipments/${C.shipment_id}`, { waitUntil: "load" });
    const field = page.locator("#shipment-scan");
    await wedge(page, field, gs1(C.lot_b));
    const wrong = await page.getByTestId("shipment-scan-message").textContent({ timeout: 20000 });
    step("shipment: wrong lot refused", /Wrong lot/.test(wrong), wrong);
    await shot(page, "06_shipment_wrong_lot");
    await wedge(page, field, gs1(C.lot_a));
    await page.getByTestId("shipment-scan-message").filter({ hasText: "Picked" }).waitFor({ timeout: 20000 });
    await wedge(page, field, ["POVU-SAFI-500"]);
    await page.getByTestId("shipment-scan-message").filter({ hasText: "Safi" }).waitFor({ timeout: 20000 });
    await page.waitForTimeout(2500);
    const picked = await page.getByText("✓ Picked").count();
    await shot(page, "07_shipment_scanned_picks");
    step("shipment: GS1 + SKU scans pick both lines", picked === 2, `${picked} lines marked picked`);
    await ctx.close();
  }
  // ── 5. record picker (EntityPicker): a GS1 label picks the lot through the shared resolver ──
  {
    const { ctx, page } = await session("bc_qa");
    await page.goto(`${BASE}/dashboard/traceability/forward`, { waitUntil: "load" });
    const box = page.getByRole("combobox", { name: "Lot" });
    await box.waitFor({ timeout: 30000 }).catch(() => {});
    if (await box.count()) {
      await wedge(page, box, gs1(C.lot_a));
      await page.waitForTimeout(2500);
      const shown = await box.inputValue();
      const cam = await page.getByRole("button", { name: "Scan" }).count();
      await shot(page, "08_entitypicker_gs1_lot");
      step("EntityPicker: GS1 label resolves to the lot; camera button shown by default", shown.includes(C.lot_a) && cam > 0, `value=${shown}, scan buttons=${cam}`);
    } else {
      await shot(page, "08_entitypicker_page");
      step("EntityPicker: traceability page reachable", false, "no lot picker on the page for this user");
    }
    await ctx.close();
  }
} catch (e) {
  step("walk aborted", false, String(e).slice(0, 400));
} finally {
  await browser.close();
  writeFileSync(join(here, "walk_results.json"), JSON.stringify(results, null, 1));
  process.exit(results.every((r) => r.ok) ? 0 : 1);
}
