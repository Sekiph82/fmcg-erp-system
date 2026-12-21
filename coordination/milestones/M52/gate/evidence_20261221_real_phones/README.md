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

### Gaps the phone screens showed: fixed (`i18n_fixes/`)
- **Lock-screen push text:** the server marks the push text without a preview as `generic`. The service worker
  (`frontend/public/sw.js`) shows it in the phone's language: "Yeni bir bildiriminiz var. Okumak için POVU'yu açın." on a
  Turkish phone, with the English text as the fallback.
  - Checked by `frontend/e2e/sw-generic-push-check.mjs` (5/5) and the push DB tests.
  - Seen on the real Android phone (`i18n_fixes/android_erp_push_https/`, 8/8). The owner approved installing the test CA
    "FMCG ERP local test CA (192.168.1.194 only)" as a user CA on the phone, so the ERP runs on `https://192.168.1.194:3443`.
    FCM delivered the push and the notification shade shows "Yeni bir bildiriminiz var. Okumak için POVU'yu açın." (step 07).
    The delivery receipt reached `shown`, then `clicked`.
  - With the CA installed, "ERP'de aç" in CONNECT works on Android: the CONNECT bundle links to `https://192.168.1.194:3443`
    (no `localhost:3000` left), and Chrome opens that address without a certificate warning (login step of the same run).
- **Dashboard "Bugünkü işlerim" items:** shown through the API-text catalogue (`txApi`, `backend_messages.json`, 11 items,
  sw + tr). The iPhone run checks "Onay bekleyen siparişler".
- **Bell error:** "Notifications are blocked for this site." goes through `tx()` (`staff_ui.json`, sw + tr).
- **CONNECT order status:** the ERP codes are shown in words (`orders.st.*`, `invoice.st.*` in `connect/app/src/i18n.ts`), for
  example "Durum: Onay bekliyor" for `DRAFT`. The Android ordering run checks it.
- **Reruns after the fixes:** Android CONNECT ordering 5/5 (`i18n_fixes/android_connect_orders/`), iPhone 9/9
  (`i18n_fixes/iphone/`). The tests are listed in `i18n_fixes/checks.log`.

## POVU CONNECT on Android — chat: 4/4 PASS (`android_connect/`)

The driver is [`frontend/e2e/real-phone/android-connect.mjs`](../../../../../frontend/e2e/real-phone/android-connect.mjs).
- The phone's Chrome opens the CONNECT app at `http://localhost:8448` through `adb reverse` (the laptop's loopback-only CONNECT proxy).
- Person A (`povu-rp-a`, synthetic) signs in on the phone by typing. Person B (`povu-rp-b`) is driven from the laptop over
  the Matrix API.

| Step | Result |
|---|---|
| connect_sign_in_typed | Username and password typed on the phone; app language `tr` |
| invite_accepted_on_phone | B's direct-chat invitation accepted on the phone; the server shows 2 members |
| message_typed_on_phone_reaches_b | The message typed on the phone is read by B from the server |
| reply_from_b_shown_on_phone | B's reply appears on the phone; A's message shows "Okundu" (read) |

**Screen moving up and down (owner-reported):** with the on-screen keyboard open, Chrome keeps the focused field in view
while the driver scrolls to its next target, so the page bobbed and taps missed. Both Android drivers now close the keyboard
before each tap, as a person's tap outside the field does. This is a test-driver effect, not an app bug.

## POVU CONNECT on Android — ordering: 5/5 PASS (`android_connect_orders/`)

The driver is [`frontend/e2e/real-phone/android-connect-orders.mjs`](../../../../../frontend/e2e/real-phone/android-connect-orders.mjs).
- A customer signs in by phone. The shop comes from the M54 orders fixture: "Duka Bora Kawangware", POVU Safi 500 ml at
  KES 150 and POVU AllClean 1 L at KES 220, with a synthetic number on record.
- The SMS code goes to the ERP's local SMS sink (`OTP_DEV_DELIVERY_MODE`, its log). The driver reads it from there and never
  prints it.

| Step | Result |
|---|---|
| partner_phone_sign_in_sms_code | Phone number and SMS code typed on the phone; app language `tr` |
| catalogue_with_account_prices | ERP catalogue with the account's prices (KES 150.00, KES 220.00) |
| cart_and_server_quote | 12 × 220 + 40 × 150: the ERP quote is KES 8,640.00 |
| order_placed_in_erp | ERP order `WEB-261221-BADB3B0ABC`; DB row `DRAFT`, 2 lines, KES 8,640 |
| order_in_my_orders | The order is listed under "Siparişlerim" |

**Test-stack setup this needed:**
- The CONNECT proxy's `ERP_API_UPSTREAM` points to the test backend.
- The backend has the CONNECT settings (`CONNECT_ADMIN_URL`/`TOKEN`, `CONNECT_JWT_SECRET`).
- The CONNECT origins are trusted through `M52_EXTRA_ORIGINS`, new in `backend/scripts/m52_walk_sims.py`.
- Without the trusted origins, the ERP answered the phone sign-in with 403. Its CSRF check trusts one browser origin only.

**"ERP'de aç" opening localhost:3000 (owner-reported):**
- A staff account in CONNECT gets a link to the ERP instead of the ordering screen.
- The app had been built without `VITE_ERP_URL`, so the link fell back to the default `http://localhost:3000`.
- The app is now built with the test ERP address. Production sets `VITE_ERP_URL` at build time.

## iPhone 16 (iPhone17,3), iOS 27.2.1, Safari: 9/9 PASS (`iphone/`)

The driver is [`frontend/e2e/real-phone/iphone_inspector.py`](../../../../../frontend/e2e/real-phone/iphone_inspector.py).
It drives the phone's own Safari over USB through the **Web Inspector** service (pymobiledevice3, Windows, no Mac).

**How it drives the page:**
- Fields are filled the way the browser fills them: native value setter plus input/change events.
- Buttons get a DOM click.
- Screenshots are Safari's own rendering of the visible page (`Page.snapshotRect`), not the whole phone screen.
- No touch events and no on-screen keyboard: that is the difference from the Android runs.

**Origins:**
- ERP over https at `https://192.168.1.194:3443`.
- CONNECT over https at `https://192.168.1.194:8443`.
- Both go through a local Caddy with a test CA limited to that one address (name constraint). The owner installed and
  trusted that CA on the iPhone.

| Step | Result |
|---|---|
| erp_login_password_2fa | Password and authenticator code; app language `tr` |
| erp_dashboard_mobile_layout | 393 px viewport, no horizontal overflow, 5 touch points |
| erp_orders_list | 100 order rows |
| erp_order_create | Order `PH-IOS-988663F2` created on the phone and read back from the DB (`DRAFT`, notes "Real phone iPhone17,3") |
| erp_order_visible_in_list | The new order appears in the list |
| connect_partner_phone_sign_in | Customer sign-in by phone number and SMS code in Safari; app language `tr` |
| connect_orders_catalogue_quote_place | Catalogue with the account's prices, quote KES 8,640.00, ERP order `WEB-261221-13C3135863` (DB: `DRAFT`, 2 lines) |
| connect_order_in_my_orders | The order is listed under "Siparişlerim" |
| connect_chat_with_laptop | B's invitation accepted; the message from the iPhone reached B; B's reply shown on the iPhone |

**Why not Safari Remote Automation:**
- Twice, a Safari WebDriver session (Remote Automation) started on the owner's iPhone, and other apps on the phone lost
  their connection.
- The Remote Automation driver is removed, and the owner switched Remote Automation off.
- The Web Inspector driver needs neither Remote Automation nor an automation lock on Safari.
- The owner's iPhone must stay free of long or repeated automation sessions.

**Not covered on the iPhone:**
- Web Push. iOS needs the app installed to the home screen and a person's tap on the permission prompt.
- The ERP's "POVU uygulamasını yükleyin" (install the app) banner covers the bottom of the ERP screenshots.
