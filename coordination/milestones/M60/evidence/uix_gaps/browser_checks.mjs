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
};
