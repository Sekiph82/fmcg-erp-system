# POVU CONNECT: client technology decision (M53.S01.T001)

**Question:** which upstream client do we rebrand as POVU CONNECT? The candidates are:
- Element Web, as a PWA, or wrapped in Electron for desktop;
- the native Element X apps for Android and iOS, built on matrix-rust-sdk.

All of them are actual upstream projects; none of them means writing a new chat client.

## Facts checked (2026-12-03)

| | Element Web v1.12.36 (PWA) | Element X Android v26.11.1 | Element X iOS 26.12.0 |
| --- | --- | --- | --- |
| Language and stack | TypeScript/React and matrix-js-sdk | Kotlin and matrix-rust-sdk | Swift and matrix-rust-sdk |
| Licence | AGPL-3.0 or GPL-3.0 | AGPL-3.0 | AGPL-3.0 |
| Minimum OS | Any current browser; install as a PWA | Android 7 (minSdk 24, FOSS build) | iOS 18.5 |
| Rebrand by configuration | Yes: `config.json`, brand, assets, theme and manifest | No: rename, icons and strings are source changes plus our own build | Same as Android |
| Distribution | URL plus "install app"; no store | Our own signed build: store account, or APK sideload for field staff | App Store account and signing |
| ERP order, OTP and approval screens | Same web stack as the ERP frontend; module API and deep links | Native screens, or a web view | Same as Android |
| Background push | Web Push through the service worker. iOS supports it only for an installed PWA (iOS 16.4+) | Native (FCM or UnifiedPush) | Native (APNs) |
| Incoming-call ringing when closed | Not reliable on mobile web | Native | Native (CallKit) |
| Field GPS with consent | Browser geolocation while the app is open | Native, including background with permission | Native |
| Effort to keep current | One deploy and one config | Two native forks to rebase and rebuild for every release | |

## Decision

1. **POVU CONNECT = Element Web PWA, plus an optional Electron desktop build later.** This is the least maintenance and has no store or signing dependency. It is rebranded by configuration and assets, and the same stack as the ERP frontend handles the order, OTP and approval screens (M53.S01.T002/T003, M54). One app serves staff, partners and customers, with role-aware navigation.
2. **Native fallback is decided at M55, from measured results, not assumed.** M55 tests incoming-call ringing, background push on installed iOS and Android PWAs, and background GPS. Where a needed capability fails, the fallback is the matching upstream Element X app with POVU branding. It uses the same Synapse, the same accounts and the same rooms, so this is not a parallel system. It needs the owner's store accounts and signing keys, so it is owner-gated.
3. **The server side does not depend on this choice.** Synapse, the ERP bridge (matrix-js-sdk) and push (Sygnal or the ERP's existing VAPID Web Push) serve both clients.

**Not chosen:**
- A new chat client in another language: no upstream reuse, and a large security surface.
- Forking matrix-js-sdk or Synapse: no need, since configuration and the documented APIs cover M53.
