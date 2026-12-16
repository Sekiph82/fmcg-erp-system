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
};
