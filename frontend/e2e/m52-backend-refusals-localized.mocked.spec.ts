// M52 gate R-A4: backend refusal texts reach the user in Kiswahili and Turkish. Run by the coordinator (not run by the author).
// The login page shows a 403 `detail` text; ten catalogue texts (8 fixed, 2 dynamic f-string patterns) are returned by a mocked
// POST /auth/login and must appear translated, with the dynamic values filled in.
import { expect, test } from "playwright/test";
import catalogue from "../src/lib/i18n/messages/backend_messages.json";

type Cat = Record<"en" | "sw" | "tr", Record<string, string>>;
const cat = catalogue as Cat;

const FIXED = [
  "Required permission is missing.",
  "A second editor must approve.",
  "A closed audit is immutable.",
  "A verified CAPA is immutable.",
  "A FEFO override needs inventory or quality approval rights.",
  "A product in the order is not available.",
  "Not authenticated",
  "Invalid token",
];
const DYNAMIC = [
  { english: "Cannot process payroll for Asha Mwangi. Missing: KRA PIN.", key: "Cannot process payroll for {employee_name}. Missing: {missing}.", vars: { employee_name: "Asha Mwangi", missing: "KRA PIN" } as Record<string, string> },
  { english: "This sign-in does not have the sales:write scope.", key: "This sign-in does not have the {scope} scope.", vars: { scope: "sales:write" } as Record<string, string> },
];
const fill = (tpl: string, vars: Record<string, string>) => tpl.replace(/\{(\w+)\}/g, (m, n) => vars[n] ?? m);

const CASES = [
  ...FIXED.map((k) => ({ english: k, sw: cat.sw[k], tr: cat.tr[k] })),
  ...DYNAMIC.map((d) => ({ english: d.english, sw: fill(cat.sw[d.key], d.vars), tr: fill(cat.tr[d.key], d.vars) })),
];

for (const locale of ["sw", "tr"] as const) {
  test.describe(`backend refusals in ${locale}`, () => {
    test.use({ storageState: { cookies: [], origins: [] } });
    for (const c of CASES) {
      test(`${locale}: ${c.english.slice(0, 50)}`, async ({ page }) => {
        expect(c[locale], "catalogue entry exists").toBeTruthy();
        await page.addInitScript((l) => localStorage.setItem("povu.lang", l), locale);
        await page.route("**/auth/login", (route) =>
          route.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({ error: "forbidden", code: "x", detail: c.english, path: "/api/v1/auth/login" }) }));
        await page.goto("/login");
        await page.getByTestId("login-username").fill("e2e_refusal_user");
        await page.getByTestId("login-password").fill("not-a-real-password");
        await page.getByTestId("login-submit").click();
        const box = page.getByTestId("login-error");
        await expect(box).toBeVisible();
        await expect(box).toHaveText(c[locale]);
        await expect(box).not.toHaveText(c.english);
      });
    }
  });
}
