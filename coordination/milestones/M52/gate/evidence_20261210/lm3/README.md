# LM-3 without BLOCKED (2026-12-10)

LM-3 used to stop as BLOCKED ("PWA install, Web Push and the camera scan need a real device"). These are now checked in
a full Chromium (new headless, persistent non-incognito profile, desktop 1440 px and phone emulation 390 px), 6/6 PASS
in actions and a11y:
- service worker registers and controls the page after reload;
- `Page.getInstallabilityErrors` returns [] (Chrome's own install criteria met), manifest parses with 0 errors;
- push: `ServiceWorker.deliverPushMessage` with the backend payload shape; the notification is listed by
  `registration.getNotifications()`; the worker's "shown" receipt POST is seen in the backend log (204);
- camera: fake camera plays a synthetic Y4M (backend/scripts/m52_fake_camera_y4m.py) of EAN-13 2005200000018 on product
  M52-LD-1KG; the stock-entry product picker decodes it (zxing-wasm) and shows "POVU laundry detergent 1 kg".
Not claimed: a physical phone's install prompt, the OS notification tray, delivery through a real push service.
Gate after this: actions PASS 1122 (0 FAIL, 0 BLOCKED); a11y PASS 1284 (0 FAIL).

Also here: `../dark_scan_messages.png`: dark theme scan messages after mapping text-*-800/900 to light tints
(measured contrast 13.3 green, 9.9 red against the dark base).
