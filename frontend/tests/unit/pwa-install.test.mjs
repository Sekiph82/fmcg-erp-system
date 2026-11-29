// M52 G12: the PWA install flow. Chromium/Android: keep the beforeinstallprompt event and offer our own Install button.
// iOS Safari: no such event, so show the Add-to-Home-Screen steps. Already installed, other browsers, dismissed: show nothing.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

const m = await import("../../src/lib/pwa_install.ts");
const ANDROID = { standalone: false, userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36", maxTouchPoints: 5 };
const IPHONE = { standalone: false, userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1", maxTouchPoints: 5 };
const IPAD = { standalone: false, userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15", maxTouchPoints: 5 };
const MAC = { ...IPAD, maxTouchPoints: 0 };
const IOS_CHROME = { ...IPHONE, userAgent: IPHONE.userAgent.replace("Version/17.5", "CriOS/131.0") };

function fakeWindow() {
  const listeners = {};
  return { listeners, addEventListener: (t, f) => { listeners[t] = f; }, removeEventListener: (t, f) => { if (listeners[t] === f) delete listeners[t]; },
    fire: (t, e = {}) => listeners[t]?.(e) };
}
const promptEvent = (outcome) => { const e = { prevented: false, prompted: 0, preventDefault() { e.prevented = true; }, prompt: async () => { e.prompted += 1; }, userChoice: Promise.resolve({ outcome }) }; return e; };

beforeEach(() => m._resetForTests());

test("Android/Chromium: the browser event becomes our Install button, used once", async () => {
  const w = fakeWindow(); let changes = 0;
  m.watchInstall(w, () => { changes += 1; });
  assert.equal(m.installState(ANDROID), "unavailable");            // nothing to offer until the browser says the app is installable
  const ev = promptEvent("accepted");
  w.fire("beforeinstallprompt", ev);
  assert.ok(ev.prevented);                                          // the browser's own mini-infobar is suppressed
  assert.equal(m.installState(ANDROID), "promptable");
  assert.equal(await m.promptInstall(), "accepted");
  assert.equal(ev.prompted, 1);
  assert.equal(m.installState(ANDROID), "installed");
  assert.equal(await m.promptInstall(), "unavailable");             // the event cannot be reused
  assert.equal(changes, 1);
});

test("a declined dialog leaves the app not installed and the button gone until the browser offers again", async () => {
  const w = fakeWindow();
  m.watchInstall(w, () => {});
  w.fire("beforeinstallprompt", promptEvent("dismissed"));
  assert.equal(await m.promptInstall(), "dismissed");
  assert.equal(m.installState(ANDROID), "unavailable");
  w.fire("beforeinstallprompt", promptEvent("accepted"));
  assert.equal(m.installState(ANDROID), "promptable");
});

test("appinstalled (installed from the browser menu) hides the offer; stop listening removes the handlers", () => {
  const w = fakeWindow();
  const stop = m.watchInstall(w, () => {});
  w.fire("beforeinstallprompt", promptEvent("accepted"));
  w.fire("appinstalled");
  assert.equal(m.installState(ANDROID), "installed");
  stop();
  assert.deepEqual(Object.keys(w.listeners), []);
});

test("iOS: Safari gets the manual steps (iPadOS too); other iOS browsers and desktop Safari get nothing", () => {
  assert.equal(m.installState(IPHONE), "ios_manual");
  assert.equal(m.installState(IPAD), "ios_manual");
  assert.equal(m.installState(IOS_CHROME), "unavailable");
  assert.equal(m.installState(MAC), "unavailable");
  assert.equal(m.installState({ ...IPHONE, standalone: true }), "installed");   // opened from the home screen
});

test("'Not now' hides the hint for 14 days, and blocked storage never throws", () => {
  const store = new Map(); const ls = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
  const t0 = Date.UTC(2026, 10, 29);
  assert.equal(m.dismissed(ls, t0), false);
  m.dismiss(ls, t0);
  assert.equal(m.dismissed(ls, t0 + 13 * 86_400_000), true);
  assert.equal(m.dismissed(ls, t0 + 15 * 86_400_000), false);
  const blocked = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } };
  assert.equal(m.dismissed(blocked, t0), false);
  m.dismiss(blocked, t0);
});
