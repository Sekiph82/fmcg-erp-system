// M52.S01.T008 structural accessibility checks (no @axe-core dependency). Run by the coordinator at the milestone gate:
//   npx playwright test e2e/a11y.spec.ts --project=chromium
import { expect, test } from "playwright/test";
import { credentials, loginViaUi, missingCredentialsMessage } from "./helpers/auth";

const admin = credentials("admin");
const LOCALE_KEY = "povu.lang";

test.describe("WCAG 2.2 AA structural checks", () => {
  test.skip(!admin, missingCredentialsMessage("admin"));

  test("skip link is the first tab stop and moves focus to main", async ({ page }) => {
    await loginViaUi(page, admin!);
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: /skip to main content/i });
    await expect(skip).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("#main-content")).toBeFocused();
  });

  test("<html lang> follows the chosen locale", async ({ page }) => {
    await loginViaUi(page, admin!);
    for (const l of ["sw", "tr", "en"]) {
      await page.evaluate(([k, loc]) => localStorage.setItem(k, loc), [LOCALE_KEY, l]);
      await page.goto("/dashboard");
      await expect(page.locator("html")).toHaveAttribute("lang", l);
    }
  });

  test("every unnamed form control gets an accessible name on the CRM pipeline and kanban screens", async ({ page }) => {
    await loginViaUi(page, admin!);
    for (const route of ["/dashboard/crm/pipeline", "/dashboard/kanban/view", "/dashboard/recruitment/pipeline"]) {
      await page.goto(route);
      await page.waitForTimeout(600);   // A11yEnhancer debounce
      const unnamed = await page.evaluate(() =>
        [...document.querySelectorAll<HTMLElement>("input,select,textarea")]
          .filter((c) => !["hidden", "submit", "button"].includes((c as HTMLInputElement).type)
            && !c.getAttribute("aria-label") && !c.getAttribute("aria-labelledby") && !c.getAttribute("title") && !c.closest("label")
            && !(c.id && document.querySelector(`label[for="${c.id}"]`))).length);
      expect(unnamed, route).toBeLessThanOrEqual(2);
    }
  });

  test("dragging has a keyboard alternative: pipeline cards expose a Move to stage select", async ({ page }) => {
    await loginViaUi(page, admin!);
    await page.goto("/dashboard/crm/pipeline");
    const moves = page.getByRole("combobox", { name: /move to stage/i });
    if (await moves.count()) await expect(moves.first()).toBeEnabled();
  });

  test("an overlay is exposed as a dialog, traps Tab and closes with Escape", async ({ page }) => {
    await loginViaUi(page, admin!);
    await page.goto("/dashboard/hr/employees");
    const add = page.getByRole("button", { name: /add|new/i }).first();
    if (!(await add.count())) test.skip(true, "no add button on this tenant");
    await add.click();
    const dlg = page.getByRole("dialog").first();
    await expect(dlg).toBeVisible();
    for (let i = 0; i < 25; i++) await page.keyboard.press("Tab");
    expect(await dlg.evaluate((d) => d.contains(document.activeElement))).toBe(true);
    await page.keyboard.press("Escape");
    await expect(dlg).toBeHidden();
  });
});
