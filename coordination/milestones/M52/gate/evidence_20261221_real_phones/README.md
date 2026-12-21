# Real-phone tests — 2026-12-21

Both phones are on a USB cable to the laptop, and I drove them myself without the owner. Data is synthetic POVU only:
persona `m52_owner` on the disposable `m52_walk` DB (m49-gate-pg). The ERP test stack runs on the laptop's Wi-Fi address:
- frontend http://192.168.1.194:3252
- API http://192.168.1.194:8262

Every provider stays on `PROVIDER_EGRESS=local` (simulators). There is one exception, which the owner approved: a Web Push
to the owner's own test phone goes out through Google's push service (FCM). Its text is generic.

## Android — Samsung Galaxy A10 (SM-A105G), Android 11, Chrome 155.0.8059.84: 8/8 PASS

The driver is [`frontend/e2e/real-phone/android.mjs`](../../../../../frontend/e2e/real-phone/android.mjs). It drives the
phone's own Chrome through its DevTools socket over USB (`adb forward`). Screenshots are taken from the phone's screen with
`adb screencap`.

| Step | Result |
|---|---|
| login_password_2fa | Typed with the phone's keyboard; TOTP 2FA; the app follows the phone's language (`tr`) |
| dashboard_mobile_layout | 411 px viewport, no horizontal overflow, 5 touch points |
| orders_list | 100 order rows |
| order_create_touch_keyboard | Order `PH-AND-MXX3W4WP` created on the phone and read back from the DB (`DRAFT`, notes "Real phone SM-A105G") |
| order_visible_in_list | The new order appears in the list |
| push_subscribe_permission_prompt | The app's own "Notify me on this device" button; subscription saved, push service `fcm.googleapis.com` |
| push_real_delivery_shown | The app's sender (`backend/scripts/real_phone_push_send.py`) sent 1 push and FCM accepted it. The service worker's receipt marked the delivery `shown`, and the notification is in the phone's notification list. |
| push_tapped_in_shade | The notification was tapped in the phone's notification shade; the delivery became `clicked` |

- `results.json` and `run.log` hold the raw output.
- `07_push_real_delivery_shown.png` is cropped above the silent-notification rows, which showed the owner's weather location.
- Chrome's own permission prompt: in an earlier run of the same driver, the driver tapped "İzin ver" (Allow) on the screen
  (`earlier_run_prompt_step.log`, `earlier_run_permission_prompt_tapped.png`). That run's two push-delivery steps failed for a
  test-setup reason: the sender process had no `PUBLIC_API_URL`, so the push carried no receipt URL. They were rerun above.
- Chrome blocks a site that asks again after a reset, so the 8/8 run found the permission already granted.
- A service worker needs a secure origin, but the LAN address is plain http. On the phone,
  `chrome://flags/#unsafely-treat-insecure-origin-as-secure` lists `http://192.168.1.194:3252` and `:8262`; the driver set
  this flag over DevTools. Production uses https, where none of this applies.

`09_login_sso_button_tr.png` shows the fix for an owner-reported issue. The SAML button read "Sign in with M52 simulator IdP"
in English on the Turkish screen. It now goes through the translation catalogue: "POVU test SSO ile giriş yap". The test IdP
is renamed "POVU test SSO" (`seed_personas.seed_saml`, which reuses the old row). In production the button shows only when a
company sets up SAML, and it carries that company's IdP name.

### Gaps the phone screens showed (not fixed in this commit)
- **Lock-screen push text:** it is English on a Turkish phone ("You have a new notification. Open POVU to read it.";
  `GENERIC` in `web_push_service`).
- **Untranslated dashboard and bell texts:** the dashboard "Bugünkü işlerim" items ("Orders waiting for confirmation",
  "Payroll runs to approve", ...) and the bell's error "Notifications are blocked for this site." (thrown in `webPush.ts`).

## iPhone 16 (iPhone17,3), iOS 27.2.1 — pending

The driver is [`frontend/e2e/real-phone/iphone.py`](../../../../../frontend/e2e/real-phone/iphone.py): Safari Remote Automation over USB from Windows (pymobiledevice3), touch taps. It is not run to the end yet: an earlier run was killed mid-way, and its automation session still holds Safari on the phone. Only quitting Safari on the phone frees it. The driver now bounds every step and always ends its session.
