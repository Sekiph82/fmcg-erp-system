# M55.S01.T001 — client set decision (PWA vs native), 2026-12-05

## Decision

POVU CONNECT ships as **one installable PWA** (`connect/app`) for phones and desktops. No native app and no Electron wrapper now.
A native Android build is adapted from Element X Android only if the owner's phone test (below) shows that the PWA call notice is not
enough for the field staff. A native iOS build needs a Mac with Xcode and an Apple developer account.

## What the PWA does, verified on the local stack

| Need | How | Evidence |
|---|---|---|
| Chat, threads, receipts, second device, offline reconnect | app + matrix-js-sdk | `connect/app/e2e/gate.mjs` (M53) |
| Voice notes, files, photos (encrypted chats too) | app | `e2e/media_pwa.mjs` 10/10 |
| 1:1 and group voice/video, encrypted calls, ring/join/decline, mute/camera/screen share | upstream Element Call hosted in the app, self-hosted LiveKit | `e2e/calls_app.mjs` group 11/11, DM 12/12, desktop 11/11 |
| Blocked camera/mic, network drop in a call | app warning; LiveKit reconnect | `e2e/calls_app.mjs` |
| Push with the app closed (messages and calls) | ERP push gateway + service worker; tapped call notice opens the incoming-call bar | `e2e/push.mjs` 14/14 (local push-service fixture) |
| Install | manifest, 192/512 icons, Chromium reports no installability errors | `e2e/media_pwa.mjs` |
| Desktop launch path | the same PWA installed from Chrome/Edge ("Install POVU CONNECT"); own window, own icon, no ERP install needed | manifest checks above |

Element Desktop (Electron) is not reused: it packages Element Web, not the POVU CONNECT app, and would be a second client to keep in step.

## What a PWA cannot do

- **Full-screen ringing when the app is closed.** A call arrives as a normal notification with sound; there is no Android
  ConnectionService or iOS CallKit screen.
- **iOS.** Web push only for a PWA added to the Home Screen (iOS 16.4+). No ringing. Background audio stops when the app is in the
  background.
- **Background GPS.** Location only while the app is open (task-scoped tracking, M54). Continuous background GPS is not promised.
- **Encrypted chats.** The call type is hidden from the server, so a call in an encrypted chat pushes as "new message"; the
  incoming-call bar still shows once the app opens.

## Native path if needed (prepared, not built)

- **Android:** Element X Android (upstream, AGPL-3.0, Kotlin/Compose, Matrix Rust SDK), F-Droid flavour with UnifiedPush or the
  Google flavour with the owner's FCM project. It needs Synapse sliding sync (present in Synapse 1.166) and the same LiveKit/lk-jwt
  call stack. Rebrand only: name, icons, colours, default homeserver. ERP order screens stay in the PWA and open from a link.
  On this machine: Android SDK present; JDK 21 and a Gradle build are not set up (several GB of downloads).
- **iOS:** Element X iOS (Swift/SwiftUI) needs macOS + Xcode, signing and APNs (VoIP push for CallKit). Not possible on this
  Windows machine.

## Owner-only steps (BLOCKED here)

1. Owner phone test (Android Chrome and iPhone Safari): install the PWA from `connect.<production domain>`, turn on notifications,
   let a colleague call while the app is closed, and check that the notice arrives and opens the call. This needs internet, the real
   browser push service (FCM/Mozilla/Apple) and HTTPS on a real domain.
2. If the call notice is not enough: approve the Element X Android build (FCM project or UnifiedPush distributor) and an Apple
   developer account and Mac for iOS.
3. No store listing, signing or production push keys are made here.
