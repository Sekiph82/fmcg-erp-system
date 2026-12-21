/* POVU ERP service worker (M37).
 * Security rule: never cache API responses, authenticated HTML or any non-GET request.
 * Only same-origin, content-hashed build assets and icons are cached; navigations are
 * network-only with a static offline page. ERP writes are never queued here (the field app keeps its own queue in the page).
 * One exception (owner 2026-12-13): the field app's page shell, so a rep can open it without network. That HTML is the same
 * for every user (no server-side personal data: sign-in and all data are loaded by the page), so keeping it exposes nothing. */
const VERSION = "povu-pwa-v2";   // v2: POVU Brand Vault icons (old caches are evicted on activate)
const OFFLINE_URL = "/offline.html";
const FIELD_SHELL = "/dashboard/field";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((cache) => cache.addAll([OFFLINE_URL])).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== VERSION).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

function isCacheableAsset(url) {
  return url.pathname.startsWith("/_next/static/") || url.pathname.startsWith("/icons/");
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return; // API (separate origin) is never touched

  if (request.mode === "navigate") {
    if (url.pathname === FIELD_SHELL) {
      const key = self.location.origin + FIELD_SHELL;
      event.respondWith(fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(VERSION).then((cache) => cache.put(key, copy));
        }
        return response;
      }).catch(() => caches.match(key).then((hit) => hit || caches.match(OFFLINE_URL))));
      return;
    }
    event.respondWith(fetch(request).catch(() => caches.match(OFFLINE_URL)));
    return;
  }
  if (isCacheableAsset(url)) {
    event.respondWith(
      caches.match(request).then((hit) => hit || fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(VERSION).then((cache) => cache.put(request, copy));
        }
        return response;
      })),
    );
  }
});


// Web Push (M37.S03.T001): show the message; a tap opens (or focuses) the app at its link.
// The lock-screen text without a preview ("generic" from the server), in the phone's language; the server's English is the fallback.
const GENERIC_BODY = {
  sw: "Una arifa mpya. Fungua POVU uisome.",
  tr: "Yeni bir bildiriminiz var. Okumak için POVU'yu açın.",
};
const phoneLang = () => ((self.navigator.languages || [self.navigator.language || "en"]).map((l) => String(l).slice(0, 2).toLowerCase())
  .find((l) => l === "en" || GENERIC_BODY[l]) || "en");

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { title: "POVU ERP", body: event.data ? event.data.text() : "" }; }
  if (data.generic && GENERIC_BODY[phoneLang()]) data.body = GENERIC_BODY[phoneLang()];
  event.waitUntil(self.registration.showNotification(data.title || "POVU ERP", {
    body: data.body || "", tag: data.tag || undefined, icon: "/icons/povu-icon-192.png", badge: "/icons/povu-icon-192.png",
    data: { url: data.url || "/dashboard", receipt: data.receipt },
  }).then(() => receipt(data.receipt, "shown")));
});

// M54.S01.T001 device receipt: the only evidence that the message reached the screen (no sign-in; the URL holds a per-push token).
function receipt(url, event) {
  if (!url || !/^https?:\/\/[^/]+\/api\/v1\/public\/push\/receipt\/[0-9a-f-]{36}$/.test(url)) return Promise.resolve();
  return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ event }), credentials: "omit" })
    .catch(() => undefined);
}

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const done = receipt(event.notification.data && event.notification.data.receipt, "clicked");
  const url = new URL((event.notification.data && event.notification.data.url) || "/dashboard", self.location.origin);
  if (url.origin !== self.location.origin) return; // never open other sites from a push
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
    for (const w of wins) { if ("focus" in w) { w.navigate(url.href); return w.focus(); } }
    return self.clients.openWindow(url.href);
  }).then(() => done));
});
