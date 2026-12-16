// Check definitions for browser_check.mjs. Each: route, ready text, optional action(page) returning a note ("FAIL ..." fails the cell).
export const checks = {
  "g5-card-payments": {
    route: "/dashboard/integrations?tab=card-payments",
    ready: "Card routing rule",
    async action(page) {
      const sel = page.locator("[data-testid=card-routing] select");
      const usd = sel.nth(1);
      const before = await usd.inputValue();
      await usd.selectOption("FLUTTERWAVE");
      await page.getByRole("button", { name: "Save routing" }).click();
      await page.getByText("Routing saved.").waitFor({ timeout: 15000 });
      await usd.selectOption(before || "STRIPE");
      await page.getByRole("button", { name: "Save routing" }).click();
      await page.getByText("Routing saved.").waitFor({ timeout: 15000 });
      await page.getByRole("button", { name: /Stripe keys/ }).first().click();
      await page.getByRole("dialog").waitFor();
      const masked = await page.getByRole("dialog").locator("input[type=password]").count();
      await page.getByRole("button", { name: "Cancel" }).click();
      return masked === 1 ? `routing saved and restored (was ${before || "none"}); Stripe secret field masked` : "FAIL secret field not masked";
    },
  },
  "g9-kebs-permits": {
    route: "/dashboard/quality?tab=kebs",
    ready: "Send expiry alerts now",
    async seed({ api }) {
      const prods = (await api("GET", "/api/v1/products/?limit=50")).body;
      const a = prods[0];
      const mk = await api("POST", "/api/v1/products/", { sku: "POVU-KEBS-" + Date.now().toString().slice(-7), name: "POVU AllClean 500 ml (synthetic)", category: "HOUSEHOLD", uom: "PCS" });
      if (mk.status !== 201) throw new Error("product seed " + mk.status + " " + JSON.stringify(mk.body).slice(0, 200));
      const b = mk.body;   // a fresh product every run: no permit yet
      for (const p of [a, b]) {
        const r = await api("PUT", `/api/v1/regulatory-certs/kebs/requirements/${p.id}`, { required: true, note: "KEBS mark needed (synthetic)" });
        if (r.status !== 200) throw new Error("requirement seed " + r.status);
      }
      const exp = new Date(Date.now() + 45 * 86400000).toISOString().slice(0, 10);
      const have = (await api("GET", `/api/v1/regulatory-certs/?authority=KEBS&entity_id=${a.id}`)).body;
      if (!have.length) { const pr = await api("POST", "/api/v1/regulatory-certs/", { authority: "KEBS", entity_type: "PRODUCT", entity_id: a.id, entity_name: a.name, permit_type: "SM", certificate_number: "SM-POVU-0001", expiry_date: exp, status: "ACTIVE" }); if (pr.status !== 201) throw new Error("cert seed " + pr.status + " " + JSON.stringify(pr.body).slice(0, 200)); }
      return { a, b };
    },
    async action(page, { seed }) {
      const rowA = page.getByTestId(`kebs-row-${seed.a.sku}`), rowB = page.getByTestId(`kebs-row-${seed.b.sku}`);
      const sa = await rowA.getByText(/Expiring soon|Valid/).first().innerText();
      const sb = await rowB.innerText();
      if (!/Expiring soon/.test(sa)) return "FAIL expected Expiring soon for the 45 day permit, got " + sa;
      if (!/No permit|Expired/.test(sb)) return "FAIL expected a gap for the product without a permit";
      await page.getByRole("button", { name: "Send expiry alerts now" }).click();
      await page.getByText(/Alerts sent: \d+\./).waitFor({ timeout: 15000 });
      const form = page.getByRole("form", { name: "Register a permit" });
      await form.locator("select").first().selectOption(seed.b.id);
      await form.getByLabel("Permit number").fill("SM-POVU-0002");
      const exp = new Date(Date.now() + 400 * 86400000).toISOString().slice(0, 10);
      await form.getByLabel("Expires").fill(exp);
      await form.getByRole("button", { name: "Save permit" }).click();
      await page.getByText("Permit saved.").waitFor({ timeout: 15000 });
      await rowB.getByText("Valid").waitFor({ timeout: 15000 });
      return "gap and expiring rows shown; alerts sent; permit registered turns the gap Valid";
    },
  },
  "g9-kebs-order-override": {
    async seed({ api }) {
      const prods = (await api("GET", "/api/v1/products/?limit=50")).body;
      const p = prods[2];
      await api("PUT", `/api/v1/regulatory-certs/kebs/requirements/${p.id}`, { required: true, note: "KEBS mark needed (synthetic)" });
      const cust = (await api("GET", "/api/v1/sales/customers?limit=5")).body;
      const c = Array.isArray(cust) ? cust[0] : cust.items[0];
      const day = new Date().toISOString().slice(0, 10);
      const no = "SO-KEBS-" + Date.now().toString().slice(-7);
      const r = await api("POST", "/api/v1/sales/orders", { order_no: no, customer_id: c.id, order_date: day, requested_delivery_date: day, currency: "KES",
        lines: [{ line_no: 1, product_id: p.id, ordered_quantity: "2", unit_price: "250", tax_rate: "0.16" }] });
      if (r.status !== 201 && r.status !== 200) throw new Error("order seed " + r.status + " " + JSON.stringify(r.body).slice(0, 200));
      return { id: r.body.id, no, sku: p.sku };
    },
    allow: ["409 POST"], allowConsole: [/409|AxiosError/],   // the intended KEBS warning (409) the screen turns into the override dialog
    route: (s) => `/dashboard/sales/orders/${s.id}`,
    ready: (s) => s.no,
    async action(page, { seed }) {
      await page.getByRole("button", { name: "Confirm", exact: true }).click();
      const dlg = page.getByTestId("kebs-override");
      await dlg.waitFor({ timeout: 15000 });
      if (!(await dlg.innerText()).includes(seed.sku)) return "FAIL warning does not list the SKU";
      const go = dlg.getByRole("button", { name: "Confirm anyway" });
      if (!(await go.isDisabled())) return "FAIL continue enabled without a reason";
      await dlg.getByLabel("Reason for continuing").fill("Permit renewal filed, customer waiting");
      await go.click();
      await page.getByText("Order confirmed").first().waitFor({ timeout: 20000 });
      return "409 warning listed the SKU; continue needs a reason; confirmed with the override reason";
    },
  },
  // G8 3D view: API answers are mocked (one spec, a plain GLB and a Draco-compressed GLB), the viewer is real.
  "g8-glb-viewer": {
    route: "/dashboard/quality/packaging-specs?open=spec-glb-1",
    ready: "POVU-PKG-BOTTLE-1L",
    mock: async (page, { FE }) => {
      const cors = { "access-control-allow-origin": FE, "access-control-allow-credentials": "true", "access-control-allow-headers": "*", "access-control-allow-methods": "GET,OPTIONS" };
      const art = [{ id: "art-glb-ok", file_name: "bottle-1l.glb", kind: "model", media_type: "model/gltf-binary" }, { id: "art-glb-draco", file_name: "bottle-draco.glb", kind: "model", media_type: "model/gltf-binary" }];
      const spec = { id: "spec-glb-1", status: "DRAFT", family: "bottle", content_sha256: "0".repeat(64), source_revision_id: "rev-1", designed_dimensions: 0, first_article_recorded: false, approved_by: null,
        material: { code: "POVU-PKG-BOTTLE-1L", name: "POVU 1 L bottle (synthetic)" }, dimensions: [], first_article: null, artifacts: art };
      const json = (body) => ({ status: 200, contentType: "application/json", headers: cors, body: JSON.stringify(body) });
      await page.route(/\/api\/v1\/packaging-specs(\/.*)?(\?.*)?$/, async (route) => {
        const req = route.request(), u = new URL(req.url());
        if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
        if (u.pathname.endsWith("/api/v1/packaging-specs")) return route.fulfill(json([spec]));
        if (u.pathname.endsWith("/packaging-specs/spec-glb-1")) return route.fulfill(json(spec));
        const m = u.pathname.match(/artifacts\/([^/]+)\/download-url$/);
        if (m) return route.fulfill(json({ url: `${u.origin}/mock/glb/${m[1]}`, media_type: "model/gltf-binary" }));
        return route.fulfill({ status: 404, headers: cors, body: "{}" });
      });
      await page.route(/\/mock\/glb\//, async (route) => {
        if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
        const draco = route.request().url().endsWith("art-glb-draco");
        return route.fulfill({ status: 200, contentType: "model/gltf-binary", headers: cors, body: makeGlb(draco) });
      });
    },
    allow: ["404 "],
    async action(page, { vpName }) {
      const ok = page.locator("span", { hasText: "bottle-1l.glb" }).first();
      await ok.getByRole("button", { name: "View" }).click();
      await page.getByTestId("model-viewer").waitFor({ timeout: 30000 });
      const info = await page.evaluate(async () => {
        const el = document.querySelector("model-viewer");
        await new Promise((r) => (el.loaded ? r() : el.addEventListener("load", r, { once: true })));
        return { defined: !!customElements.get("model-viewer"), loaded: !!el.loaded, h: el.getBoundingClientRect().height };
      });
      if (!info.defined || !info.loaded) return "FAIL model-viewer not loaded " + JSON.stringify(info);
      const draco = page.locator("span", { hasText: "bottle-draco.glb" }).first();
      await draco.getByRole("button", { name: "View" }).click();
      await page.getByText("compressed or refers to outside files").waitFor({ timeout: 10000 });
      const external = (await page.evaluate(() => performance.getEntriesByType("resource").map((e) => new URL(e.name).host))).filter((h) => !["localhost:3271", "localhost:8271"].includes(h));
      if (external.length) return "FAIL third-party requests: " + [...new Set(external)].join(",");
      return `plain GLB rendered by model-viewer (${vpName}); Draco GLB refused with a download hint; no third-party host contacted`;
    },
  },
};

checks["g2-handheld-stock"] = {
  user: "m52_warehouse_operator",
  route: "/dashboard/handheld/stock",
  ready: "Handheld stock work",
  async action(page) {
    const scan = async (id, code) => { await page.getByTestId(id).fill(code); await page.getByTestId(id).press("Enter"); };
    const flows = [
      { tab: "Count", qty: "98", reason: "Cycle count, two kilos short (synthetic)", bin2: null },
      { tab: "Transfer", qty: "5", reason: "Move to the dispensing bin (synthetic)", bin2: "BIN-UX-B1" },
      { tab: "Scrap", qty: "1", reason: "Spilled during decanting (synthetic)", bin2: null },
      { tab: "Sample draw", qty: "0.5", reason: "QC sample for batch release (synthetic)", bin2: null },
    ];
    const done = [];
    for (const f of flows) {
      await page.getByRole("tab", { name: f.tab, exact: true }).click();
      await scan("scan-item", "M52-MAT-LABSA");
      await page.getByTestId("picked-item").waitFor({ timeout: 15000 });
      await scan("scan-lot", "LOT-UX-0001");
      await page.getByTestId("picked-lot").waitFor();
      await scan("scan-bin", "BIN-UX-A1");
      await page.getByTestId("picked-bin").waitFor({ timeout: 15000 });
      if (f.bin2) { await scan("scan-bin-to", f.bin2); await page.getByTestId("picked-bin-to").waitFor({ timeout: 15000 }); }
      await page.getByTestId("qty").fill(f.qty);
      await page.getByLabel("Reason", { exact: true }).fill(f.reason);
      await page.getByRole("button", { name: "Send for approval" }).click();
      await page.getByText(/Sent for approval as/).waitFor({ timeout: 20000 });
      done.push(f.tab);
    }
    return "each of " + done.join(", ") + " scanned item, lot and bin and was sent for approval";
  },
};

checks["g2-handheld-approvals"] = {
  user: "m52_warehouse_manager",
  route: "/dashboard/handheld/approvals",
  ready: "Stock adjustment approvals",
  allow: ["409 ", "403 "],
  async action(page) {
    await page.getByTestId("adjustment").first().waitFor({ timeout: 20000 });
    const before = await page.getByTestId("adjustment").count();
    await page.getByRole("button", { name: "Approve" }).first().click();
    await page.waitForTimeout(2500);
    const after = await page.getByTestId("adjustment").count();
    const err = await page.locator("p[role=alert]").count();
    if (err) return "FAIL approve answered an error: " + (await page.locator("p[role=alert]").first().innerText());
    if (after >= before) return `FAIL the approved request is still in the inbox (${before} -> ${after})`;
    await page.getByRole("tab", { name: "My requests" }).click();
    return `inbox ${before} -> ${after} after one approval; My requests tab opens`;
  },
};

function makeGlb(draco) {
  // one triangle: 3 vertices (float32 xyz) = 36 bytes
  const bin = Buffer.alloc(36);
  [0, 0, 0, 1, 0, 0, 0, 1, 0].forEach((v, i) => bin.writeFloatLE(v, i * 4));
  const gltf = { asset: { version: "2.0" }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0 } }] }],
    accessors: [{ bufferView: 0, componentType: 5126, count: 3, type: "VEC3", min: [0, 0, 0], max: [1, 1, 0] }],
    bufferViews: [{ buffer: 0, byteOffset: 0, byteLength: 36 }], buffers: [{ byteLength: 36 }],
    ...(draco ? { extensionsUsed: ["KHR_draco_mesh_compression"] } : {}) };
  let js = JSON.stringify(gltf); while (js.length % 4) js += " ";
  const jb = Buffer.from(js);
  const total = 12 + 8 + jb.length + 8 + bin.length;
  const out = Buffer.alloc(total);
  out.writeUInt32LE(0x46546c67, 0); out.writeUInt32LE(2, 4); out.writeUInt32LE(total, 8);
  out.writeUInt32LE(jb.length, 12); out.writeUInt32LE(0x4e4f534a, 16); jb.copy(out, 20);
  const o = 20 + jb.length;
  out.writeUInt32LE(bin.length, o); out.writeUInt32LE(0x004e4942, o + 4); bin.copy(out, o + 8);
  return out;
}
