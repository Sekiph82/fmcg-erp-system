# 19. Localization and mobile

## Purpose
How the app is shown in English, Kiswahili and Turkish, and how it works on a phone: installable app (PWA), notifications, camera barcode scanning, and the mobile pages.

## Who can use it
Everyone who can sign in. The language choice is personal to the browser. The **Mobile Apps Support** pages (`/dashboard/mobile`: Approval Inbox, Device Manager) show company-wide device figures and push sending to administrators; every user sees their own registered devices. Turning on phone notifications is done by each person.

## Language (EN / SW / TR)
1. Use the language selector in the top bar of the staff app (also on the login page, the shop portal and other customer pages). Options: English, Kiswahili, Türkçe.
2. The choice is saved in this browser under the key `povu.lang` (localStorage) and applies to every screen at once. No account setting is stored on the server.
3. Order of choice when nothing is saved: the `?lang=` address parameter, then the browser's languages, then English.
4. Numbers, money and dates follow the language's region (en-KE, sw-KE, tr-TR).
5. Staff screens use English source texts with Kiswahili and Turkish catalogues (`staff_ui.json`); customer screens (portal, chat, knowledge base, booking, surveys, pay pages) use separate key catalogues.

**Messages the server refuses with.** The server's refusal and system texts are in English. The browser translates them through `frontend/src/lib/i18n/messages/backend_messages.json` using `txApi`: (1) exact text match; (2) a pattern match for texts with `{placeholder}` values, which are filled back in from the original message. Examples:
- "You already checked in today." shows as "Tayari umeingia leo." (SW) or "Bugun zaten giris yaptiniz." (TR).
- "Not enough leave left: {available} day(s) available, {days} requested." keeps your numbers in the translated sentence.
The catalogue holds about 3,550 texts (about 757 with placeholders). **Any server text that is not in the catalogue is shown in English**, and text that comes from users (names, notes) is never translated. Exports and PDFs are not localized.

Notes on quality: Kiswahili and Turkish catalogues are machine-assisted and still need review by native speakers (M52 review note). Acronyms, codes (KES, SKU) and brand names such as M-Pesa stay in English.

## Mobile pages and phone layout
- Pages are responsive. On narrow screens (under 768 px) all inputs use 16 px text so iPhone Safari does not zoom, and wide tables scroll inside their card instead of moving the page.
- `/dashboard/mobile/approvals`: the Approval Inbox for approving or rejecting on a phone; the full console is `/dashboard/approvals`.
- `/dashboard/notification-center`: dashboard, All Notifications, Preferences, templates, schedules, reports.
- The Field app (`/dashboard/field`) and the shop-floor and warehouse-floor terminals are built for phones and tablets.

## Install the app (PWA)
- The app is installable as "POVU ERP" (standalone window, start page `/dashboard`). Its home-screen shortcuts are Shop Floor Terminal, Approvals, Field app and Warehouse floor.
- Install from the browser's install / "Add to Home Screen" menu. The service worker is registered only in production builds.
- When opened as the installed app, the device registers itself in the Device Manager so administrators see a device inventory.

## Notifications on the phone (Web Push)
1. Open the bell menu in the installed app and choose **Notify me on this device**; allow the browser prompt. Choose **Stop notifications on this device** to turn it off.
2. Approvals, assignments and other in-app notifications then also arrive on that phone. A tap opens the app at the linked page (same site only).
3. iPhone/iPad need the app added to the Home Screen first (iOS 16.4 or later).
4. If browser notifications are blocked, the app says "Notifications are blocked for this site." Unsupported browsers cannot enable it.
Push is built into the app (standard Web Push with the server's own VAPID key); no outside mobile-push service is required.

## Camera barcode scan
Scan buttons use the camera (rear camera). Chrome/Edge on Android use the browser's built-in detector; **on iPhone Safari a bundled WebAssembly scanner is used instead**, loaded only when the camera opens and shipped with the app (no CDN, works without internet once the app is loaded). Typing the code by hand is always available if the camera is refused or missing.

## Offline behaviour (as built)
- The service worker caches only the app's own static files and icons. **It never caches API data, signed-in pages or any write.** Opening a page without a connection shows a static "Offline" page with a retry button.
- ERP writes are not queued by the service worker. The one exception is Van Sales POS, which keeps unsent sales and payments in the browser and sends them with **Sync now** (see guide 17).

## Statuses
Device: active or removed (Device Manager "Remove"). Push on this device: on, off, denied, unsupported.

## Simulator vs live
- Web Push is live inside the app but delivery depends on the browser vendor's push service and on the user allowing notifications.
- The Device Manager "Test Push Notification" form is labelled a stub. Registering devices from a native iOS/Android app (`POST /api/v1/mobile/devices`) is an API only: no native app is shipped; the PWA registers with an empty token.
- SW and TR translations are present for every key but are machine-assisted until reviewed.
