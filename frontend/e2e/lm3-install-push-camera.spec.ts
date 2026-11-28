// M52 LM-3 (run later, authenticated project): PWA install readiness, push subscription and camera scanning walkthrough.
// Chromium only; fake camera/microphone devices make getUserMedia deterministic. No real push service is contacted:
// the subscription call is observed through the app's own API route being hit with a (fake) endpoint.
import { test, expect } from "playwright/test";

test.use({
  permissions: ["camera", "notifications"],
  launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] },
});

test.describe("LM-3 install, push, camera", () => {
  test("manifest is installable and the service worker takes control", async ({ page }) => {
    await page.goto("/dashboard");
    const href = await page.locator('link[rel="manifest"]').first().getAttribute("href");
    expect(href).toBeTruthy();
    const manifest = await (await page.request.get(new URL(href!, page.url()).toString())).json();
    expect(manifest.name || manifest.short_name).toBeTruthy();
    expect(manifest.start_url).toBeTruthy();
    expect(["standalone", "fullscreen", "minimal-ui"]).toContain(manifest.display);
    expect((manifest.icons ?? []).some((i: { sizes?: string }) => /192|512/.test(i.sizes ?? ""))).toBeTruthy();
    const controlled = await page.evaluate(async () => {
      const reg = await navigator.serviceWorker.ready;
      return Boolean(reg.active);
    });
    expect(controlled).toBe(true);
  });

  // The review found no beforeinstallprompt handler: this stays fixme until an install button exists, then it must pass.
  test.fixme("an install button appears on beforeinstallprompt and calls prompt()", async ({ page }) => {
    await page.goto("/dashboard");
    await page.evaluate(() => {
      const ev = new Event("beforeinstallprompt") as Event & { prompt?: () => Promise<void>; userChoice?: Promise<{ outcome: string }> };
      (window as unknown as { __prompted: boolean }).__prompted = false;
      ev.prompt = async () => { (window as unknown as { __prompted: boolean }).__prompted = true; };
      ev.userChoice = Promise.resolve({ outcome: "accepted" });
      window.dispatchEvent(ev);
    });
    await page.getByRole("button", { name: /install/i }).click();
    expect(await page.evaluate(() => (window as unknown as { __prompted: boolean }).__prompted)).toBe(true);
  });

  test("push: enabling notifications registers a subscription with the API", async ({ page }) => {
    await page.addInitScript(() => {
      const fake = { endpoint: "https://push.example.test/povu-sim", toJSON: () => ({ endpoint: "https://push.example.test/povu-sim", keys: { p256dh: "BPovuSimKey", auth: "povuSimAuth" } }), unsubscribe: async () => true };
      Object.defineProperty(PushManager.prototype, "subscribe", { value: async () => fake, configurable: true });
      Object.defineProperty(PushManager.prototype, "getSubscription", { value: async () => null, configurable: true });
    });
    const sent = page.waitForRequest((r) => /push/i.test(r.url()) && r.method() === "POST", { timeout: 15_000 });
    await page.goto("/dashboard");
    const toggle = page.getByRole("button", { name: /enable (push )?notifications|notify me/i }).first();
    await expect(toggle).toBeVisible();
    await toggle.click();
    const req = await sent;
    expect(JSON.stringify(req.postDataJSON())).toContain("push.example.test/povu-sim");
  });

  test("camera: the barcode scanner opens the (fake) camera stream and stops it on close", async ({ page }) => {
    await page.goto("/dashboard/van-sales/pos");
    const scan = page.getByRole("button", { name: /scan/i }).first();
    await expect(scan).toBeVisible();
    await scan.click();
    const video = page.locator("video").first();
    await expect(video).toBeVisible();
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.videoWidth > 0 && !v.paused)).toBe(true);
    await page.keyboard.press("Escape");
    await expect.poll(() => page.evaluate(() => Array.from(document.querySelectorAll("video")).every((v) => !(v.srcObject as MediaStream | null)?.active))).toBe(true);
  });
});
